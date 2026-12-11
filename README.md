<div align="center">

# 🎯 Precise Pause

**Stand still for every Precise shot. Make more honey.**

An unofficial add-on for **Revolution Macro** in **Bee Swarm Simulator**, made for **🔴 red hives only**.

![Red hive only](https://img.shields.io/badge/hive-🔴%20red%20only-d73a49)
![Windows 10/11](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6?logo=windows&logoColor=white)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)
![Version 3.8.0](https://img.shields.io/badge/version-3.8.0-8F4EB4)
![MIT license](https://img.shields.io/badge/license-MIT-green)

</div>

---

When the macro walks over all **3 Precise Bee targets**, you get the **Precision buff**. Precise Pause spots it on screen and **pauses the macro right away**, so you stand still while the precise shot turns your pollen into honey. A couple of seconds later it **unpauses** the macro and keeps watching.

> [!WARNING]
> **Not made by, or affiliated with, Revolution Macro or Onett/Roblox.** It doesn't change Revolution's files and doesn't inject anything into Roblox. It only reads the screen and presses Revolution's own Pause button or its hotkeys.

## 📈 Results

<table align="center">
<tr>
<td align="center" width="50%">

### ❌ Without Precise Pause
# ~70 B / hour
<sub>2 hours tested, both around 70 B</sub>

</td>
<td align="center" width="50%">

### ✅ With Precise Pause
# 96 B+ / hour
<sub>never went below 96 B in an hour</sub>

</td>
</tr>
</table>

<div align="center">

**At least ~37 % more honey per hour** (96 B vs ~70 B). In the two hours below the gain was **~45 %**.

</div>

These are Revolution's own hourly reports from the same red-hive session, one hour right after the other (Dec 10, 2026):

<table>
<tr>
<th width="50%">✅ 17:00–18:00 · with Precise Pause · <b>104.5 B</b></th>
<th width="50%">❌ 18:00–19:00 · without · <b>71.86 B</b></th>
</tr>
<tr>
<td><a href="docs/withprecisepause.png"><img src="docs/withprecisepause.png" alt="Revolution hourly report with Precise Pause: 104.5 B honey"></a></td>
<td><a href="docs/withoutprecisepause.png"><img src="docs/withoutprecisepause.png" alt="Revolution hourly report without Precise Pause: 71.86 B honey"></a></td>
</tr>
</table>

What to look for in the reports:

| | With Precise Pause | Without |
|---|---|---|
| 🍯 Honey earned | **104.5 B** | 71.86 B |
| 🟣 Precision buff (average) | **9.34x**, held at 10x for most of the hour | 6.55x, keeps dropping and building back up |
| 🎒 Backpack | emptied in many small bursts, rarely full | fills to 100 % again and again |

<sub>Measured by the author on one setup. Your gain depends on your hive, gear and fields.</sub>

### 🎛️ Settings used for these results

The defaults now match these, except for three personal choices: the Micro-Converter key (it depends on your hotbar), beep, and the search area (it depends on your screen).

| Setting | Default | **Used for the results** |
|---|---|---|
| Pause for | 2 s | **2 s** |
| Then ignore changes for | 7 s | **7 s** |
| Only pause if backpack is | 30 % | **30 %** |
| Micro-Converter key | *(off)* | **5** |
| Use a Micro-Converter at | 100 % | **100 %** |
| Pause on | both | **both** (first success + every later success) |
| Icon match / Refill sensitivity | 80 % / 5 % | **80 % / 5 %** |
| Beep | on | **off** |
| Search area | automatic | **own rectangle** (drawn with F10 for the author's screen) |

<details>
<summary>📸 Screenshot of the settings window</summary>
<br>
<img src="docs/settingsiused.png" alt="Precise Pause settings used for the results" width="593">
</details>

## ⚙️ How it works

```mermaid
flowchart LR
    A["👀 Watch the buff bar<br/>up to 144×/s"] --> B{"Precision buff<br/>appears, stacks<br/>or renews?"}
    B -- no --> A
    B -- yes --> C{"Backpack full enough?<br/>(default 30 %)"}
    C -- no --> A
    C -- yes --> D["⏸️ Pause Revolution"]
    D --> E["🧍 Stand still 2 s<br/>while the shot converts"]
    E --> F["▶️ Unpause"]
    F --> G["🔕 Ignore buff changes<br/>(default 7 s)"]
    G --> A
```

* **Detection:** it reads only the small area of the screen around your buff bar, up to 144 times a second, and skips frames the game hasn't redrawn. The Precision icon is recognised by its exact purple and its dark arrow shape. Stacks are caught by reading the stack number (x2…x10), and renewals by how much of the icon is solid again. It reacts about **5 ms** after the game shows a change, and each check costs about **0.4 ms** of CPU.
* **Pausing:** Revolution ignores simulated key presses while it's running, so Precise Pause clicks Revolution's **Pause** button in the background (no mouse movement, no focus change). It unpauses with the **same** button, and falls back to F2/F1 if needed.
* **Backpack:** the Pollen bar is read about 30 times a second by measuring how much of it is coloured.

## ✅ Requirements

- 🔴 **A red hive.** Precise Bees and the Precision buff are what this is built around.
- 🤖 **Revolution Macro** (tested with 0.9d-hotfix3).
- 🪟 **Windows 10 or 11.**
- 🐍 Nothing else: the installer gets its own private copy of Python if you don't have one.

## 📦 Install (no Python needed)

1. Go to **[Releases](../../releases)** and download **`PrecisePause-Setup-vX.Y.zip`** from the latest release.
2. Unzip it and double-click **`PrecisePause-Setup.bat`**.
3. Pick a folder: **use your Revolution Macro folder** (the one with `RevolutionMacro.exe`). A `PrecisePause` folder is made inside it.
4. Wait a minute or two. The installer gets everything it needs by itself, including its own private copy of Python from python.org. Nothing else on your PC is changed.

It creates a Desktop shortcut called **"Revolution Macro + Precise Pause"**. Use that from now on to start Revolution.

> [!NOTE]
> Windows may say *"Windows protected your PC"* because the file isn't signed. Click **More info → Run anyway**. You can read every line of it here first.

- **Updating:** run the new `PrecisePause-Setup.bat` into the same folder. Your settings are kept.
- **Uninstalling:** run **`Uninstall Precise Pause.bat`** in the `PrecisePause` folder the installer made.

## 🕹️ Using it

1. Start Revolution with the **"Revolution Macro + Precise Pause"** shortcut. A 🎯 button appears on Revolution's window.
2. **Click the 🎯 button** (or press **F7**) so it turns **green = ON**.
3. Start your macro as usual.

**Right-click 🎯 → Settings** for everything else.

| Setting | Default | What it does |
|---|---|---|
| Pause for | 2 s | How long the macro stays paused after the buff appears, stacks or renews |
| Then ignore changes for | 7 s | After a pause, buff changes are ignored for this long (0 = off) |
| Only pause if backpack is | 30 % | Skip the pause when the backpack is emptier than this (0 = always pause) |
| Micro-Converter key | *(blank = off)* | Hotbar key of your Micro-Converters, e.g. `3` |
| Use a Micro-Converter at | 100 % | Presses that key **once** when the backpack reaches this; again only after it has been emptied |
| Pause / Start keys | F2 / F1 | Revolution's hotkeys, only used if its button can't be pressed |
| Beep | on | A sound on every pause |
| Search area (F10) | automatic | Draw a box around your buff bar if detection struggles |

### ⌨️ Hotkeys

| Key | What it does |
|---|---|
| **F7** | Turn Precise Pause on / off |
| **F8** | *Not needed.* Only for the older advanced detector (off by default): hover the Precision buff and press to use your own copy of the icon |
| **F9** | Record a 10 s debug clip of the buff bar |
| **F10** | Draw the search area around your buff bar |

### 💡 Tips

* **There's nothing to teach.** The Precision buff icon is built in, and the backpack bar is found on its own.
* Without a search box it watches the top-left of the game where the buff bar sits. If the buff is ever missed, press **F10** and draw a box around the buff bar: it then looks **only** inside that box (and keeps it in place if the game window is resized).
* The backpack is read from the game's **Pollen** bar (top middle). If it shows "Backpack: ?", use **Settings → Mark backpack bar…**.
* Set the Micro-Converter % **below** the point where Revolution goes back to the hive, or it will never be used.
* Every pause is logged with before/after pictures in the `debug` folder (the newest 300 are kept). Turn this off in Settings if you don't need it.

## 🗂️ Files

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
| `docs/` | The before/after hourly reports and the settings screenshot shown above |

## 🛠️ For developers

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

## 📄 License

MIT: see [LICENSE](LICENSE).
