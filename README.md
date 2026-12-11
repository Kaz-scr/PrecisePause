# 🎯 Precise Pause

**An unofficial add-on for Revolution Macro (Bee Swarm Simulator, red hive, Windows 10/11).**

When the macro walks over all **3 Precise Bee targets**, you get the **Precision buff**. Precise Pause spots it on screen and pauses the macro right away, so you stand still while the precise shot turns your pollen into honey. A couple of seconds later it unpauses the macro.

> ⚠️ **Not made by, or affiliated with, Revolution Macro or Onett/Roblox.** It doesn't change Revolution's files and doesn't inject anything into Roblox. It only reads the screen and presses Revolution's own Pause button or its hotkeys.

---

## Install (no Python needed)

1. Go to **[Releases](../../releases)** and download **`PrecisePause-Setup-vX.Y.zip`** from the latest release.
2. Unzip it and double-click **`PrecisePause-Setup.bat`**.
3. Pick a folder: **use your Revolution Macro folder** (the one with `RevolutionMacro.exe`). A `PrecisePause` folder is made inside it.
4. Wait a minute or two. The installer gets everything it needs by itself, including its own private copy of Python from python.org. Nothing else on your PC is changed.

It creates a Desktop shortcut called **"Revolution Macro + Precise Pause"**. Use that from now on to start Revolution.

> Windows may say *"Windows protected your PC"* because the file isn't signed. Click **More info → Run anyway**. You can read every line of it here first.

**Updating:** run the new `PrecisePause-Setup.bat` into the same folder. Your settings are kept.
**Uninstalling:** run **`Uninstall Precise Pause.bat`** in the `PrecisePause` folder the installer made.

---

## Using it

1. Start Revolution with the **"Revolution Macro + Precise Pause"** shortcut. A 🎯 button appears on Revolution's window.
2. **Click the 🎯 button** (or press **F7**) so it turns **green = ON**.
3. Start your macro as usual.

**Right-click 🎯 → Settings** for everything else.

| Setting | Default | What it does |
|---|---|---|
| Pause for | 2 s | How long the macro stays paused after the buff appears, stacks or renews |
| Then ignore changes for | 20 s | After a pause, buff changes are ignored for this long (0 = off) |
| Only pause if backpack is | 50 % | Skip the pause when the backpack is emptier than this (0 = always pause) |
| Micro-Converter key | *(blank = off)* | Hotbar key of your Micro-Converters, e.g. `3` |
| Use a Micro-Converter at | 75 % | Presses that key **once** when the backpack reaches this; again only after it has been emptied |
| Pause / Start keys | F2 / F1 | Revolution's hotkeys, only used if its button can't be pressed |
| Beep | on | A sound on every pause |
| Search area (F10) | automatic | Draw a box around your buff bar if detection struggles |

### Tips
* The buff is found on its own. If it isn't, press **F10** and draw a box around the buff bar at the top-left of the game.
* The backpack is read from the game's **Pollen** bar (top middle). If it shows "Backpack: ?", use **Settings → Mark backpack bar…**.
* Set the Micro-Converter % **below** the point where Revolution goes back to the hive, or it will never be used.
* Every pause is logged with before/after pictures in the `debug` folder (the newest 300 are kept). Turn this off in Settings if you don't need it.

---

## How it works (short version)

* **Detection:** it reads only the small area of the screen around your buff bar, up to 144 times a second, and skips frames the game hasn't redrawn. The Precision icon is recognised by its exact purple and its dark arrow shape. Stacks are caught by reading the stack number (x2…x10), and renewals by how much of the icon is solid again. It reacts about 5 ms after the game shows a change, and each check costs about 0.4 ms of CPU.
* **Pausing:** Revolution ignores simulated key presses while it's running, so Precise Pause clicks Revolution's **Pause** button in the background (no mouse movement, no focus change). It unpauses with the **same** button, and falls back to F2/F1 if needed.
* **Backpack:** the Pollen bar is read about 30 times a second by measuring how much of it is coloured.

## Files

| File | What it is |
|---|---|
| `precise_pause.py` | The app: settings window, hotkeys, main loop |
| `simple_detector.py` | Spots the Precision buff appearing / stacking / renewing |
| `detector.py` | Older "advanced" detector (optional) |
| `backpack.py` | Reads the backpack % from the Pollen bar |
| `revolution_buttons.py` | Presses Revolution's Pause/Resume button |
| `platform_io.py` | Windows helpers (screen, keys, windows) |
| `dock.py` | The 🎯 button on Revolution's window |
| `area_picker.py` | The draw-a-box tool (F10) |
| `debuglog.py` | The `debug` folder log and pictures |
| `default_icon.png` | The Precision buff icon |
| `build/` | The installer template and the script that builds `PrecisePause-Setup.bat` |

### Run from source
Python 3.10+ on Windows:
```
pip install -r requirements.txt
python precise_pause.py
```

### Build the installer yourself
```
python build/build_installer.py
```
This writes `dist/PrecisePause-Setup.bat` and `dist/PrecisePause-Setup.zip`.

## License
MIT: see [LICENSE](LICENSE).
