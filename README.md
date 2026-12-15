# DeckPad

A macOS menu-bar app for the **AJAZZ AKP03E** and **AJAZZ AKP05** macro pads.
Configure keys, knobs, navigation keys and the AKP05 touch strip with shortcuts, app launchers, URLs,
shell commands, status displays and more — without touching a terminal. Light and dark appearance included.

---

## Screenshots

**Main window (light)** — pages on the left, the device with live preview in the middle, the editor for the
selected key below it and the action catalog on the right. Keys can show live status from monitoring:

![Main window, light](docs/screenshots/01_hauptfenster_hell.png)

**Main window (dark)** — editing a toggle key with two states and two actions:

![Main window, dark](docs/screenshots/02_hauptfenster_dunkel.png)

**AKP05 touch strip** — live values with history graphs (network, CPU and RAM, Claude usage limits):

![Touch strip](docs/screenshots/03_touch_leiste.png)

**Settings → Monitoring** — hosts and services DeckPad checks in the background:

![Monitoring settings](docs/screenshots/04_einstellungen_ueberwachung.png)

*All screenshots use demo data (`python3 take_screenshots.py`).*

---

## Features

- **Two devices at the same time** — AJAZZ AKP03E (6 keys, 3 knobs, 3 navigation keys) and AJAZZ AKP05
  (10 keys, 4 knobs, touch strip), detected automatically, each with its own pages, active page and brightness
- **Main window like a stream deck editor** — page list with drag & drop, live device preview, inline editor,
  action catalog with search; changes go to the device immediately
- **Light, dark or follow macOS**
- **Key actions** — shortcuts, open app / URL, shell commands, multi-actions with delays, toggles with two
  states, timer and stopwatch, mic mute, Home Assistant services, Dante routing presets and
  "disconnect receivers" via the Dante Domain Manager API, page navigation
- **Long press** — a second action per key
- **Monitoring** — ping, HTTP, command with exit code, network throughput, Dante devices (DDM) and Home Assistant
  states shown on keys (green / yellow / red) and touch strip zones, with notifications on failure
- **Touch strip live values** — network down/up, CPU and RAM, Claude usage limits (5-hour and weekly, in
  percent, via a Claude Code status line script in `tools/`), each with a history graph
- **Pages per app** — a page can appear automatically while a given app is in front
- **Hide pages instead of deleting them** — hidden pages are skipped when paging, in the menu and for the
  per-app switching, but stay editable and can still be opened from a key ("go to page"), which makes them
  usable as sub-menus
- **OBSBOT plugin (built in, can be switched off)** — control an OBSBOT Talent 2 video mixer and OBSBOT Tail 2
  cameras: program and preview with transitions, fade to black, recording, freeze, screenshot, "video follows
  audio", streaming, graphics, audio channels with dB and level on the knobs and the strip, camera pan/tilt/zoom
  and presets, tracking, framing, focus, exposure and white balance. Keys, knobs and strip zones have their
  own editor with lists read live from the device; three ready-made pages are in the library
- **Import** of profiles from the AJAZZ / Stream Dock software (`.SDProfile`)
- **Libraries** — page templates (e.g. "Systemmonitor") and your own saved keys
- **Menu-bar only**, live event log, auto-reconnect, optional autostart at login

---

## Supported Devices

| Device | VID | PID | Status |
|--------|-----|-----|--------|
| AJAZZ AKP03E | `0x0300` | `0x3002` | Fully supported |
| AJAZZ AKP05 | `0x0300` | `0x3004` | Supported (keys, knobs, touch strip taps; the firmware does not report swipes) |

The HID protocol was reverse-engineered from USB captures. Device profiles live in `devices.py`.

---

## Requirements

- **macOS 13 Ventura or later** (Apple Silicon and Intel)
- Python 3.11+

```
pip install -r requirements.txt          # hidapi, Pillow, PySide6
pip install -r requirements-macos.txt   # pyobjc (AppKit, Quartz)
```

---

## Installation

### Option A — Run from source

```bash
git clone https://github.com/jlueschow/DeckPad.git
cd DeckPad
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -r requirements-macos.txt
python3 app_main.py
```

### Option B — Build a standalone .app

```bash
pip install pyinstaller
python3 create_app_icon.py   # generates assets/DeckPad.icns
pyinstaller DeckPad.spec
# -> dist/DeckPad.app  (~120 MB, fully self-contained)
```

Install to `/Applications` — always remove the old version first:

```bash
rm -rf /Applications/DeckPad.app
cp -R dist/DeckPad.app /Applications/
```

> **Note:** Using `cp -R` without removing the old app first merges the directories instead of replacing them — the old binary stays in place.

After installing, grant **Accessibility** access (see [Permissions](#permissions) below).

---

## Usage

After launching, **DeckPad** appears in the macOS menu bar.

| Menu item | Action |
|-----------|--------|
| Click the icon | Open context menu |
| **Einstellungen…** | Open the configuration window |
| **Szene:** | Shows the currently active scene |
| **Ereignis-Log…** | Open the real-time debug log |
| **Autostart** | Toggle launch-at-login |
| **Beenden** | Quit DeckPad |

### Main window

- **Pages** — add with `+`, drag to reorder, double-click to rename, right-click for more
  (hide / show, duplicate, show automatically for an app, save as template, delete)
- **Keys, knobs, strip zones** — click to edit in the panel below the device, press **Übernehmen** (⌘↩) to apply
- **Action catalog** — drag an entry onto a key or double-click it
- **Settings** — gear icon or ⌘, (appearance, device, monitoring, Dante DDM, Home Assistant, plugins)

### Hardware navigation

The three small navigation buttons on the device (◀ Home ▶) switch between scenes by default.  
You can override each nav button with any action from the button editor.

---

## Project Structure

```
app_main.py            # Entry point (QApplication first, then all imports)
app/
  menu_bar.py          # Menu-bar icon, context menu, signal routing, automatic page switching
  config_window.py     # Main window (pages, device preview, inspector, action catalog)
  preferences.py       # Settings window
  button_editor.py     # Key, knob and navigation key editors
  action_widgets.py    # Editors for toggles, multi-actions, timers, Home Assistant, Dante
  scene_widget.py      # Device preview
  library_panel.py     # Page and key libraries
  hid_thread.py        # HID polling (main thread, IOKit-safe), rendering, long press
  log_window.py        # Real-time event log
  styles.py            # Light and dark theme
config/
  config_manager.py    # Load/save config.json, page and key library
data/library/          # Built-in key library and page templates
tools/
  claude_limits_statusline.py  # Claude Code status line that also feeds the usage limits
akp03e.py, akp05.py    # HID drivers
devices.py             # Device profiles
actions.py             # Shortcuts, app launch, URL, shell, Dante routing
monitoring.py          # Background checks (ping, HTTP, command, throughput, DDM, Home Assistant)
runtime.py             # Stateful keys (toggle, timer, stopwatch, mic) and new actions
livedata.py            # Touch strip live values and history
icons.py               # Key and strip images (Pillow)
sdprofile_import.py    # Import of AJAZZ / Stream Dock profiles
plugins_loader.py      # Loader for private plugins (not part of this repository)
builtin_plugins.py     # Built-in plugin registry (on/off, page templates, editors)
obsbot_plugin.py       # OBSBOT plugin: which functions exist, how a choice is stored
talent.py              # OBSBOT Talent 2: HTTP API and OSC, state, key and strip display
tailcam.py             # OBSBOT Tail 2: camera settings over HTTP, framing over OSC, camera search
talentpreview.py       # Live pictures of the Talent scenes on keys
app/obsbot_editor.py   # Editor for OBSBOT keys, knobs and strip zones
app/obsbot_settings.py # OBSBOT settings (Talent password, camera addresses)
keychain.py            # Secrets in the macOS keychain (Home Assistant token)
DeckPad.spec           # PyInstaller build spec
```

User data (config, custom library) is stored in:  
`~/Library/Application Support/DeckPad/`

---

## macOS Notes

### Permissions

DeckPad needs **Accessibility** access to send keyboard shortcuts, scroll events and other synthetic input:

> **System Settings → Privacy & Security → Accessibility → add DeckPad**

When running from source (`python3 app_main.py`) the Terminal or Python binary needs this permission instead.

DeckPad will show a warning dialog on first launch if Accessibility access is missing, with a button to open System Settings directly.

> **After every reinstall:** macOS ties the Accessibility grant to the app's code signature. Replacing the `.app` bundle (even to the same path) creates a new identity — the old grant is silently revoked.  
> **After each reinstall you must:**  
> 1. Open System Settings → Privacy & Security → Accessibility  
> 2. Remove DeckPad from the list (`−`)  
> 3. Add it again (`+` → `/Applications/DeckPad.app`)  
> 4. Restart DeckPad

### HID access

On macOS, HID devices are accessible without special entitlements as long as the VID/PID matches a non-protected usage page. Both devices use usage page `0xFFA0` (vendor-defined), which is always accessible.

---

## Known Limitations

- **macOS only** — Windows support was prototyped but is not actively maintained  
- The `.app` bundle is not notarized; macOS Gatekeeper will warn on first launch (right-click → Open to bypass)
- App icons on buttons require an absolute path to a `.app` bundle
- A self-built `.app` contains locally generated SF Symbols (Apple artwork, not part of this repository):
  use it yourself, but do not redistribute it
- The OBSBOT functions were developed against one Talent 2 (firmware 1.1) and three Tail 2; the Tail 2
  framing key, streaming start and graphics keys have not been verified on a device
- Two identical device models at once are not selectable separately yet
- Dante actions require access to a Dante Domain Manager; radio domains are never changed

---

## Contributing

Bug reports and pull requests are welcome!

1. Fork the repository
2. Create a feature branch: `git checkout -b feature/my-feature`
3. Commit your changes
4. Open a pull request

Please keep commits focused and include a short description of the motivation.

---

## License

MIT — see [LICENSE](LICENSE).
