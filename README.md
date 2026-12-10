# autoClick_Python_MultiplePosition

A Windows GUI auto-clicker built with Python and Tkinter. Record a sequence of mouse clicks, keyboard presses/combos, and explicit delays, organize them into named presets with per-preset timing settings, and play them back in a loop.

## Features

* **Preset Management & Import/Export:** Save, load, overwrite-confirm, delete, **Import...**, and **Export...** named action sequences (with optional per-preset settings).
* **Unsaved Changes Protection:** Window title marks unsaved edits with `*` (`Auto Clicker - <preset>*`) and prompts to Save, Discard, or Cancel before switching presets or closing. Normal **Save** updates non-blockingly via the status bar.
* **Rich Action Types:**
    * **Mouse Click:** Configurable `(X, Y)` coordinates, **Move Before Click `(MC)`** DirectInput wiggle, mouse **Button** (`left`, `right`, `middle`), **Clicks** (`1`–`10`), **Hold (s)** duration, and optional per-step **Delay after (s)**.
    * **Key Press / Combo:** Searchable `pyautogui.KEYBOARD_KEYS` dropdown, **Capture Key** listener, `+`-separated combos (e.g., `ctrl+c` via `pyautogui.hotkey`), and optional **Delay after (s)**.
    * **Delay:** Explicit **Add Delay** step (`duration > 0` seconds) that pauses playback and resets the fixed-rate timer.
* **Action List Ergonomics:** Scrollable action list supporting **Move Up** / **Move Down** (`Alt+Up` / `Alt+Down`), **Duplicate**, **Remove Selected** (`Delete`), **Clear All**, double-click to edit, and an expanded right-click context menu (`Edit`, `Duplicate`, `Move Up`, `Move Down`, `Remove`).
* **Playback Options:** Configure **Click Interval** (`hours`, `mins`, `secs`, `milliseconds`), **Loops (`0=∞`)**, **Start Delay (s)**, **Jitter (s)**, and **Always on top**. Active steps are highlighted during playback, and finite runs report `Completed (N loops)`.
* **Point Capture & Customizable Hotkeys:**
    * Live `Cursor: (X, Y)` readout.
    * **Pick (3s)** countdown capture so you can position your cursor before recording.
    * **Hotkeys...** dialog to customize global **Start / Stop** (default `F6`) and **Add Position** (default `F8`) hotkeys (ignored while modal dialogs are open).
* **Multi-Threaded Execution:** Clicking runs in a background daemon thread with thread-safe UI marshaling and automatic release of any held mouse button on stop or error.
* **Input Backends:** Uses `pyautogui` for virtual-desktop / multi-monitor cursor positioning and keyboard presses/combos (`press` / `hotkey`), and `pydirectinput` for DirectInput mouse clicks (`mouseDown`/`mouseUp`) and relative cursor wiggle (`moveRel`).

## Platform & Permission Caveats

* **Windows Only:** `pydirectinput` relies on Windows Win32 APIs and is not supported on macOS or Linux.
* **Administrator / UAC Elevation:** Because `keyboard` uses low-level global hooks and Windows UIPI blocks lower-privilege processes from sending input to elevated windows, you must run Python (or the built `.exe`) **as Administrator** if you want hotkeys or clicks to work inside elevated/admin games or applications.
* **DPI Scaling & Multi-Monitor Coordinates:** The app calls `enable_dpi_awareness()` on startup before creating the Tkinter window so coordinates align across scaled displays, and `pyautogui.moveTo` supports virtual-desktop coordinates (including secondary or negative-coordinate monitors).
* **PyAutoGUI Corner Fail-Safe:** `pyautogui.FAILSAFE` is enabled by default. Moving the cursor to the top-left screen corner `(0, 0)` during `pyautogui` calls raises `FailSafeException`, safely stopping playback and releasing any held mouse button.

## Project Structure

* [app.py](app.py) — Tkinter main window (`AutoClickerApp`), hotkeys, live cursor/picker UI, and windowed crash logging.
* [controller.py](controller.py) — Headless UI-independent validation/parsing helpers, action-list reordering, and `AutoClickerController` state management.
* [dialogs.py](dialogs.py) — Modal `tk.Toplevel` dialog classes (`BaseModalDialog`, `AddKeyPressDialog`, `AddDelayDialog`, `EditActionDialog`, `HotkeysDialog`).
* [models.py](models.py) — Typed action and settings dataclasses (`ClickAction`, `KeyPressAction`, `DelayAction`, `PresetSettings`), validation, and label formatting.
* [clicker_core.py](clicker_core.py) — `InputDriver` abstraction (`SystemInputDriver`) and `ClickerThread` background execution loop with handler dispatch.
* [preset_manager.py](preset_manager.py) — `PresetStore` and atomic UTF-8 JSON persistence, migration, corruption backups, and import/export helpers.
* [tests/](tests/) — `pytest` unit test suite covering models, controller, preset storage, clicker core, and Tkinter UI behavior.

## Requirements

* **OS:** Windows 10 / 11
* **Python:** 3.10 or newer (with Tkinter included)
* **Runtime Python packages** (listed in [requirements.txt](requirements.txt)):
  * `keyboard`
  * `pyautogui`
  * `pydirectinput`

## Setup & Running from Source

1. **Create and activate a virtual environment (recommended):**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

2. **Install runtime dependencies:**
   ```powershell
   python -m pip install -r requirements.txt
   ```

3. **Run the application:**
   ```powershell
   python app.py
   ```

## Usage Notes

1. **Adding & Editing Actions:**
   * **Mouse Clicks:** Hover your mouse over the target location and press **F8** (or click **Pick (3s)** and move to the target during the 3-second countdown) to append a click action with **Move Before Click `(MC)`** enabled by default. Note: clicking the **"Add Pos (F8)"** button directly captures the button's own coordinates.
   * **Key Presses & Combos:** Click **Add Key**, pick from the `pyautogui.KEYBOARD_KEYS` dropdown, click **Capture Key** to detect a key, or type a `+`-separated combo (e.g., `ctrl+c`; normalized to lowercase and validated per key segment), with an optional **Delay after (s)**.
   * **Explicit Delays:** Click **Add Delay** to insert a standalone pause (`> 0` seconds) between steps.
   * **Editing & Reordering:** Double-click or right-click any item to **Edit** all action fields (button, click count, hold duration, per-step delay, `(MC)`, key/combo, or delay duration), **Duplicate**, **Move Up** (`Alt+Up`), **Move Down** (`Alt+Down`), or **Remove** (`Delete`).

2. **Presets, Settings & Persistence:**
   * Presets are stored as UTF-8 JSON via atomic writes in `%APPDATA%\AutoClicker\presets.json` (with `~/.auto_clicker/presets.json` as a non-Windows fallback).
   * Per-preset **Click Interval** (`hours`, `mins`, `secs`, `milliseconds`) and **Playback Options** (`max_loops`, `start_delay`, `jitter`) are stored atomically in the sibling file `%APPDATA%\AutoClicker\preset_settings.json`.
   * If no presets file exists yet, the app automatically migrates a local `presets.json` (leaving the original in place) or legacy `positions.json` (validated and saved before removing the legacy file) from the current working directory. If none exist, a `"default"` preset is created.
   * Corrupt or unreadable preset files are backed up beside the original as `*.corrupt.<YYYYMMDD_HHMMSS>.bak` and surfaced via a warning rather than being silently overwritten.
   * Use **Import...** / **Export...** to share or load single-preset JSON files (supports both `{name, actions, settings}` exports and plain action-list JSON arrays).

3. **Interval & Playback:**
   * **Click Interval** uses fixed-rate pacing (`next_time += interval`, clamped if an action overruns so missed ticks do not burst-catch up). Per-step **Delay after (s)** overrides the global interval for that step, and **Jitter (s)** adds a uniform random offset in `[-jitter, +jitter]` clamped to `>= 0`.
   * Editing controls are locked while clicking or stopping is in progress, so changes take effect on the next **Start**. Press your Start/Stop hotkey (default **F6**) or click **Stop** at any time to stop playback.
   * When run directly as `__main__`, unhandled exceptions and worker errors are written to `%APPDATA%\AutoClicker\autoclicker.log`.

## Running Tests

Install development dependencies (includes `pytest`, `ruff`, and `pyinstaller`) and run the test suite:

```powershell
python -m pip install -r requirements-dev.txt
pytest -v
```

## Building a Standalone Windows Executable (EXE)

This repository includes [auto_clicker.spec](auto_clicker.spec) for bundling `app.py` with PyInstaller in windowed mode (`console=False`).

1. **Install development dependencies (or `pyinstaller`):**
   ```powershell
   python -m pip install -r requirements-dev.txt
   ```

2. **Build the executable:**
   ```powershell
   pyinstaller auto_clicker.spec
   ```

3. **Locate your executable:**
   The bundled executable is created at `dist\AutoClicker.exe`.

> **Tip (Elevated Targets):** `auto_clicker.spec` defaults to `uac_admin=False`. If you need the packaged `.exe` to send clicks or capture global hotkeys inside Administrator-elevated games or tools, either run `AutoClicker.exe` as Administrator or set `uac_admin=True` in `auto_clicker.spec` before building. Because the build runs windowed (`console=False`), check `%APPDATA%\AutoClicker\autoclicker.log` if an unexpected error occurs.
