#!/usr/bin/env python3
"""
Objects of Amaredon
===================

Counts the objects (files) in one or more "level" folders and sorts them into
categories such as Building, Tree and Miscellaneous, based on keywords that
appear in the file names.

* Global keywords per category are edited in the user interface.
* Every level has its own name, folder and a list of exceptions
  (for example: on this level, anything with "building" in the name is a Tree).
* Exceptions are checked first, then the global categories from top to bottom.
  The first match wins. Everything without a match is Miscellaneous.

Only the Python standard library is used. Nothing needs to be compiled.

Usage
-----
    python3 objects_of_amaredon.py --install   Create "Objects of Amaredon.app" in ~/Applications and open it
    python3 objects_of_amaredon.py             Run directly (native window if pywebview is installed, else browser)
    python3 objects_of_amaredon.py --browser   Run directly in a browser tab
    python3 objects_of_amaredon.py --print     Print the counts for all saved levels in the terminal

Settings are stored in:
    ~/Library/Application Support/Objects of Amaredon/configuration.json
(Settings from the earlier name, "Object Counter", are carried over automatically.)
"""

import argparse
import json
import os
import plistlib
import re
import secrets
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import uuid
import webbrowser
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

APPLICATION_NAME = "Objects of Amaredon"
APPLICATION_BUNDLE_IDENTIFIER = "local.objectsofamaredon.app"
APPLICATION_VERSION = "1.0"
MISCELLANEOUS_CATEGORY_NAME = "Miscellaneous"

# Only Blender files count as objects. Backups (.blend1, .blend2), textures and everything else are ignored.
COUNTED_FILE_EXTENSION = ".blend"

APPLICATION_SUPPORT_DIRECTORY = Path.home() / "Library" / "Application Support" / APPLICATION_NAME
CONFIGURATION_FILE_PATH = APPLICATION_SUPPORT_DIRECTORY / "configuration.json"
RUNNING_INSTANCE_FILE_PATH = APPLICATION_SUPPORT_DIRECTORY / "running-instance.json"
LOG_FILE_PATH = Path.home() / "Library" / "Logs" / f"{APPLICATION_NAME}.log"
# The app used to be called "Object Counter"; its settings are carried over on first start.
PREVIOUS_APPLICATION_NAME = "Object Counter"
PREVIOUS_APPLICATION_SUPPORT_DIRECTORY = Path.home() / "Library" / "Application Support" / PREVIOUS_APPLICATION_NAME

# Private Python environment that holds pywebview, which shows the app in its own native window.
PYTHON_ENVIRONMENT_DIRECTORY = APPLICATION_SUPPORT_DIRECTORY / "python-environment"

# A fixed port keeps the window's saved settings (column width, open tab) between launches.
PREFERRED_PORT_NUMBER = 47321

# The background server stops by itself after this long without any open window talking to it.
IDLE_SHUTDOWN_SECONDS = 60 * 60

DEFAULT_BUILDING_KEYWORDS = [
    "building", "bldg", "tower", "house", "structure", "skyscraper", "apartment",
    "office", "church", "chapel", "cathedral", "castle", "fort", "warehouse",
    "factory", "barn", "cabin", "cottage", "villa", "mansion", "temple", "hotel",
    "school", "hospital", "station", "garage", "bridge", "facade", "storefront",
    "lighthouse", "windmill", "ruin", "roof",
]

DEFAULT_TREE_KEYWORDS = [
    "tree", "pine", "oak", "palm", "birch", "maple", "willow", "spruce", "cedar",
    "cypress", "conifer", "sequoia", "redwood", "baobab", "eucalyptus", "acacia",
    "poplar", "bonsai", "sapling", "trunk",
]


# --------------------------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------------------------

def build_default_configuration():
    return {
        "categories": [
            {"name": "Building", "keywords": list(DEFAULT_BUILDING_KEYWORDS)},
            {"name": "Tree", "keywords": list(DEFAULT_TREE_KEYWORDS)},
        ],
        "matchWholeWords": True,
        "theme": "default",
        "levels": [],
    }


def clean_text_list(raw_list, make_lowercase=False, strip_leading_dots=False):
    cleaned_list = []
    seen_lowercase_values = set()
    if not isinstance(raw_list, list):
        return cleaned_list
    for raw_value in raw_list:
        if not isinstance(raw_value, str):
            continue
        value = raw_value.strip()
        if strip_leading_dots:
            value = value.lstrip(".")
        if make_lowercase:
            value = value.lower()
        if not value or value.lower() in seen_lowercase_values:
            continue
        seen_lowercase_values.add(value.lower())
        cleaned_list.append(value)
    return cleaned_list


def normalize_configuration(raw_configuration):
    """Turns whatever was stored or sent by the window into a valid configuration."""
    if not isinstance(raw_configuration, dict):
        return build_default_configuration()

    categories = []
    seen_category_names = {MISCELLANEOUS_CATEGORY_NAME.lower()}
    for raw_category in raw_configuration.get("categories", []):
        if not isinstance(raw_category, dict):
            continue
        category_name = str(raw_category.get("name", "")).strip()
        if not category_name or category_name.lower() in seen_category_names:
            continue
        seen_category_names.add(category_name.lower())
        categories.append({
            "name": category_name,
            "keywords": clean_text_list(raw_category.get("keywords", [])),
        })

    levels = []
    for raw_level in raw_configuration.get("levels", []):
        if not isinstance(raw_level, dict):
            continue
        exceptions = []
        for raw_exception in raw_level.get("exceptions", []):
            if not isinstance(raw_exception, dict):
                continue
            exceptions.append({
                "keyword": str(raw_exception.get("keyword", "")),
                "category": str(raw_exception.get("category", MISCELLANEOUS_CATEGORY_NAME)),
            })
        levels.append({
            "id": str(raw_level.get("id") or uuid.uuid4()),
            "name": str(raw_level.get("name", "")),
            "path": str(raw_level.get("path", "")),
            "exceptions": exceptions,
        })

    return {
        "categories": categories,
        "matchWholeWords": bool(raw_configuration.get("matchWholeWords", True)),
        "theme": str(raw_configuration.get("theme", "default")) or "default",
        "levels": levels,
    }


def carry_over_settings_from_previous_name():
    """Copies the configuration saved under the old name, if there is no configuration under the new name yet."""
    previous_configuration_path = PREVIOUS_APPLICATION_SUPPORT_DIRECTORY / "configuration.json"
    if CONFIGURATION_FILE_PATH.exists() or not previous_configuration_path.exists():
        return False
    APPLICATION_SUPPORT_DIRECTORY.mkdir(parents=True, exist_ok=True)
    shutil.copy2(previous_configuration_path, CONFIGURATION_FILE_PATH)
    return True


def load_configuration():
    carry_over_settings_from_previous_name()
    try:
        with open(CONFIGURATION_FILE_PATH, "r", encoding="utf-8") as configuration_file:
            return normalize_configuration(json.load(configuration_file))
    except FileNotFoundError:
        return build_default_configuration()
    except (OSError, ValueError) as loading_error:
        print(f"Could not read the configuration, starting with defaults: {loading_error}", file=sys.stderr)
        return build_default_configuration()


def save_configuration(configuration):
    APPLICATION_SUPPORT_DIRECTORY.mkdir(parents=True, exist_ok=True)
    file_descriptor, temporary_path = tempfile.mkstemp(
        dir=str(APPLICATION_SUPPORT_DIRECTORY), prefix=".configuration-", suffix=".json"
    )
    with os.fdopen(file_descriptor, "w", encoding="utf-8") as temporary_file:
        json.dump(configuration, temporary_file, indent=2, ensure_ascii=False)
    os.replace(temporary_path, CONFIGURATION_FILE_PATH)


# --------------------------------------------------------------------------------------------
# Classification and scanning
# --------------------------------------------------------------------------------------------

# Splits "BLDGTower_Old02" into ["bldg", "tower", "old", "02"] and "palm-tree" into ["palm", "tree"].
WORD_PATTERN = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|[0-9]+|[^\W\d_]+")


def split_into_words(text):
    return [word.lower() for word in WORD_PATTERN.findall(text)]


def keyword_matches_name(keyword, lowercase_object_name, object_words, match_whole_words):
    """
    Whole-word mode: the keyword must line up with whole words in the name. It may span several
    neighbouring words, and a plural -s / -es is allowed at the end. So "windmill" matches
    "WindMill", "Wind_Mill" and "Windmills", and "tree" matches "PalmTree" and "Trees",
    but "tree" does not match "Street", because "tree" is only part of the word "street".
    Otherwise: the keyword may appear anywhere in the name.
    """
    if not match_whole_words:
        return keyword.lower() in lowercase_object_name
    joined_keyword = "".join(split_into_words(keyword))
    if not joined_keyword:
        return False
    accepted_spellings = (joined_keyword, joined_keyword + "s", joined_keyword + "es")
    longest_accepted_length = len(joined_keyword) + 2
    for start_index in range(len(object_words)):
        joined_words = ""
        for word in object_words[start_index:]:
            joined_words += word
            if joined_words in accepted_spellings:
                return True
            if len(joined_words) >= longest_accepted_length:
                break
    return False


def classify_object_name(object_name, level_exceptions, categories, match_whole_words=True):
    """
    Returns (category name, keyword that matched, whether the match came from a level exception).
    Matching ignores upper/lower case. Level exceptions are checked first, then the categories in order.
    """
    lowercase_object_name = object_name.lower()
    object_words = split_into_words(object_name)
    known_category_names = {category["name"] for category in categories}

    for level_exception in level_exceptions:
        exception_keyword = level_exception.get("keyword", "").strip()
        if exception_keyword and keyword_matches_name(exception_keyword, lowercase_object_name, object_words, match_whole_words):
            target_category_name = level_exception.get("category", MISCELLANEOUS_CATEGORY_NAME)
            if target_category_name not in known_category_names:
                target_category_name = MISCELLANEOUS_CATEGORY_NAME
            return target_category_name, exception_keyword, True

    for category in categories:
        for keyword in category["keywords"]:
            if keyword_matches_name(keyword, lowercase_object_name, object_words, match_whole_words):
                return category["name"], keyword, False

    return MISCELLANEOUS_CATEGORY_NAME, None, False


def list_object_files(level_directory):
    """Yields (absolute path, path relative to the level folder) for every .blend file, subfolders included."""

    def is_counted(file_name):
        if file_name.startswith("."):
            return False
        return os.path.splitext(file_name)[1].lower() == COUNTED_FILE_EXTENSION

    def raise_walking_error(walking_error):
        raise walking_error

    for directory_path, subdirectory_names, file_names in os.walk(level_directory, onerror=raise_walking_error):
        subdirectory_names[:] = sorted(name for name in subdirectory_names if not name.startswith("."))
        for file_name in sorted(file_names):
            if is_counted(file_name):
                absolute_path = os.path.join(directory_path, file_name)
                yield absolute_path, os.path.relpath(absolute_path, level_directory)


def scan_level(level, configuration):
    categories = configuration["categories"]
    category_names_in_order = [category["name"] for category in categories] + [MISCELLANEOUS_CATEGORY_NAME]
    level_result = {
        "levelIdentifier": level["id"],
        "error": None,
        "total": 0,
        "categories": [{"name": name, "count": 0, "objects": []} for name in category_names_in_order],
    }
    results_by_category_name = {entry["name"]: entry for entry in level_result["categories"]}

    raw_path = level.get("path", "").strip()
    if not raw_path:
        level_result["error"] = "No folder chosen yet."
        return level_result
    level_directory = os.path.expanduser(raw_path)
    if not os.path.isdir(level_directory):
        level_result["error"] = f"Folder not found: {raw_path}"
        return level_result

    try:
        # Files with the same name (before the extension) count as one object,
        # also when they sit in different subfolders.
        files_by_object_name = {}
        for absolute_path, relative_path in list_object_files(level_directory):
            object_name = os.path.splitext(os.path.basename(absolute_path))[0]
            files_by_object_name.setdefault(object_name, []).append((absolute_path, relative_path))

        for object_name, object_files in files_by_object_name.items():
            object_files.sort(key=lambda object_file: object_file[1])
            main_absolute_path, main_relative_path = object_files[0]
            category_name, matched_keyword, from_exception = classify_object_name(
                object_name, level.get("exceptions", []), categories, configuration.get("matchWholeWords", True)
            )
            category_result = results_by_category_name[category_name]
            category_result["objects"].append({
                "name": object_name,
                "fileName": os.path.basename(main_absolute_path),
                "relativeFolder": os.path.dirname(main_relative_path),
                "absolutePath": main_absolute_path,
                "duplicateFiles": [duplicate_relative_path for _, duplicate_relative_path in object_files[1:]],
                "matchedKeyword": matched_keyword,
                "fromException": from_exception,
            })
            category_result["count"] += 1
            level_result["total"] += 1
    except OSError as scanning_error:
        level_result["error"] = f"Could not read the folder: {scanning_error.strerror or scanning_error}"
        return level_result

    for category_result in level_result["categories"]:
        category_result["objects"].sort(key=lambda found_object: (found_object["name"].lower(), found_object["relativeFolder"]))
    return level_result


def scan_all_levels(configuration):
    return [scan_level(level, configuration) for level in configuration["levels"]]


# --------------------------------------------------------------------------------------------
# macOS helpers (folder picker, Finder)
# --------------------------------------------------------------------------------------------

class FolderPickerUnavailableError(Exception):
    pass


FOLDER_PICKER_APPLESCRIPT_LINES = [
    "on run argv",
    "activate",
    "set promptText to item 1 of argv",
    "set allowMultiple to ((item 2 of argv) is \"yes\")",
    "set startPath to item 3 of argv",
    "if startPath is not \"\" then",
    "set startLocation to POSIX file startPath",
    "set chosenItems to choose folder with prompt promptText default location startLocation multiple selections allowed allowMultiple",
    "else",
    "set chosenItems to choose folder with prompt promptText multiple selections allowed allowMultiple",
    "end if",
    "if class of chosenItems is not list then set chosenItems to {chosenItems}",
    "set outputLines to {}",
    "repeat with chosenItem in chosenItems",
    "set end of outputLines to POSIX path of chosenItem",
    "end repeat",
    "set AppleScript's text item delimiters to linefeed",
    "return outputLines as text",
    "end run",
]


def choose_folders_with_dialog(allow_multiple, start_path):
    """Shows the native macOS folder picker. Returns a list of chosen paths (empty when cancelled)."""
    if sys.platform != "darwin" or shutil.which("osascript") is None:
        raise FolderPickerUnavailableError("The folder picker only works on macOS. Paste the folder path instead.")

    expanded_start_path = os.path.expanduser(start_path.strip()) if start_path else ""
    if expanded_start_path and not os.path.isdir(expanded_start_path):
        expanded_start_path = os.path.dirname(expanded_start_path.rstrip("/"))
        if not os.path.isdir(expanded_start_path):
            expanded_start_path = ""

    command = ["osascript"]
    for script_line in FOLDER_PICKER_APPLESCRIPT_LINES:
        command += ["-e", script_line]
    prompt_text = "Choose one or more level folders" if allow_multiple else "Choose the level folder"
    command += [prompt_text, "yes" if allow_multiple else "no", expanded_start_path]

    completed_process = subprocess.run(command, capture_output=True, text=True)
    if completed_process.returncode != 0:
        if "-128" in completed_process.stderr:
            return []
        raise FolderPickerUnavailableError(completed_process.stderr.strip() or "The folder picker failed.")

    chosen_paths = []
    for output_line in completed_process.stdout.splitlines():
        chosen_path = output_line.strip()
        if chosen_path:
            if len(chosen_path) > 1:
                chosen_path = chosen_path.rstrip("/")
            chosen_paths.append(chosen_path)
    return chosen_paths


SAVE_FILE_APPLESCRIPT_LINES = [
    "on run argv",
    "activate",
    "set chosenFile to choose file name with prompt \"Save the object list as CSV\" default name (item 1 of argv)",
    "return POSIX path of chosenFile",
    "end run",
]


def choose_save_path_with_dialog(suggested_file_name):
    """Shows the native macOS Save dialog. Returns the chosen path, or None when cancelled."""
    if sys.platform != "darwin" or shutil.which("osascript") is None:
        raise FolderPickerUnavailableError("The Save dialog only works on macOS.")
    command = ["osascript"]
    for script_line in SAVE_FILE_APPLESCRIPT_LINES:
        command += ["-e", script_line]
    command.append(suggested_file_name)
    completed_process = subprocess.run(command, capture_output=True, text=True)
    if completed_process.returncode != 0:
        if "-128" in completed_process.stderr:
            return None
        raise FolderPickerUnavailableError(completed_process.stderr.strip() or "The Save dialog failed.")
    chosen_path = completed_process.stdout.strip()
    return chosen_path or None


def reveal_in_finder(path_to_reveal):
    expanded_path = os.path.expanduser(path_to_reveal)
    if not os.path.exists(expanded_path):
        raise FileNotFoundError(f"Not found: {path_to_reveal}")
    if sys.platform != "darwin":
        raise FolderPickerUnavailableError("Showing files in Finder only works on macOS.")
    if os.path.isdir(expanded_path):
        subprocess.run(["open", expanded_path], check=False)
    else:
        subprocess.run(["open", "-R", expanded_path], check=False)


# --------------------------------------------------------------------------------------------
# Local web server that powers the window
# --------------------------------------------------------------------------------------------

class ObjectsOfAmaredonServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, server_address, request_handler_class):
        super().__init__(server_address, request_handler_class)
        self.session_token = secrets.token_urlsafe(24)
        self.last_activity_time = time.time()
        self.configuration_lock = threading.Lock()
        # In native window mode these are replaced so Quit closes the window and a second launch focuses it.
        self.bring_window_to_front = None
        self.request_quit = self.shutdown


class ObjectsOfAmaredonRequestHandler(BaseHTTPRequestHandler):
    server_version = "ObjectsOfAmaredon/" + APPLICATION_VERSION

    def log_message(self, message_format, *message_arguments):
        pass

    # --- security: only accept requests addressed to this local server, from our own page ---

    def is_host_header_trusted(self):
        port_number = self.server.server_address[1]
        allowed_host_headers = {f"127.0.0.1:{port_number}", f"localhost:{port_number}"}
        return self.headers.get("Host", "") in allowed_host_headers

    def is_api_request_authorized(self):
        return self.is_host_header_trusted() and secrets.compare_digest(
            self.headers.get("X-Session-Token", ""), self.server.session_token
        )

    # --- response helpers ---

    def send_json(self, payload, status_code=200):
        encoded_body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded_body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(encoded_body)

    def send_error_json(self, message, status_code):
        self.send_json({"error": message}, status_code)

    def read_json_body(self):
        content_length = int(self.headers.get("Content-Length", "0") or "0")
        if content_length <= 0:
            return {}
        return json.loads(self.rfile.read(content_length).decode("utf-8"))

    # --- routes ---

    def do_GET(self):
        if not self.is_host_header_trusted():
            self.send_error_json("Forbidden", 403)
            return
        request_path = urlparse(self.path).path

        if request_path in ("/", "/index.html"):
            page_bytes = PAGE_HTML.replace("__SESSION_TOKEN__", self.server.session_token).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page_bytes)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(page_bytes)
            return

        if request_path == "/api/ping":
            self.send_json({"application": APPLICATION_NAME})
            return

        if not self.is_api_request_authorized():
            self.send_error_json("Forbidden", 403)
            return
        self.server.last_activity_time = time.time()

        if request_path == "/api/config":
            with self.server.configuration_lock:
                configuration = load_configuration()
            self.send_json({"configuration": configuration, "results": scan_all_levels(configuration)})
        elif request_path == "/api/scan":
            with self.server.configuration_lock:
                configuration = load_configuration()
            self.send_json({"results": scan_all_levels(configuration)})
        else:
            self.send_error_json("Not found", 404)

    def do_POST(self):
        if not self.is_api_request_authorized():
            self.send_error_json("Forbidden", 403)
            return
        self.server.last_activity_time = time.time()
        request_path = urlparse(self.path).path

        try:
            request_body = self.read_json_body()
        except ValueError:
            self.send_error_json("Invalid JSON", 400)
            return

        try:
            if request_path == "/api/config":
                configuration = normalize_configuration(request_body)
                with self.server.configuration_lock:
                    save_configuration(configuration)
                self.send_json({"results": scan_all_levels(configuration)})

            elif request_path == "/api/choose-folders":
                chosen_paths = choose_folders_with_dialog(
                    bool(request_body.get("multiple", False)), str(request_body.get("startPath", ""))
                )
                self.send_json({"paths": chosen_paths})

            elif request_path == "/api/reveal":
                reveal_in_finder(str(request_body.get("path", "")))
                self.send_json({"ok": True})

            elif request_path == "/api/save-csv":
                chosen_path = choose_save_path_with_dialog(str(request_body.get("suggestedFileName", "object-counts.csv")))
                if chosen_path:
                    with open(chosen_path, "w", encoding="utf-8-sig", newline="") as csv_file:
                        csv_file.write(str(request_body.get("csvText", "")))
                self.send_json({"savedPath": chosen_path})

            elif request_path == "/api/heartbeat":
                self.send_json({"ok": True})

            elif request_path == "/api/focus":
                self.send_json({"ok": True})
                if self.server.bring_window_to_front:
                    self.server.bring_window_to_front()

            elif request_path == "/api/quit":
                self.send_json({"ok": True})
                threading.Thread(target=self.server.request_quit, daemon=True).start()

            else:
                self.send_error_json("Not found", 404)
        except (FolderPickerUnavailableError, FileNotFoundError) as user_facing_error:
            self.send_error_json(str(user_facing_error), 400)
        except OSError as operating_system_error:
            self.send_error_json(f"Something went wrong: {operating_system_error}", 500)


def read_running_instance_information():
    """Returns the saved {url, token} of a running Objects of Amaredon, or None if none is reachable."""
    try:
        with open(RUNNING_INSTANCE_FILE_PATH, "r", encoding="utf-8") as running_instance_file:
            instance_information = json.load(running_instance_file)
    except (OSError, ValueError):
        return None
    instance_url = instance_information.get("url")
    if not instance_url:
        return None
    try:
        with urllib.request.urlopen(instance_url + "api/ping", timeout=1.5) as ping_response:
            if json.loads(ping_response.read().decode("utf-8")).get("application") == APPLICATION_NAME:
                return instance_information
    except Exception:
        return None
    return None


def find_running_instance_url():
    instance_information = read_running_instance_information()
    return instance_information["url"] if instance_information else None


def ask_running_instance_to_come_forward(instance_information):
    """Asks an already running Objects of Amaredon to show its window. Returns True if it has one."""
    if not instance_information.get("hasNativeWindow") or not instance_information.get("token"):
        return False
    request = urllib.request.Request(
        instance_information["url"] + "api/focus",
        data=b"{}",
        method="POST",
        headers={"X-Session-Token": instance_information["token"], "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=2):
            return True
    except Exception:
        return False


def stop_when_idle(server):
    while True:
        time.sleep(60)
        if time.time() - server.last_activity_time > IDLE_SHUTDOWN_SECONDS:
            server.shutdown()
            return


def create_server(port_number):
    """Uses the requested port, else the preferred fixed port, else any free port."""
    candidate_ports = [port_number] if port_number else [PREFERRED_PORT_NUMBER, 0]
    last_error = None
    for candidate_port in candidate_ports:
        try:
            return ObjectsOfAmaredonServer(("127.0.0.1", candidate_port), ObjectsOfAmaredonRequestHandler)
        except OSError as binding_error:
            last_error = binding_error
    raise last_error


def import_native_window_library():
    try:
        import webview
        return webview
    except Exception:
        return None


def prepare_macos_application_appearance():
    """Makes the menu bar and Dock say "Objects of Amaredon" with the app icon instead of "Python"."""
    if sys.platform != "darwin":
        return
    try:
        from Foundation import NSBundle
        main_bundle = NSBundle.mainBundle()
        for bundle_information in (main_bundle.localizedInfoDictionary(), main_bundle.infoDictionary()):
            if bundle_information is not None:
                bundle_information["CFBundleName"] = APPLICATION_NAME
    except Exception as appearance_error:
        print(f"(Could not set the application name: {appearance_error})")
    try:
        from AppKit import NSApplication, NSImage
        icon_path = Path(__file__).resolve().parent / "AppIcon.icns"
        if icon_path.exists():
            icon_image = NSImage.alloc().initWithContentsOfFile_(str(icon_path))
            if icon_image is not None:
                NSApplication.sharedApplication().setApplicationIconImage_(icon_image)
    except Exception as appearance_error:
        print(f"(Could not set the Dock icon: {appearance_error})")


def remove_running_instance_file(server_url):
    try:
        with open(RUNNING_INSTANCE_FILE_PATH, "r", encoding="utf-8") as running_instance_file:
            if json.load(running_instance_file).get("url") == server_url:
                os.remove(RUNNING_INSTANCE_FILE_PATH)
    except (OSError, ValueError):
        pass


def run_application(use_native_window, open_browser, port_number):
    native_window_library = import_native_window_library() if use_native_window else None
    if use_native_window and native_window_library is None:
        print("pywebview is not available, so the window opens in your browser instead. "
              "Run the installer again (--install) to get the native window.")

    running_instance_information = read_running_instance_information()
    if running_instance_information:
        if ask_running_instance_to_come_forward(running_instance_information):
            return
        print(f"{APPLICATION_NAME} is already running at {running_instance_information['url']}")
        if open_browser or native_window_library is not None:
            webbrowser.open(running_instance_information["url"])
        return

    server = create_server(port_number)
    server_url = f"http://127.0.0.1:{server.server_address[1]}/"
    has_native_window = native_window_library is not None

    APPLICATION_SUPPORT_DIRECTORY.mkdir(parents=True, exist_ok=True)
    with open(RUNNING_INSTANCE_FILE_PATH, "w", encoding="utf-8") as running_instance_file:
        json.dump({
            "url": server_url,
            "token": server.session_token,
            "hasNativeWindow": has_native_window,
            "processIdentifier": os.getpid(),
        }, running_instance_file)
    os.chmod(RUNNING_INSTANCE_FILE_PATH, 0o600)

    try:
        if has_native_window:
            run_with_native_window(native_window_library, server, server_url)
        else:
            run_with_browser(server, server_url, open_browser)
    finally:
        server.server_close()
        remove_running_instance_file(server_url)
        print(f"{APPLICATION_NAME} stopped.")


def run_with_browser(server, server_url, open_browser):
    threading.Thread(target=stop_when_idle, args=(server,), daemon=True).start()
    print(f"{APPLICATION_NAME} is running at {server_url}  (press Control-C to stop)")
    if open_browser:
        threading.Timer(0.3, lambda: webbrowser.open(server_url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


def run_with_native_window(webview, server, server_url):
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    print(f"{APPLICATION_NAME} is running in its own window (server at {server_url})")

    application_window = webview.create_window(
        APPLICATION_NAME,
        server_url,
        width=1500,
        height=950,
        min_size=(900, 600),
        text_select=True,
    )

    def bring_window_to_front():
        try:
            application_window.restore()
            application_window.show()
        except Exception:
            pass
        if sys.platform == "darwin":
            try:
                from AppKit import NSApplication
                from PyObjCTools import AppHelper
                AppHelper.callAfter(lambda: NSApplication.sharedApplication().activateIgnoringOtherApps_(True))
            except Exception:
                pass

    def request_quit():
        try:
            application_window.destroy()
        except Exception:
            server.shutdown()

    server.bring_window_to_front = bring_window_to_front
    server.request_quit = request_quit

    prepare_macos_application_appearance()
    try:
        webview.start(private_mode=False)
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()


# --------------------------------------------------------------------------------------------
# Terminal output (--print)
# --------------------------------------------------------------------------------------------

def print_summary_to_terminal(show_objects):
    configuration = load_configuration()
    if not configuration["levels"]:
        print("No levels saved yet. Open the app and add some level folders first.")
        return
    for level, level_result in zip(configuration["levels"], scan_all_levels(configuration)):
        level_title = level["name"].strip() or "Untitled level"
        print()
        print(f"{level_title}  ({level['path']})")
        print("-" * (len(level_title) + 4))
        if level_result["error"]:
            print(f"  {level_result['error']}")
            continue
        name_column_width = max(len(category["name"]) for category in level_result["categories"])
        for category_result in level_result["categories"]:
            print(f"  {category_result['name'].ljust(name_column_width)}  {category_result['count']:>6}")
            if show_objects:
                for found_object in category_result["objects"]:
                    folder_suffix = f"   [{found_object['relativeFolder']}]" if found_object["relativeFolder"] else ""
                    duplicate_count = len(found_object["duplicateFiles"])
                    duplicate_suffix = f"   (+{duplicate_count} duplicate file{'s' if duplicate_count != 1 else ''} ignored)" if duplicate_count else ""
                    print(f"      - {found_object['name']}{folder_suffix}{duplicate_suffix}")
        print(f"  {'Total'.ljust(name_column_width)}  {level_result['total']:>6}")
    print()


# --------------------------------------------------------------------------------------------
# Installing as a macOS application bundle
# --------------------------------------------------------------------------------------------

def write_png_file(output_path, image_width, image_height, rgba_bytes):
    def png_chunk(chunk_type, chunk_data):
        chunk = chunk_type + chunk_data
        return struct.pack(">I", len(chunk_data)) + chunk + struct.pack(">I", zlib.crc32(chunk) & 0xFFFFFFFF)

    row_length = image_width * 4
    raw_rows = bytearray()
    for row_index in range(image_height):
        raw_rows.append(0)
        raw_rows += rgba_bytes[row_index * row_length:(row_index + 1) * row_length]
    png_bytes = b"\x89PNG\r\n\x1a\n"
    png_bytes += png_chunk(b"IHDR", struct.pack(">IIBBBBB", image_width, image_height, 8, 6, 0, 0, 0))
    png_bytes += png_chunk(b"IDAT", zlib.compress(bytes(raw_rows), 6))
    png_bytes += png_chunk(b"IEND", b"")
    with open(output_path, "wb") as png_file:
        png_file.write(png_bytes)


def draw_application_icon(output_path, icon_size=512):
    """Draws a simple bar-chart icon (blue building bar, green tree bar, grey misc bar)."""

    def is_inside_rounded_rectangle(x, y, left, top, right, bottom, corner_radius):
        if x < left or x > right or y < top or y > bottom:
            return False
        nearest_x = min(max(x, left + corner_radius), right - corner_radius)
        nearest_y = min(max(y, top + corner_radius), bottom - corner_radius)
        return (x - nearest_x) ** 2 + (y - nearest_y) ** 2 <= corner_radius ** 2

    scale = icon_size / 1024.0
    body_left, body_top, body_right, body_bottom = 100 * scale, 100 * scale, 924 * scale, 924 * scale
    body_corner_radius = 185 * scale
    bar_width = 150 * scale
    bar_bottom = 760 * scale
    bars = [
        (232 * scale, 300 * scale, (10, 132, 255)),
        (437 * scale, 420 * scale, (48, 209, 88)),
        (642 * scale, 560 * scale, (174, 174, 178)),
    ]

    pixels = bytearray(icon_size * icon_size * 4)
    for y in range(icon_size):
        gradient_t = y / max(icon_size - 1, 1)
        background_color = (
            int(250 - 18 * gradient_t), int(250 - 16 * gradient_t), int(252 - 10 * gradient_t)
        )
        for x in range(icon_size):
            pixel_offset = (y * icon_size + x) * 4
            pixel_x, pixel_y = x + 0.5, y + 0.5
            if not is_inside_rounded_rectangle(pixel_x, pixel_y, body_left, body_top, body_right, body_bottom, body_corner_radius):
                continue
            pixel_color = background_color
            for bar_left, bar_top, bar_color in bars:
                if is_inside_rounded_rectangle(pixel_x, pixel_y, bar_left, bar_top, bar_left + bar_width, bar_bottom, 22 * scale):
                    pixel_color = bar_color
                    break
            pixels[pixel_offset:pixel_offset + 4] = bytes((pixel_color[0], pixel_color[1], pixel_color[2], 255))
    write_png_file(output_path, icon_size, icon_size, pixels)


def create_icns_file(resources_directory):
    """Builds AppIcon.icns with the tools that ship with macOS (sips, iconutil). Returns True on success."""
    if shutil.which("sips") is None or shutil.which("iconutil") is None:
        return False
    with tempfile.TemporaryDirectory() as temporary_directory:
        base_png_path = os.path.join(temporary_directory, "base.png")
        draw_application_icon(base_png_path, 512)
        iconset_directory = os.path.join(temporary_directory, "AppIcon.iconset")
        os.mkdir(iconset_directory)
        for base_size in (16, 32, 128, 256):
            for multiplier, suffix in ((1, ""), (2, "@2x")):
                pixel_size = base_size * multiplier
                subprocess.run(
                    ["sips", "-z", str(pixel_size), str(pixel_size), base_png_path,
                     "--out", os.path.join(iconset_directory, f"icon_{base_size}x{base_size}{suffix}.png")],
                    capture_output=True, check=True,
                )
        shutil.copy(base_png_path, os.path.join(iconset_directory, "icon_512x512.png"))
        subprocess.run(
            ["iconutil", "-c", "icns", iconset_directory, "-o", os.path.join(resources_directory, "AppIcon.icns")],
            capture_output=True, check=True,
        )
    return True


def set_up_python_environment_with_native_window_library():
    """
    Creates a private Python environment next to the settings and installs pywebview into it.
    Returns that environment's Python, or None if it could not be set up (then the browser is used).
    """
    environment_python = PYTHON_ENVIRONMENT_DIRECTORY / "bin" / "python3"
    print("Setting up the native window (pywebview). The first time this downloads a few megabytes…")
    try:
        if not environment_python.exists():
            if PYTHON_ENVIRONMENT_DIRECTORY.exists():
                shutil.rmtree(PYTHON_ENVIRONMENT_DIRECTORY)
            APPLICATION_SUPPORT_DIRECTORY.mkdir(parents=True, exist_ok=True)
            subprocess.run([sys.executable, "-m", "venv", str(PYTHON_ENVIRONMENT_DIRECTORY)], check=True)
        subprocess.run(
            [str(environment_python), "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--upgrade", "pip"],
            check=False,
        )
        subprocess.run(
            [str(environment_python), "-m", "pip", "install", "--disable-pip-version-check", "--upgrade", "pywebview"],
            check=True,
        )
        subprocess.run([str(environment_python), "-c", "import webview"], check=True, capture_output=True)
        return str(environment_python)
    except (subprocess.CalledProcessError, OSError) as environment_error:
        print(f"Could not install pywebview: {environment_error}")
        return None


def remove_previous_installation(install_directory):
    """Removes the app and data folder from when this program was called "Object Counter" (settings are copied first)."""
    if carry_over_settings_from_previous_name():
        print(f"Carried over your levels and keywords from {PREVIOUS_APPLICATION_NAME}.")
    previous_bundle_path = install_directory / f"{PREVIOUS_APPLICATION_NAME}.app"
    if previous_bundle_path.exists():
        shutil.rmtree(previous_bundle_path, ignore_errors=True)
        print(f"Removed the old app: {previous_bundle_path}")
    if PREVIOUS_APPLICATION_SUPPORT_DIRECTORY.exists() and CONFIGURATION_FILE_PATH.exists():
        shutil.rmtree(PREVIOUS_APPLICATION_SUPPORT_DIRECTORY, ignore_errors=True)


def install_application_bundle(install_directory, open_after_install):
    install_directory = Path(os.path.expanduser(install_directory))
    install_directory.mkdir(parents=True, exist_ok=True)
    remove_previous_installation(install_directory)
    bundle_path = install_directory / f"{APPLICATION_NAME}.app"
    contents_directory = bundle_path / "Contents"
    executables_directory = contents_directory / "MacOS"
    resources_directory = contents_directory / "Resources"

    if bundle_path.exists():
        shutil.rmtree(bundle_path)
    executables_directory.mkdir(parents=True)
    resources_directory.mkdir(parents=True)

    shutil.copy2(Path(__file__).resolve(), resources_directory / "objects_of_amaredon.py")

    environment_python_executable = set_up_python_environment_with_native_window_library()
    fallback_python_executable = sys.executable or "/usr/bin/python3"
    launcher_script = "\n".join([
        "#!/bin/bash",
        "# Starts Objects of Amaredon. With pywebview available it runs in its own native window;",
        "# otherwise it runs in the background and opens in the default browser.",
        'RESOURCES_DIRECTORY="$(cd "$(dirname "$0")/../Resources" && pwd)"',
        f'ENVIRONMENT_PYTHON={shlex.quote(environment_python_executable or "")}',
        f'FALLBACK_PYTHON={shlex.quote(fallback_python_executable)}',
        f'LOG_FILE={shlex.quote(str(LOG_FILE_PATH))}',
        'mkdir -p "$(dirname "$LOG_FILE")"',
        'if [ -n "$ENVIRONMENT_PYTHON" ] && [ -x "$ENVIRONMENT_PYTHON" ] && "$ENVIRONMENT_PYTHON" -c "import webview" >/dev/null 2>&1; then',
        '  exec "$ENVIRONMENT_PYTHON" "$RESOURCES_DIRECTORY/objects_of_amaredon.py" >> "$LOG_FILE" 2>&1',
        "fi",
        'if [ ! -x "$FALLBACK_PYTHON" ]; then FALLBACK_PYTHON="/usr/bin/python3"; fi',
        'nohup "$FALLBACK_PYTHON" "$RESOURCES_DIRECTORY/objects_of_amaredon.py" --browser >> "$LOG_FILE" 2>&1 &',
        "exit 0",
        "",
    ])
    launcher_path = executables_directory / "ObjectsOfAmaredon"
    launcher_path.write_text(launcher_script, encoding="utf-8")
    launcher_path.chmod(0o755)

    information_property_list = {
        "CFBundleName": APPLICATION_NAME,
        "CFBundleDisplayName": APPLICATION_NAME,
        "CFBundleIdentifier": APPLICATION_BUNDLE_IDENTIFIER,
        "CFBundleVersion": APPLICATION_VERSION,
        "CFBundleShortVersionString": APPLICATION_VERSION,
        "CFBundlePackageType": "APPL",
        "CFBundleExecutable": "ObjectsOfAmaredon",
        "LSMinimumSystemVersion": "10.13",
        "NSHighResolutionCapable": True,
    }
    try:
        if create_icns_file(str(resources_directory)):
            information_property_list["CFBundleIconFile"] = "AppIcon"
    except (subprocess.CalledProcessError, OSError) as icon_error:
        print(f"(Skipped the app icon: {icon_error})")

    with open(contents_directory / "Info.plist", "wb") as property_list_file:
        plistlib.dump(information_property_list, property_list_file)

    print()
    print(f"Installed: {bundle_path}")
    if environment_python_executable:
        print("It opens in its own window.")
    else:
        print("pywebview could not be installed, so the app opens in your browser instead.")
    print("You can open it from Spotlight, Launchpad or Finder, and drag it to the Dock.")
    if find_running_instance_url():
        print("Note: an older version is still running. Click Quit in its window, then reopen the app.")
    if open_after_install and sys.platform == "darwin":
        subprocess.run(["open", str(bundle_path)], check=False)


# --------------------------------------------------------------------------------------------
# The window (HTML, CSS and JavaScript)
# --------------------------------------------------------------------------------------------

PAGE_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Objects of Amaredon</title>
<style>
:root {
  color-scheme: light dark;
  --background: #f5f5f7;
  --panel: #ffffff;
  --panel-border: #e2e2e7;
  --text: #1d1d1f;
  --muted: #6e6e73;
  --accent: #0a84ff;
  --danger: #d70015;
  --input-background: #ffffff;
  --input-border: #c7c7cc;
  --chip-background: #eef0f4;
  --row-hover: #f2f4f8;
  --error-background: #fff0f0;
  --accent-text: #ffffff;
  --exception-color: #bf5af2;
}
@media (prefers-color-scheme: dark) {
  :root {
    --background: #1c1c1e;
    --panel: #2c2c2e;
    --panel-border: #3a3a3c;
    --text: #f5f5f7;
    --muted: #a1a1a6;
    --danger: #ff453a;
    --input-background: #1c1c1e;
    --input-border: #4a4a4e;
    --chip-background: #3a3a3c;
    --row-hover: #38383b;
    --error-background: #3a2222;
  }
}
/* Witness theme: deep teal background, warm tan text, green accents and white highlights. */
html[data-theme="witness"] {
  color-scheme: dark;
  --background: #041c21;
  --panel: #062329;
  --panel-border: #0f3b41;
  --text: #d1b897;
  --muted: #7f9b8f;
  --accent: #44b340;
  --accent-text: #041c21;
  --danger: #ff6e5c;
  --input-background: #031a1e;
  --input-border: #18505a;
  --chip-background: #0b3335;
  --row-hover: #0b3335;
  --error-background: #3a1c18;
  --exception-color: #7ad0c6;
}
/* Covenant theme: Blender-style slate-blue greys, soft light text, Blender blue highlights, orange accents, tight corners. */
html[data-theme="covenant"] {
  color-scheme: dark;
  --background: #1a1c23;
  --panel: #262932;
  --panel-border: #333744;
  --text: #dcdde1;
  --muted: #959aa6;
  --accent: #4772b3;
  --accent-text: #ffffff;
  --danger: #e5625c;
  --input-background: #1d1f26;
  --input-border: #3b404d;
  --chip-background: #353946;
  --row-hover: #30343f;
  --error-background: #3a2427;
  --exception-color: #f5a142;
}
html[data-theme="covenant"] .panel,
html[data-theme="covenant"] .category-card,
html[data-theme="covenant"] .category-column { border-radius: 6px; }
html[data-theme="covenant"] .level-tab { border-radius: 6px 6px 0 0; }
html[data-theme="covenant"] .level-card { border-top-left-radius: 0; }
html[data-theme="covenant"] button,
html[data-theme="covenant"] input[type="text"],
html[data-theme="covenant"] select { border-radius: 4px; }
html[data-theme="covenant"] .chip { border-radius: 4px; }
html[data-theme="covenant"] .chips input.chip-input { border-radius: 4px; }
html[data-theme="covenant"] .level-tab.selected { box-shadow: inset 0 2px 0 var(--accent); }
html[data-theme="witness"] .object-name.clickable:hover { color: var(--text); text-decoration: underline; }
* { box-sizing: border-box; }
body {
  margin: 0;
  font: 13px/1.45 -apple-system, BlinkMacSystemFont, "Helvetica Neue", Helvetica, sans-serif;
  background: var(--background);
  color: var(--text);
}
header {
  position: sticky; top: 0; z-index: 20;
  display: grid; grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr); align-items: center; gap: 16px;
  padding: 10px 20px;
  background: color-mix(in srgb, var(--panel) 92%, transparent);
  backdrop-filter: blur(12px);
  -webkit-backdrop-filter: blur(12px);
  border-bottom: 1px solid var(--panel-border);
}
header h1 { font-size: 16px; font-weight: 650; margin: 0; white-space: nowrap; }
.header-left, .header-center, .header-right { display: flex; align-items: center; gap: 10px; min-width: 0; }
.header-right { justify-content: flex-end; }
#last-scanned-text { color: var(--muted); font-size: 12px; white-space: nowrap; font-variant-numeric: tabular-nums; }
#status-text { color: var(--muted); font-size: 12px; flex: 1; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
#status-text.error { color: var(--danger); }
.layout {
  display: grid;
  grid-template-columns: var(--sidebar-width, 360px) 20px minmax(0, 1fr);
  gap: 0;
  padding: 20px;
  align-items: start;
}
@media (max-width: 960px) {
  .layout { grid-template-columns: minmax(0, 1fr); gap: 20px; }
  .sidebar-resizer { display: none; }
}
.sidebar-resizer {
  align-self: stretch;
  position: relative;
  cursor: col-resize;
  touch-action: none;
}
.sidebar-resizer::after {
  content: "";
  position: sticky; top: 72px;
  display: block;
  width: 4px; height: calc(100vh - 92px);
  margin: 0 auto;
  border-radius: 2px;
  background: transparent;
  transition: background 0.15s;
}
.sidebar-resizer:hover::after, body.resizing-sidebar .sidebar-resizer::after { background: var(--accent); }
body.resizing-sidebar { cursor: col-resize; user-select: none; -webkit-user-select: none; }
.sidebar { position: sticky; top: 72px; max-height: calc(100vh - 92px); overflow-y: auto; padding-right: 2px; }
@media (max-width: 960px) { .sidebar { position: static; max-height: none; } }
.panel {
  background: var(--panel);
  border: 1px solid var(--panel-border);
  border-radius: 12px;
  padding: 16px;
  margin-bottom: 20px;
}
.panel-title-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 10px; }
.panel h2 {
  font-size: 11px; font-weight: 650; letter-spacing: 0.06em; text-transform: uppercase;
  color: var(--muted); margin: 0;
}
.help { color: var(--muted); font-size: 12px; margin: 0 0 12px; }
input[type="text"], select {
  font: inherit; color: var(--text);
  background: var(--input-background);
  border: 1px solid var(--input-border);
  border-radius: 6px;
  padding: 5px 8px;
  min-width: 0;
}
/* Draw dropdowns ourselves: WebKit (the native window) otherwise uses the shaded macOS button look.
   The chevron is two small triangles in the theme's muted color. */
select {
  -webkit-appearance: none;
  appearance: none;
  padding-right: 26px;
  background-color: var(--input-background);
  background-image:
    linear-gradient(45deg, transparent 50%, var(--muted) 50%),
    linear-gradient(135deg, var(--muted) 50%, transparent 50%);
  background-position: calc(100% - 14px) 52%, calc(100% - 9px) 52%;
  background-size: 5px 5px, 5px 5px;
  background-repeat: no-repeat;
  cursor: pointer;
}
select:hover { border-color: var(--muted); }
input[type="text"]:focus, select:focus { outline: 2px solid color-mix(in srgb, var(--accent) 60%, transparent); outline-offset: 0; border-color: var(--accent); }
button {
  font: inherit; color: var(--text);
  background: var(--chip-background);
  border: 1px solid transparent;
  border-radius: 6px;
  padding: 5px 10px;
  cursor: pointer;
  white-space: nowrap;
}
button:hover { filter: brightness(0.96); }
@media (prefers-color-scheme: dark) { button:hover { filter: brightness(1.15); } }
button.primary { background: var(--accent); color: var(--accent-text); }
button.danger-text { background: transparent; color: var(--danger); }
button.icon-button { background: transparent; padding: 3px 6px; color: var(--muted); }
button.icon-button:hover { color: var(--text); background: var(--chip-background); }
button:disabled { opacity: 0.35; cursor: default; }
.category-card { border: 1px solid var(--panel-border); border-radius: 10px; padding: 10px; margin-bottom: 10px; }
.category-header { display: flex; align-items: center; gap: 6px; margin-bottom: 8px; }
.category-header input { flex: 1; font-weight: 600; }
.color-dot { width: 10px; height: 10px; border-radius: 50%; flex: none; display: inline-block; }
.chips { display: flex; flex-wrap: wrap; gap: 5px; align-items: center; }
.chip {
  display: inline-flex; align-items: center; gap: 2px;
  background: var(--chip-background);
  border-radius: 999px;
  padding: 2px 4px 2px 9px;
  font-size: 12px;
}
.chip button { background: transparent; padding: 0 5px; color: var(--muted); border-radius: 999px; line-height: 1.2; }
.chip button:hover { color: var(--danger); }
/* The keyword field fills the rest of the last row, but never gets narrower than its placeholder text;
   when there is not enough room left it moves onto its own row. */
.chips input.chip-input { flex: 1 1 140px; min-width: 140px; font-size: 12px; padding: 3px 10px; border-radius: 999px; }
.miscellaneous-row { display: flex; align-items: center; gap: 8px; padding: 6px 4px 0; color: var(--muted); }
.miscellaneous-row strong { color: var(--text); font-weight: 600; }
.toolbar { display: flex; gap: 8px; flex-wrap: wrap; }
table.overview { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; font-size: 12px; }
table.overview th, table.overview td {
  padding: 6px 0 6px 14px;
  text-align: right;
  white-space: nowrap;
  border-bottom: 1px solid var(--panel-border);
}
/* The level column takes the remaining width and cuts long names with "…";
   every count column is exactly as wide as its header or numbers need. */
table.overview th:first-child, table.overview td:first-child {
  width: 100%; max-width: 0;
  overflow: hidden; text-overflow: ellipsis;
  text-align: left; padding-left: 2px;
}
table.overview th:last-child, table.overview td:last-child { padding-right: 2px; }
table.overview thead .color-dot { vertical-align: 0; }
.overview-panel .toolbar button { padding: 3px 9px; font-size: 12px; }
.overview-panel .empty-state { padding: 12px 4px; }
.overview-panel .empty-state button { margin-top: 6px; }
table.overview th:first-child, table.overview td:first-child { text-align: left; }
table.overview thead th { font-size: 11px; color: var(--muted); font-weight: 600; }
table.overview tbody tr { cursor: pointer; }
table.overview tbody tr:hover { background: var(--row-hover); }
table.overview tfoot td { font-weight: 650; border-bottom: none; }
table.overview td.error-cell { color: var(--danger); font-size: 11px; }
/* Zero width + min-width 100% keeps the message from ever widening the table. */
table.overview .error-cell-text { width: 0; min-width: 100%; overflow: hidden; text-overflow: ellipsis; }
.level-card { scroll-margin-top: 80px; border-top-left-radius: 0; }
.level-tabs {
  display: flex; align-items: flex-end; gap: 4px;
  overflow-x: auto;
  margin-bottom: -1px;
  position: relative; z-index: 1;
  scrollbar-width: thin;
}
.level-tabs:empty { display: none; }
.level-tab {
  display: inline-flex; align-items: center; gap: 8px;
  background: transparent;
  border: 1px solid transparent;
  border-bottom: none;
  border-radius: 10px 10px 0 0;
  padding: 8px 14px;
  color: var(--muted);
  flex: none;
}
.level-tab:hover { color: var(--text); background: color-mix(in srgb, var(--panel) 55%, transparent); filter: none; }
.level-tab.selected {
  background: var(--panel);
  border-color: var(--panel-border);
  color: var(--text);
  font-weight: 600;
}
.level-tab .tab-count {
  font-size: 11px; font-variant-numeric: tabular-nums;
  background: var(--chip-background); border-radius: 999px; padding: 1px 7px;
  font-weight: 500; color: var(--muted);
}
.level-tab .tab-count.error { color: var(--danger); }
.level-tab.add-tab { color: var(--accent); }
table.overview tbody tr.selected-row td:first-child { font-weight: 650; }
table.overview tbody tr.selected-row { background: color-mix(in srgb, var(--accent) 10%, transparent); }
.level-card.highlight { box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent) 45%, transparent); transition: box-shadow 0.3s; }
.level-header { display: flex; align-items: center; gap: 8px; margin-bottom: 10px; }
.level-name-input { flex: 1; font-size: 16px !important; font-weight: 650; padding: 6px 10px !important; }
.total-badge { font-variant-numeric: tabular-nums; color: var(--muted); font-size: 12px; white-space: nowrap; }
.path-row { display: flex; gap: 8px; align-items: center; margin-bottom: 8px; }
.path-row input { flex: 1; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; }
.checkbox-label { display: inline-flex; align-items: center; gap: 6px; color: var(--muted); cursor: pointer; user-select: none; }
.subsection { margin-top: 14px; padding-top: 12px; border-top: 1px solid var(--panel-border); }
.subsection-title { font-weight: 600; margin-bottom: 2px; }
.exception-row { display: grid; grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr) auto; gap: 8px; align-items: center; margin-bottom: 6px; }
.level-body {
  display: grid;
  grid-template-columns: minmax(300px, 400px) minmax(0, 1fr);
  gap: 20px;
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px solid var(--panel-border);
  align-items: start;
}
.level-body > .exceptions-column { position: sticky; top: 72px; }
@media (max-width: 1200px) {
  .level-body { grid-template-columns: minmax(0, 1fr); }
  .level-body > .exceptions-column { position: static; }
}
.exception-arrow { color: var(--muted); }
.results-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 12px; margin-top: 8px; }
.category-column { border: 1px solid var(--panel-border); border-radius: 10px; overflow: hidden; display: flex; flex-direction: column; }
.category-column-header { display: flex; align-items: center; gap: 8px; padding: 8px 10px; border-bottom: 1px solid var(--panel-border); }
.category-column-header .name { font-weight: 600; flex: 1; }
.category-column-header .count { font-size: 18px; font-weight: 650; font-variant-numeric: tabular-nums; }
.object-list { list-style: none; margin: 0; padding: 4px 0; height: max(420px, calc(100vh - 230px)); overflow-y: auto; }
.object-list li { padding: 3px 10px; display: flex; flex-direction: column; cursor: default; }
.object-list li:hover { background: var(--row-hover); }
.object-name { word-break: break-word; }
.object-name.clickable { cursor: pointer; }
.object-name.clickable:hover { color: var(--accent); }
.object-meta { color: var(--muted); font-size: 11px; }
.object-meta .exception-tag { color: var(--exception-color); }
.empty-text { color: var(--muted); padding: 8px 10px; font-size: 12px; }
.error-box { background: var(--error-background); color: var(--danger); border-radius: 8px; padding: 8px 12px; margin-top: 10px; }
/* On wide windows the app fills the window exactly: the sidebar, the exceptions and each
   category list scroll on their own, while the level name, path and tabs stay in place. */
@media (min-width: 1201px) {
  body { height: 100vh; display: flex; flex-direction: column; overflow: hidden; }
  header { position: static; flex: none; }
  .layout { flex: 1; min-height: 0; grid-template-rows: minmax(0, 1fr); align-items: stretch; }
  .sidebar { position: static; top: auto; max-height: none; height: 100%; overflow-y: auto; }
  .sidebar-resizer::after { position: static; height: 100%; }
  main { display: flex; flex-direction: column; min-height: 0; }
  .level-tabs { flex: none; }
  #levels-container { flex: 1; min-height: 0; display: flex; flex-direction: column; }
  .level-card { flex: 1; min-height: 0; display: flex; flex-direction: column; margin-bottom: 0; }
  .level-header, .path-row { flex: none; }
  .level-body { flex: 1; min-height: 240px; align-items: stretch; }
  .level-body > .exceptions-column { position: static; overflow-y: auto; min-height: 0; padding-right: 4px; }
  .objects-column { display: flex; flex-direction: column; min-height: 0; }
  .level-results { flex: 1; min-height: 0; display: flex; flex-direction: column; }
  .results-grid { flex: 1; min-height: 0; grid-auto-rows: minmax(0, 1fr); }
  .category-column { min-height: 0; }
  .object-list { flex: 1; height: auto; min-height: 0; }
}
.empty-state { text-align: center; padding: 36px 16px; color: var(--muted); }
.empty-state p { margin: 0 0 14px; }
#filter-input { width: 220px; }
.theme-picker { display: inline-flex; align-items: center; gap: 6px; color: var(--muted); font-size: 12px; }
.theme-picker select { padding: 4px 26px 4px 8px; }
#disconnected-banner {
  display: none; position: fixed; bottom: 16px; left: 50%; transform: translateX(-50%);
  background: var(--danger); color: white; padding: 10px 16px; border-radius: 10px; z-index: 50;
  box-shadow: 0 6px 20px rgba(0,0,0,0.2);
}
</style>
</head>
<body>
<header>
  <div class="header-left">
    <h1>Objects of Amaredon</h1>
    <span id="status-text">Loading…</span>
  </div>
  <div class="header-center">
    <button id="refresh-button" title="Scan all folders again">Rescan</button>
    <span id="last-scanned-text">Last scanned: —</span>
  </div>
  <div class="header-right">
  <label class="theme-picker" title="Theme">Theme
    <select id="theme-select">
      <option value="default">Default</option>
      <option value="witness">Witness</option>
      <option value="covenant">Covenant</option>
    </select>
  </label>
  <input type="text" id="filter-input" placeholder="Filter objects by name…">
  <button id="quit-button" class="danger-text" title="Stop Objects of Amaredon">Quit</button>
  </div>
</header>

<div class="layout">
  <aside class="sidebar">
    <section class="panel overview-panel">
      <div class="panel-title-row">
        <h2>Overview</h2>
        <div class="toolbar">
          <button id="export-button" title="Download every object with its category as a CSV file">Export CSV</button>
          <button id="add-levels-button" class="primary" title="Add level folders">+ Level</button>
        </div>
      </div>
      <div id="overview-container"></div>
    </section>

    <section class="panel">
      <div class="panel-title-row">
        <h2>Categories &amp; keywords</h2>
        <button id="add-category-button">+ Category</button>
      </div>
      <p class="help">These apply to every level. Upper/lower case is ignored. Categories are checked top to bottom, and the first match wins.</p>
      <div id="categories-container"></div>
    </section>

    <section class="panel">
      <div class="panel-title-row"><h2>Matching</h2></div>
      <label class="checkbox-label" style="color:var(--text)"><input type="checkbox" id="whole-words-checkbox"> Match whole words only</label>
      <p class="help" style="margin:6px 0 0">On: “tree” matches PalmTree, palm_tree and Trees, but not Street. Words are split at capitals, digits, spaces, _ and -. Off: a keyword matches anywhere in the name.</p>
    </section>

    <p class="help" style="padding:0 4px">Only <code>.blend</code> files are counted, in the level folder and all its subfolders. Backups (.blend1), textures and other files are ignored.</p>
  </aside>

  <div class="sidebar-resizer" id="sidebar-resizer" title="Drag to resize · double-click to reset" role="separator" aria-orientation="vertical"></div>

  <main>
    <nav id="level-tabs-container" class="level-tabs" aria-label="Levels"></nav>
    <div id="levels-container"></div>
  </main>
</div>

<div id="disconnected-banner">Lost connection to Objects of Amaredon. Open the app again to continue.</div>

<script>
"use strict";

const SESSION_TOKEN = "__SESSION_TOKEN__";
const MISCELLANEOUS_CATEGORY_NAME = "Miscellaneous";
const CATEGORY_COLORS = ["#0a84ff", "#30b158", "#ff9f0a", "#bf5af2", "#ff375f", "#5ac8fa", "#a2845e", "#ffd60a"];
const MISCELLANEOUS_COLOR = "#8e8e93";

let configuration = null;
let resultsByLevelIdentifier = {};
let objectFilterText = "";
let saveTimer = null;
let latestRequestNumber = 0;
const SELECTED_LEVEL_STORAGE_KEY = "objectCounter.selectedLevelIdentifier";
let selectedLevelIdentifier = null;
try { selectedLevelIdentifier = localStorage.getItem(SELECTED_LEVEL_STORAGE_KEY); } catch (storageError) { /* ignore */ }

function ensureSelectedLevel() {
  if (!configuration.levels.some(level => level.id === selectedLevelIdentifier)) {
    selectedLevelIdentifier = configuration.levels.length ? configuration.levels[0].id : null;
  }
}

function selectLevel(levelIdentifier) {
  selectedLevelIdentifier = levelIdentifier;
  try { localStorage.setItem(SELECTED_LEVEL_STORAGE_KEY, levelIdentifier); } catch (storageError) { /* ignore */ }
  renderLevels();
  renderOverview();
}

// ---------------------------------------------------------------- themes

const THEME_STORAGE_KEY = "objectCounter.theme";
const AVAILABLE_THEMES = ["default", "witness", "covenant"];

function applyTheme(themeName) {
  const chosenTheme = AVAILABLE_THEMES.includes(themeName) ? themeName : "default";
  if (chosenTheme === "default") document.documentElement.removeAttribute("data-theme");
  else document.documentElement.setAttribute("data-theme", chosenTheme);
  document.getElementById("theme-select").value = chosenTheme;
  try { localStorage.setItem(THEME_STORAGE_KEY, chosenTheme); } catch (storageError) { /* ignore */ }
  return chosenTheme;
}

try { applyTheme(localStorage.getItem(THEME_STORAGE_KEY) || "default"); } catch (storageError) { /* ignore */ }

// ---------------------------------------------------------------- helpers

function createElement(tagName, properties = {}, children = []) {
  const createdElement = document.createElement(tagName);
  for (const [propertyName, propertyValue] of Object.entries(properties)) {
    if (propertyValue === undefined || propertyValue === null || propertyValue === false) continue;
    if (propertyName === "className") createdElement.className = propertyValue;
    else if (propertyName === "text") createdElement.textContent = propertyValue;
    else if (propertyName === "style") createdElement.style.cssText = propertyValue;
    else if (["value", "checked", "disabled", "selected", "open"].includes(propertyName)) createdElement[propertyName] = propertyValue;
    else if (propertyName.startsWith("on") && typeof propertyValue === "function") createdElement.addEventListener(propertyName.slice(2).toLowerCase(), propertyValue);
    else createdElement.setAttribute(propertyName, propertyValue);
  }
  for (const child of [].concat(children)) {
    if (child === null || child === undefined || child === false) continue;
    createdElement.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return createdElement;
}

function generateIdentifier() {
  if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
  return "level-" + Date.now().toString(36) + "-" + Math.random().toString(36).slice(2);
}

function folderNameFromPath(folderPath) {
  const trimmedPath = folderPath.replace(/\/+$/, "");
  return trimmedPath.split("/").pop() || trimmedPath;
}

function allCategoryNames() {
  return configuration.categories.map(category => category.name).concat([MISCELLANEOUS_CATEGORY_NAME]);
}

function colorForCategory(categoryName) {
  const categoryIndex = configuration.categories.findIndex(category => category.name === categoryName);
  return categoryIndex === -1 ? MISCELLANEOUS_COLOR : CATEGORY_COLORS[categoryIndex % CATEGORY_COLORS.length];
}

function levelDisplayName(level) {
  return level.name.trim() || "Untitled level";
}

function setStatus(message, isError = false) {
  const statusElement = document.getElementById("status-text");
  statusElement.textContent = message;
  statusElement.classList.toggle("error", isError);
}

async function callApi(path, body) {
  const requestOptions = {
    method: body === undefined ? "GET" : "POST",
    headers: { "X-Session-Token": SESSION_TOKEN, "Content-Type": "application/json" },
  };
  if (body !== undefined) requestOptions.body = JSON.stringify(body);
  const response = await fetch(path, requestOptions);
  let responsePayload = {};
  try { responsePayload = await response.json(); } catch (parseError) { /* ignore */ }
  if (!response.ok) throw new Error(responsePayload.error || `Request failed (${response.status})`);
  return responsePayload;
}

// ---------------------------------------------------------------- saving and scanning

function scheduleSave() {
  setStatus("Saving…");
  clearTimeout(saveTimer);
  saveTimer = setTimeout(saveAndScan, 350);
}

async function saveAndScan() {
  const requestNumber = ++latestRequestNumber;
  try {
    const response = await callApi("/api/config", configuration);
    if (requestNumber !== latestRequestNumber) return;
    applyResults(response.results);
    setStatus("Saved");
  } catch (requestError) {
    setStatus("Could not save: " + requestError.message, true);
  }
}

async function rescan() {
  clearTimeout(saveTimer);
  const requestNumber = ++latestRequestNumber;
  setStatus("Scanning…");
  try {
    const response = await callApi("/api/config", configuration);
    if (requestNumber !== latestRequestNumber) return;
    applyResults(response.results);
    setStatus("");
  } catch (requestError) {
    setStatus("Could not scan: " + requestError.message, true);
  }
}

function applyResults(results) {
  document.getElementById("last-scanned-text").textContent = "Last scanned: " + new Date().toLocaleTimeString();
  resultsByLevelIdentifier = {};
  for (const levelResult of results) resultsByLevelIdentifier[levelResult.levelIdentifier] = levelResult;
  renderOverview();
  renderLevelTabs();
  for (const level of configuration.levels) renderLevelResults(level);
}

// ---------------------------------------------------------------- chip editor (keywords, file types)

function createChipEditor(valueList, { placeholder, normalizeValue, onChange }) {
  const chipsContainer = createElement("div", { className: "chips" });

  function addValuesFromText(text) {
    let addedAny = false;
    for (const rawPiece of text.split(",")) {
      const newValue = normalizeValue(rawPiece);
      if (!newValue) continue;
      if (valueList.some(existingValue => existingValue.toLowerCase() === newValue.toLowerCase())) continue;
      valueList.push(newValue);
      addedAny = true;
    }
    return addedAny;
  }

  function redraw(focusInput) {
    chipsContainer.replaceChildren();
    valueList.forEach((value, valueIndex) => {
      chipsContainer.append(createElement("span", { className: "chip" }, [
        value,
        createElement("button", {
          title: "Remove", text: "×",
          onClick: () => { valueList.splice(valueIndex, 1); redraw(false); onChange(); },
        }),
      ]));
    });
    const chipInput = createElement("input", { type: "text", className: "chip-input", placeholder });
    chipInput.addEventListener("keydown", keyboardEvent => {
      if (keyboardEvent.key === "Enter" || keyboardEvent.key === ",") {
        keyboardEvent.preventDefault();
        if (addValuesFromText(chipInput.value)) { redraw(true); onChange(); }
        else chipInput.value = "";
      } else if (keyboardEvent.key === "Backspace" && chipInput.value === "" && valueList.length) {
        valueList.pop(); redraw(true); onChange();
      }
    });
    chipInput.addEventListener("paste", pasteEvent => {
      const pastedText = (pasteEvent.clipboardData || window.clipboardData).getData("text");
      if (pastedText.includes(",") || pastedText.includes("\n")) {
        pasteEvent.preventDefault();
        if (addValuesFromText(pastedText.replace(/\n/g, ","))) { redraw(true); onChange(); }
      }
    });
    chipInput.addEventListener("blur", () => {
      if (chipInput.value.trim() && addValuesFromText(chipInput.value)) { redraw(false); onChange(); }
    });
    chipsContainer.append(chipInput);
    if (focusInput) chipInput.focus();
  }

  redraw(false);
  return chipsContainer;
}

// ---------------------------------------------------------------- categories

function renderCategories() {
  const container = document.getElementById("categories-container");
  container.replaceChildren();

  configuration.categories.forEach((category, categoryIndex) => {
    const nameInput = createElement("input", { type: "text", value: category.name, "aria-label": "Category name" });
    nameInput.addEventListener("change", () => renameCategory(categoryIndex, nameInput));
    nameInput.addEventListener("keydown", keyboardEvent => { if (keyboardEvent.key === "Enter") nameInput.blur(); });

    container.append(createElement("div", { className: "category-card" }, [
      createElement("div", { className: "category-header" }, [
        createElement("span", { className: "color-dot", style: `background:${colorForCategory(category.name)}` }),
        nameInput,
        createElement("button", { className: "icon-button", title: "Move up (checked earlier)", text: "↑", disabled: categoryIndex === 0, onClick: () => moveCategory(categoryIndex, -1) }),
        createElement("button", { className: "icon-button", title: "Move down (checked later)", text: "↓", disabled: categoryIndex === configuration.categories.length - 1, onClick: () => moveCategory(categoryIndex, 1) }),
        createElement("button", { className: "icon-button", title: "Delete category", text: "✕", onClick: () => deleteCategory(categoryIndex) }),
      ]),
      createChipEditor(category.keywords, {
        placeholder: "Add keyword…",
        normalizeValue: rawValue => rawValue.trim(),
        onChange: scheduleSave,
      }),
    ]));
  });

  container.append(createElement("div", { className: "miscellaneous-row" }, [
    createElement("span", { className: "color-dot", style: `background:${MISCELLANEOUS_COLOR}` }),
    createElement("strong", { text: MISCELLANEOUS_CATEGORY_NAME }),
    createElement("span", { text: "— everything that matches no keyword" }),
  ]));
}

function isCategoryNameTaken(candidateName, ignoredIndex) {
  const lowercaseCandidate = candidateName.toLowerCase();
  if (lowercaseCandidate === MISCELLANEOUS_CATEGORY_NAME.toLowerCase()) return true;
  return configuration.categories.some((category, categoryIndex) => categoryIndex !== ignoredIndex && category.name.toLowerCase() === lowercaseCandidate);
}

function renameCategory(categoryIndex, nameInput) {
  const category = configuration.categories[categoryIndex];
  const previousName = category.name;
  const newName = nameInput.value.trim();
  if (!newName || isCategoryNameTaken(newName, categoryIndex)) {
    setStatus(newName ? `There is already a category called "${newName}".` : "A category needs a name.", true);
    nameInput.value = previousName;
    return;
  }
  if (newName === previousName) return;
  category.name = newName;
  for (const level of configuration.levels) {
    for (const levelException of level.exceptions) {
      if (levelException.category === previousName) levelException.category = newName;
    }
  }
  renderLevels();
  scheduleSave();
}

function moveCategory(categoryIndex, direction) {
  const targetIndex = categoryIndex + direction;
  if (targetIndex < 0 || targetIndex >= configuration.categories.length) return;
  const [movedCategory] = configuration.categories.splice(categoryIndex, 1);
  configuration.categories.splice(targetIndex, 0, movedCategory);
  renderCategories();
  renderLevels();
  scheduleSave();
}

function deleteCategory(categoryIndex) {
  const category = configuration.categories[categoryIndex];
  if (!confirm(`Delete the category "${category.name}" and its keywords?\nLevel exceptions that point to it will point to ${MISCELLANEOUS_CATEGORY_NAME} instead.`)) return;
  configuration.categories.splice(categoryIndex, 1);
  for (const level of configuration.levels) {
    for (const levelException of level.exceptions) {
      if (levelException.category === category.name) levelException.category = MISCELLANEOUS_CATEGORY_NAME;
    }
  }
  renderCategories();
  renderLevels();
  scheduleSave();
}

function addCategory() {
  let newName = "New category";
  let suffixNumber = 2;
  while (isCategoryNameTaken(newName, -1)) newName = `New category ${suffixNumber++}`;
  configuration.categories.push({ name: newName, keywords: [] });
  renderCategories();
  renderLevels();
  scheduleSave();
  const nameInputs = document.querySelectorAll("#categories-container .category-header input");
  const newNameInput = nameInputs[nameInputs.length - 1];
  if (newNameInput) { newNameInput.focus(); newNameInput.select(); }
}

// ---------------------------------------------------------------- overview table

function shortErrorText(errorMessage) {
  if (errorMessage.startsWith("Folder not found")) return "Folder not found";
  if (errorMessage.startsWith("No folder")) return "No folder chosen";
  if (errorMessage.startsWith("Could not read")) return "Could not read folder";
  return errorMessage;
}

function shortCategoryLabel(categoryName) {
  if (categoryName === MISCELLANEOUS_CATEGORY_NAME) return "Misc";
  return categoryName;
}

function renderOverview() {
  const container = document.getElementById("overview-container");
  container.replaceChildren();

  if (!configuration.levels.length) {
    container.append(createElement("div", { className: "empty-state" }, [
      createElement("p", { text: "No levels yet. Add the folders of your levels to start counting." }),
      createElement("button", { className: "primary", text: "+ Add level folders…", onClick: addLevelsFromFolderPicker }),
      createElement("br"),
      createElement("button", { text: "Add a level and type the path", onClick: () => addLevels([""]) }),
    ]));
    return;
  }

  const categoryNames = allCategoryNames();
  const columnTotals = categoryNames.map(() => 0);
  let grandTotal = 0;

  const headerRow = createElement("tr", {}, [
    createElement("th", { text: "Level" }),
    ...categoryNames.map(categoryName => createElement("th", { title: categoryName }, [
      createElement("span", { className: "color-dot", style: `background:${colorForCategory(categoryName)};margin-right:4px;width:8px;height:8px` }),
      shortCategoryLabel(categoryName),
    ])),
    createElement("th", { text: "Total" }),
  ]);

  const bodyRows = configuration.levels.map(level => {
    const levelResult = resultsByLevelIdentifier[level.id];
    const scrollToLevel = () => selectLevel(level.id);
    const rowClassName = level.id === selectedLevelIdentifier ? "selected-row" : undefined;
    if (!levelResult || levelResult.error) {
      return createElement("tr", { className: rowClassName, onClick: scrollToLevel }, [
        createElement("td", { text: levelDisplayName(level), title: levelDisplayName(level) }),
        createElement("td", { className: "error-cell", colspan: String(categoryNames.length + 1), title: levelResult ? levelResult.error : "" }, [
          createElement("div", { className: "error-cell-text", text: levelResult ? shortErrorText(levelResult.error) : "Scanning…" }),
        ]),
      ]);
    }
    const countsByCategoryName = {};
    for (const categoryResult of levelResult.categories) countsByCategoryName[categoryResult.name] = categoryResult.count;
    categoryNames.forEach((categoryName, columnIndex) => { columnTotals[columnIndex] += countsByCategoryName[categoryName] || 0; });
    grandTotal += levelResult.total;
    return createElement("tr", { className: rowClassName, onClick: scrollToLevel }, [
      createElement("td", { text: levelDisplayName(level), title: levelDisplayName(level) }),
      ...categoryNames.map(categoryName => createElement("td", { text: String(countsByCategoryName[categoryName] || 0) })),
      createElement("td", { text: String(levelResult.total) }),
    ]);
  });

  const footerRow = createElement("tr", {}, [
    createElement("td", { text: "All levels" }),
    ...columnTotals.map(columnTotal => createElement("td", { text: String(columnTotal) })),
    createElement("td", { text: String(grandTotal) }),
  ]);

  container.append(createElement("table", { className: "overview" }, [
    createElement("thead", {}, headerRow),
    createElement("tbody", {}, bodyRows),
    createElement("tfoot", {}, footerRow),
  ]));
}

// ---------------------------------------------------------------- levels

async function addLevelsFromFolderPicker() {
  setStatus("Choose one or more folders in the dialog…");
  try {
    const response = await callApi("/api/choose-folders", { multiple: true, startPath: "" });
    if (!response.paths.length) { setStatus("No folder chosen."); return; }
    addLevels(response.paths);
  } catch (requestError) {
    setStatus(requestError.message, true);
    addLevels([""]);
  }
}

function addLevels(folderPaths) {
  const newLevelIdentifiers = [];
  for (const folderPath of folderPaths) {
    const newLevel = { id: generateIdentifier(), name: folderPath ? folderNameFromPath(folderPath) : "", path: folderPath, exceptions: [] };
    configuration.levels.push(newLevel);
    newLevelIdentifiers.push(newLevel.id);
  }
  selectLevel(newLevelIdentifiers[0]);
  scheduleSave();
  const firstNewCard = document.getElementById(`level-card-${newLevelIdentifiers[0]}`);
  if (firstNewCard) {
    const nameInput = firstNewCard.querySelector(".level-name-input");
    if (nameInput) { nameInput.focus(); nameInput.select(); }
  }
}

async function chooseFolderForLevel(level) {
  setStatus("Choose the folder in the dialog…");
  try {
    const response = await callApi("/api/choose-folders", { multiple: false, startPath: level.path });
    if (!response.paths.length) { setStatus("No folder chosen."); return; }
    level.path = response.paths[0];
    if (!level.name.trim()) level.name = folderNameFromPath(level.path);
    renderLevels();
    renderOverview();
    scheduleSave();
  } catch (requestError) {
    setStatus(requestError.message, true);
  }
}

async function revealPath(pathToReveal) {
  try { await callApi("/api/reveal", { path: pathToReveal }); }
  catch (requestError) { setStatus(requestError.message, true); }
}

function moveLevel(levelIndex, direction) {
  const targetIndex = levelIndex + direction;
  if (targetIndex < 0 || targetIndex >= configuration.levels.length) return;
  const [movedLevel] = configuration.levels.splice(levelIndex, 1);
  configuration.levels.splice(targetIndex, 0, movedLevel);
  renderLevels();
  renderOverview();
  scheduleSave();
}

function removeLevel(levelIndex) {
  const level = configuration.levels[levelIndex];
  if (!confirm(`Remove the level "${levelDisplayName(level)}" from the list?\n(The folder itself is not touched.)`)) return;
  configuration.levels.splice(levelIndex, 1);
  delete resultsByLevelIdentifier[level.id];
  if (selectedLevelIdentifier === level.id && configuration.levels.length) {
    selectedLevelIdentifier = configuration.levels[Math.min(levelIndex, configuration.levels.length - 1)].id;
  }
  renderLevels();
  renderOverview();
  scheduleSave();
}

function createCategorySelect(selectedCategoryName, onSelect) {
  const categorySelect = createElement("select", {}, allCategoryNames().map(categoryName =>
    createElement("option", { value: categoryName, text: categoryName, selected: categoryName === selectedCategoryName })
  ));
  categorySelect.addEventListener("change", () => onSelect(categorySelect.value));
  return categorySelect;
}

function renderExceptions(level, exceptionsContainer) {
  exceptionsContainer.replaceChildren();
  level.exceptions.forEach((levelException, exceptionIndex) => {
    const keywordInput = createElement("input", { type: "text", value: levelException.keyword, placeholder: "Keyword in the name, e.g. building" });
    keywordInput.addEventListener("input", () => { levelException.keyword = keywordInput.value; scheduleSave(); });
    exceptionsContainer.append(createElement("div", { className: "exception-row" }, [
      keywordInput,
      createElement("span", { className: "exception-arrow", text: "→" }),
      createCategorySelect(levelException.category, selectedCategoryName => { levelException.category = selectedCategoryName; scheduleSave(); }),
      createElement("button", {
        className: "icon-button", title: "Remove exception", text: "✕",
        onClick: () => { level.exceptions.splice(exceptionIndex, 1); renderExceptions(level, exceptionsContainer); scheduleSave(); },
      }),
    ]));
  });
}

function renderLevelTabs() {
  const tabsContainer = document.getElementById("level-tabs-container");
  tabsContainer.replaceChildren();
  if (!configuration.levels.length) return;
  for (const level of configuration.levels) {
    const levelResult = resultsByLevelIdentifier[level.id];
    let countElement;
    if (!levelResult) countElement = createElement("span", { className: "tab-count", text: "…" });
    else if (levelResult.error) countElement = createElement("span", { className: "tab-count error", text: "!", title: levelResult.error });
    else countElement = createElement("span", { className: "tab-count", text: String(levelResult.total) });
    tabsContainer.append(createElement("button", {
      className: "level-tab" + (level.id === selectedLevelIdentifier ? " selected" : ""),
      role: "tab",
      "aria-selected": level.id === selectedLevelIdentifier ? "true" : "false",
      onClick: () => selectLevel(level.id),
    }, [levelDisplayName(level), countElement]));
  }
  tabsContainer.append(createElement("button", {
    className: "level-tab add-tab", title: "Add level folders", text: "+", onClick: addLevelsFromFolderPicker,
  }));
  const selectedTab = tabsContainer.querySelector(".level-tab.selected");
  if (selectedTab) selectedTab.scrollIntoView({ block: "nearest", inline: "nearest" });
}

function renderLevels() {
  const container = document.getElementById("levels-container");
  container.replaceChildren();
  ensureSelectedLevel();
  renderLevelTabs();

  configuration.levels.forEach((level, levelIndex) => {
    if (level.id !== selectedLevelIdentifier) return;
    const nameInput = createElement("input", { type: "text", className: "level-name-input", value: level.name, placeholder: "Level name" });
    nameInput.addEventListener("input", () => { level.name = nameInput.value; renderOverview(); renderLevelTabs(); scheduleSave(); });

    const pathInput = createElement("input", { type: "text", value: level.path, placeholder: "/Users/you/Project/Levels/Level01" });
    pathInput.addEventListener("input", () => { level.path = pathInput.value; scheduleSave(); });

    const exceptionsContainer = createElement("div");
    renderExceptions(level, exceptionsContainer);

    const objectsSection = [
      createElement("div", { className: "subsection-title", text: "Objects per category" }),
      createElement("div", { className: "level-results", id: `level-results-${level.id}` }),
    ];

    container.append(createElement("section", { className: "panel level-card", id: `level-card-${level.id}` }, [
      createElement("div", { className: "level-header" }, [
        nameInput,
        createElement("span", { className: "total-badge", id: `level-total-${level.id}` }),
        createElement("button", { className: "icon-button", title: "Move tab left", text: "←", disabled: levelIndex === 0, onClick: () => moveLevel(levelIndex, -1) }),
        createElement("button", { className: "icon-button", title: "Move tab right", text: "→", disabled: levelIndex === configuration.levels.length - 1, onClick: () => moveLevel(levelIndex, 1) }),
        createElement("button", { className: "danger-text", text: "Remove", onClick: () => removeLevel(levelIndex) }),
      ]),
      createElement("div", { className: "path-row" }, [
        pathInput,
        createElement("button", { text: "Choose…", onClick: () => chooseFolderForLevel(level) }),
        createElement("button", { text: "Show in Finder", onClick: () => revealPath(level.path) }),
      ]),
      createElement("div", { className: "level-body" }, [
      createElement("div", { className: "exceptions-column" }, [
        createElement("div", { className: "subsection-title", text: "Exceptions for this level" }),
        createElement("p", { className: "help", text: "Checked before the global keywords, top to bottom. Example: building → Tree makes everything with “building” in its name count as a tree on this level only." }),
        exceptionsContainer,
        createElement("button", {
          text: "+ Add exception",
          onClick: () => {
            level.exceptions.push({ keyword: "", category: configuration.categories.length ? configuration.categories[0].name : MISCELLANEOUS_CATEGORY_NAME });
            renderExceptions(level, exceptionsContainer);
            const keywordInputs = exceptionsContainer.querySelectorAll("input");
            keywordInputs[keywordInputs.length - 1].focus();
          },
        }),
      ]),
      createElement("div", { className: "objects-column" }, objectsSection),
      ]),
    ]));
    renderLevelResults(level);
  });
}

function objectMatchesFilter(foundObject) {
  if (!objectFilterText) return true;
  return foundObject.name.toLowerCase().includes(objectFilterText) || foundObject.relativeFolder.toLowerCase().includes(objectFilterText);
}

function renderLevelResults(level) {
  const container = document.getElementById(`level-results-${level.id}`);
  const totalBadge = document.getElementById(`level-total-${level.id}`);
  if (!container) return;
  container.replaceChildren();
  const levelResult = resultsByLevelIdentifier[level.id];

  if (!levelResult) {
    container.append(createElement("div", { className: "empty-text", text: "Scanning…" }));
    if (totalBadge) totalBadge.textContent = "";
    return;
  }
  if (levelResult.error) {
    container.append(createElement("div", { className: "error-box", text: levelResult.error }));
    if (totalBadge) totalBadge.textContent = "";
    return;
  }
  if (totalBadge) totalBadge.textContent = `${levelResult.total} object${levelResult.total === 1 ? "" : "s"}`;

  const resultsGrid = createElement("div", { className: "results-grid" });
  for (const categoryResult of levelResult.categories) {
    const visibleObjects = categoryResult.objects.filter(objectMatchesFilter);
    const objectList = createElement("ul", { className: "object-list" });
    for (const foundObject of visibleObjects) {
      const metaParts = [];
      if (foundObject.matchedKeyword) {
        metaParts.push(foundObject.fromException
          ? createElement("span", { className: "exception-tag", text: `exception “${foundObject.matchedKeyword}”` })
          : `matched “${foundObject.matchedKeyword}”`);
      }
      if (foundObject.relativeFolder) {
        if (metaParts.length) metaParts.push(" · ");
        metaParts.push(foundObject.relativeFolder);
      }
      const duplicateFiles = foundObject.duplicateFiles || [];
      if (duplicateFiles.length) {
        if (metaParts.length) metaParts.push(" · ");
        metaParts.push(createElement("span", {
          text: `+${duplicateFiles.length} duplicate file${duplicateFiles.length === 1 ? "" : "s"} ignored`,
          title: "Not counted again:\n" + duplicateFiles.join("\n"),
        }));
      }
      objectList.append(createElement("li", {}, [
        createElement("span", {
          className: "object-name clickable", text: foundObject.name,
          title: `${foundObject.fileName}\nClick to show in Finder`,
          onClick: () => revealPath(foundObject.absolutePath),
        }),
        metaParts.length ? createElement("span", { className: "object-meta" }, metaParts) : null,
      ]));
    }
    if (!visibleObjects.length) {
      objectList.append(createElement("li", { className: "empty-text", text: categoryResult.count ? "No objects match the filter" : "None" }));
    }
    const countText = objectFilterText && visibleObjects.length !== categoryResult.count
      ? `${visibleObjects.length} / ${categoryResult.count}`
      : String(categoryResult.count);
    resultsGrid.append(createElement("div", { className: "category-column", style: `border-top: 3px solid ${colorForCategory(categoryResult.name)}` }, [
      createElement("div", { className: "category-column-header" }, [
        createElement("span", { className: "name", text: categoryResult.name }),
        createElement("span", { className: "count", text: countText }),
      ]),
      objectList,
    ]));
  }
  container.append(resultsGrid);
}

// ---------------------------------------------------------------- export

function exportCsv() {
  const escapeCsvValue = value => {
    const text = value === null || value === undefined ? "" : String(value);
    return /[",\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
  };
  const csvRows = [["Level", "Category", "Object", "File name", "Subfolder", "Matched keyword", "From level exception"]];
  for (const level of configuration.levels) {
    const levelResult = resultsByLevelIdentifier[level.id];
    if (!levelResult || levelResult.error) continue;
    for (const categoryResult of levelResult.categories) {
      for (const foundObject of categoryResult.objects) {
        csvRows.push([levelDisplayName(level), categoryResult.name, foundObject.name, foundObject.fileName, foundObject.relativeFolder, foundObject.matchedKeyword || "", foundObject.fromException ? "yes" : "no"]);
      }
    }
  }
  const csvText = csvRows.map(csvRow => csvRow.map(escapeCsvValue).join(",")).join("\n");
  saveCsvText(csvText);
}

async function saveCsvText(csvText) {
  try {
    const response = await callApi("/api/save-csv", { csvText, suggestedFileName: "object-counts.csv" });
    if (response.savedPath) setStatus("Saved " + response.savedPath);
    return;
  } catch (saveError) {
    // Not on macOS: fall back to a browser download.
  }
  const downloadLink = createElement("a", { href: URL.createObjectURL(new Blob([csvText], { type: "text/csv" })), download: "object-counts.csv" });
  document.body.append(downloadLink);
  downloadLink.click();
  downloadLink.remove();
}

// ---------------------------------------------------------------- startup

function renderEverything() {
  configuration.theme = applyTheme(configuration.theme);
  document.getElementById("whole-words-checkbox").checked = configuration.matchWholeWords !== false;
  renderCategories();
  renderLevels();
  renderOverview();
}

async function quitApplication() {
  clearTimeout(saveTimer);
  try { await callApi("/api/config", configuration); } catch (requestError) { /* ignore */ }
  try { await callApi("/api/quit", {}); } catch (requestError) { /* ignore */ }
  document.body.replaceChildren(createElement("div", { className: "empty-state", style: "padding-top:120px" }, [
    createElement("p", { text: "Objects of Amaredon has stopped. You can close this tab." }),
  ]));
}

function startHeartbeat() {
  const banner = document.getElementById("disconnected-banner");
  setInterval(async () => {
    try { await callApi("/api/heartbeat", {}); banner.style.display = "none"; }
    catch (requestError) { banner.style.display = "block"; }
  }, 20000);
}

document.getElementById("add-category-button").addEventListener("click", addCategory);
document.getElementById("add-levels-button").addEventListener("click", addLevelsFromFolderPicker);
document.getElementById("refresh-button").addEventListener("click", rescan);
document.getElementById("export-button").addEventListener("click", exportCsv);
document.getElementById("theme-select").addEventListener("change", changeEvent => {
  configuration.theme = applyTheme(changeEvent.target.value);
  scheduleSave();
});
document.getElementById("whole-words-checkbox").addEventListener("change", changeEvent => {
  configuration.matchWholeWords = changeEvent.target.checked;
  scheduleSave();
});
document.getElementById("quit-button").addEventListener("click", quitApplication);
document.getElementById("filter-input").addEventListener("input", inputEvent => {
  objectFilterText = inputEvent.target.value.trim().toLowerCase();
  for (const level of configuration.levels) renderLevelResults(level);
});
window.addEventListener("focus", () => { if (configuration) rescan(); });

// ---------------------------------------------------------------- resizable sidebar

const SIDEBAR_WIDTH_STORAGE_KEY = "objectCounter.sidebarWidth";
const DEFAULT_SIDEBAR_WIDTH = 360;
const MINIMUM_SIDEBAR_WIDTH = 300;

function clampSidebarWidth(requestedWidth) {
  const maximumSidebarWidth = Math.max(MINIMUM_SIDEBAR_WIDTH, Math.round(window.innerWidth * 0.6));
  return Math.round(Math.min(Math.max(requestedWidth, MINIMUM_SIDEBAR_WIDTH), maximumSidebarWidth));
}

function applySidebarWidth(requestedWidth, saveWidth) {
  const sidebarWidth = clampSidebarWidth(requestedWidth);
  document.documentElement.style.setProperty("--sidebar-width", sidebarWidth + "px");
  if (saveWidth) {
    try { localStorage.setItem(SIDEBAR_WIDTH_STORAGE_KEY, String(sidebarWidth)); } catch (storageError) { /* ignore */ }
  }
  return sidebarWidth;
}

(function setUpSidebarResizer() {
  let savedSidebarWidth = DEFAULT_SIDEBAR_WIDTH;
  try { savedSidebarWidth = Number(localStorage.getItem(SIDEBAR_WIDTH_STORAGE_KEY)) || DEFAULT_SIDEBAR_WIDTH; } catch (storageError) { /* ignore */ }
  let currentSidebarWidth = applySidebarWidth(savedSidebarWidth, false);

  const resizer = document.getElementById("sidebar-resizer");
  const sidebar = document.querySelector(".sidebar");
  let dragStartPointerX = 0;
  let dragStartSidebarWidth = 0;

  resizer.addEventListener("pointerdown", pointerEvent => {
    if (pointerEvent.button !== 0) return;
    pointerEvent.preventDefault();
    resizer.setPointerCapture(pointerEvent.pointerId);
    dragStartPointerX = pointerEvent.clientX;
    dragStartSidebarWidth = sidebar.getBoundingClientRect().width;
    document.body.classList.add("resizing-sidebar");
  });
  resizer.addEventListener("pointermove", pointerEvent => {
    if (!resizer.hasPointerCapture(pointerEvent.pointerId)) return;
    currentSidebarWidth = applySidebarWidth(dragStartSidebarWidth + (pointerEvent.clientX - dragStartPointerX), false);
  });
  const finishDragging = pointerEvent => {
    if (!resizer.hasPointerCapture(pointerEvent.pointerId)) return;
    resizer.releasePointerCapture(pointerEvent.pointerId);
    document.body.classList.remove("resizing-sidebar");
    currentSidebarWidth = applySidebarWidth(currentSidebarWidth, true);
  };
  resizer.addEventListener("pointerup", finishDragging);
  resizer.addEventListener("pointercancel", finishDragging);
  resizer.addEventListener("dblclick", () => { currentSidebarWidth = applySidebarWidth(DEFAULT_SIDEBAR_WIDTH, true); });
  window.addEventListener("resize", () => { currentSidebarWidth = applySidebarWidth(currentSidebarWidth, false); });
})();

(async function initialize() {
  try {
    const response = await callApi("/api/config");
    configuration = response.configuration;
    renderEverything();
    applyResults(response.results);
    setStatus("");
    startHeartbeat();
  } catch (requestError) {
    setStatus("Could not load: " + requestError.message, true);
  }
})();
</script>
</body>
</html>
"""


# --------------------------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------------------------

def main():
    argument_parser = argparse.ArgumentParser(description="Count building, tree and other objects in level folders.")
    argument_parser.add_argument("--install", action="store_true", help="Create 'Objects of Amaredon.app' and open it.")
    argument_parser.add_argument("--install-directory", default="~/Applications", help="Where to put the app (default: ~/Applications).")
    argument_parser.add_argument("--no-open", action="store_true", help="With --install: do not open the app afterwards.")
    argument_parser.add_argument("--print", dest="print_summary", action="store_true", help="Print counts for all saved levels in the terminal.")
    argument_parser.add_argument("--objects", action="store_true", help="With --print: also list every object.")
    argument_parser.add_argument("--browser", action="store_true", help="Use a browser tab instead of the native window.")
    argument_parser.add_argument("--no-browser", action="store_true", help="With --browser: start the server without opening a tab.")
    argument_parser.add_argument("--port", type=int, default=0, help=f"Port for the local server (default: {PREFERRED_PORT_NUMBER}, or any free port).")
    parsed_arguments = argument_parser.parse_args()

    if parsed_arguments.install:
        install_application_bundle(parsed_arguments.install_directory, not parsed_arguments.no_open)
    elif parsed_arguments.print_summary:
        print_summary_to_terminal(parsed_arguments.objects)
    else:
        use_native_window = not (parsed_arguments.browser or parsed_arguments.no_browser)
        run_application(use_native_window, not parsed_arguments.no_browser, parsed_arguments.port)


if __name__ == "__main__":
    main()
