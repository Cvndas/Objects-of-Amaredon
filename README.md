# Objects of Amaredon

A small Mac app that counts the Blender objects in your level folders and sorts them into categories such as **Building**, **Tree** and **Miscellaneous**, based on keywords in the file names.

- Only `.blend` files are counted, in each level folder and all of its subfolders. Backups (`.blend1`, `.blend2`), textures and other files are ignored.
- Files with the same name (the part before `.blend`) count as one object, even when they sit in different subfolders.
- Keywords are set once for all levels. Each level can also have its own **exceptions**, for example "on this level, anything with `building` in its name is a Tree".

Everything is one Python file, `objects_of_amaredon.py`. There is nothing to compile.

---

## Requirements

- **macOS**
- **Python 3.9 or newer.** To check, open Terminal and run:

  ```
  python3 --version
  ```

  If Python is missing, macOS offers to install it. You can also install it from [python.org](https://www.python.org/downloads/macos/) or with Homebrew (`brew install python`).
- **An internet connection for the first install.** The installer downloads *pywebview*, a small library that gives the app its own window.

---

## Install

1. Download `objects_of_amaredon.py`, or clone this repository.
2. Open **Terminal** and run:

   ```
   python3 [path to objects_of_amaredon.py] --install
   ```

   Replace `[path to objects_of_amaredon.py]` with where the file is on your Mac. The easiest way is to type `python3 `, drag the file onto the Terminal window to fill in its path, and then type ` --install`.
3. Wait about a minute while it sets up. When it's done, **Objects of Amaredon** opens on its own.

The app is installed in the **Applications** folder inside your home folder (`~/Applications`). From now on you can start it from Spotlight, Launchpad or Finder, and drag it to your Dock to keep it there.

> If pywebview can't be installed (for example without internet), the app still works and opens in your web browser instead. Run the install command again later to get the native window.

---

## First use

1. Click **+ Level** (or the **+** at the end of the tab bar) and choose one or more level folders. You can pick several at once.
2. Give each level a name in the large name field at the top of its tab.
3. Edit the keywords under **Categories & Keywords** on the left. Type a keyword and press Enter to add it, or click **×** to remove one. **+ Category** adds a new category. Categories are checked from top to bottom, and the first match wins.
4. Add **exceptions** for a single level in that level's tab, if you need them. Exceptions are checked before the global keywords.

Everything saves automatically. Clicking an object shows it in Finder, and **Export CSV** saves the full list of objects as a spreadsheet file.

**Match whole words only** (on by default) means `tree` matches *PalmTree*, *palm_tree* and *Trees*, but not *Street*. A keyword can also span words: `windmill` matches *WindMill*.

---

## Updating to a new version

1. Click **Quit** in the app (or press Cmd+Q).
2. Run the install command again with the new file:

   ```
   python3 [path to objects_of_amaredon.py] --install
   ```

Your levels, keywords, exceptions and theme are kept.

If you used the older version called **Object Counter**, the installer carries your settings over and removes the old app.

---

## Where things are stored

| What | Where |
|---|---|
| The app | `~/Applications/Objects of Amaredon.app` |
| Your settings (levels, keywords, exceptions, theme) | `~/Library/Application Support/Objects of Amaredon/configuration.json` |
| The app's private Python environment | `~/Library/Application Support/Objects of Amaredon/python-environment` |
| Log file (useful when something goes wrong) | `~/Library/Logs/Objects of Amaredon.log` |

To back up your settings, copy `configuration.json`.

---

## Uninstall

Delete these and the app is gone completely:

- `~/Applications/Objects of Amaredon.app`
- `~/Library/Application Support/Objects of Amaredon` (this also deletes your settings)
- `~/Library/Logs/Objects of Amaredon.log`

---

## Troubleshooting

**The app doesn't open, or closes right away.**
Check the log file at `~/Library/Logs/Objects of Amaredon.log`. Running the install command again usually fixes a broken setup.

**It opens in my browser instead of its own window.**
pywebview isn't installed. Make sure you're online, then run the install command again.

**The window doesn't show up when I open the app.**
The app may already be running in the background. Open it again: a second launch brings the existing window to the front.

**"Folder not found" for a level.**
The folder was moved, renamed, or is on a drive that isn't connected (for example an external drive). Reconnect the drive, or click **Choose…** in that level's tab to point it at the new location.

---

## Command-line options

You don't need these for normal use.

```
python3 objects_of_amaredon.py --install                 Install the app and open it
python3 objects_of_amaredon.py --install --no-open       Install without opening
python3 objects_of_amaredon.py --install-directory /Applications
                                                         Install somewhere other than ~/Applications
python3 objects_of_amaredon.py                           Run without installing
python3 objects_of_amaredon.py --browser                 Run in a browser tab instead of a window
python3 objects_of_amaredon.py --print                   Print the counts for all levels in Terminal
python3 objects_of_amaredon.py --print --objects         Also list every object
```