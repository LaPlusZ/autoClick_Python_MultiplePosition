# autoClick_Python_MultiplePosition

A Windows GUI auto-clicker built with Python and Tkinter. Record a sequence of mouse click coordinates and keyboard presses, organize them into named presets, and play them back in a loop at a configurable fixed-rate interval.

## Features

* **Preset Management:** Save, load, overwrite-confirm, and delete named action sequences.
* **Multiple Action Types:** Combine mouse clicks and keyboard presses in a single sequence.
* **Move Before Click `(MC)`:** Optionally perform a DirectInput relative mouse wiggle before clicking so games/applications register cursor movement.
* **Fixed-Rate Interval Timing:** Configure the interval across hours, minutes, seconds, and milliseconds.
* **Global Hotkeys:**
    * **Start / Stop (`F6`):** Toggle playback globally (ignored while modal dialogs are open).
    * **Add Position (`F8`):** Capture the current mouse cursor `(X, Y)` coordinates globally.
* **Action List Editing:** Right-click an action to edit coordinates, `(MC)` behavior, or key name, or select an action and click **Remove Selected**.
* **Multi-Threaded Execution:** Clicking runs in a background daemon thread with thread-safe UI marshaling and automatic mouse-button release on stop or error.
* **Input Backends:** Uses `pyautogui` for virtual-desktop / multi-monitor cursor positioning and keyboard presses (`pyautogui.press`), and `pydirectinput` for DirectInput mouse clicks (`mouseDown`/`mouseUp`) and relative cursor wiggle (`moveRel`).

## Platform & Permission Caveats

* **Windows Only:** `pydirectinput` relies on Windows Win32 APIs and is not supported on macOS or Linux.
* **Administrator / UAC Elevation:** Because `keyboard` uses low-level global hooks and Windows UIPI blocks lower-privilege processes from sending input to elevated windows, you must run Python (or the built `.exe`) **as Administrator** if you want hotkeys or clicks to work inside elevated/admin games or applications.
* **DPI Scaling & Multi-Monitor Coordinates:** The app calls `enable_dpi_awareness()` on startup before creating the Tkinter window so coordinates align across scaled displays, and `pyautogui.moveTo` supports virtual-desktop coordinates (including secondary or negative-coordinate monitors).
* **PyAutoGUI Corner Fail-Safe:** `pyautogui.FAILSAFE` is enabled by default. Moving the cursor to the top-left screen corner `(0, 0)` during `pyautogui` calls raises `FailSafeException`, safely stopping playback and releasing any held mouse button.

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

1. **Adding Actions:**
   * **Mouse Clicks:** Hover your mouse over the target location and press **F8** to append a click action with **Move Before Click `(MC)`** enabled by default. Note: clicking the **"Add Pos (F8)"** button with your mouse captures the button's own coordinates.
   * **Key Presses:** Click **"Add Key"** and enter a valid `pyautogui.KEYBOARD_KEYS` name (for example, `e`, `space`, `enter`, `f1`, `tab`; normalized to lowercase and validated on entry).
   * **Editing Actions:** Right-click any item in the list and choose **Edit** to adjust `(X, Y)` coordinates, toggle **Move Before Click**, or change the key name.

2. **Presets & Persistence:**
   * Presets are stored as UTF-8 JSON via atomic writes in `%APPDATA%\AutoClicker\presets.json` (with `~/.auto_clicker/presets.json` as a non-Windows fallback).
   * If no presets file exists yet, the app automatically migrates a local `presets.json` (leaving the original in place) or legacy `positions.json` (validated and saved before removing the legacy file) from the current working directory. If none exist, a `"default"` preset is created.
   * Corrupt or unreadable preset files are backed up beside the original as `*.corrupt.<YYYYMMDD_HHMMSS>.bak` and surfaced via a warning rather than being silently overwritten.
   * **Note:** Presets store action lists only; the **Click Interval** setting is global across presets and defaults to `300` milliseconds on launch.

3. **Interval & Playback:**
   * **Click Interval** uses fixed-rate pacing (`next_time += interval`, clamped if an action overruns so missed ticks do not burst-catch up). Changes take effect the next time you press **Start (F6)**.
   * Editing controls are locked while clicking or stopping is in progress. Press **F6** or click **Stop (F6)** at any time to stop playback.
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

> **Tip (Elevated Targets):** `auto_clicker.spec` defaults to `uac_admin=False`. If you need the packaged `.exe` to send clicks or capture `F6`/`F8` hotkeys inside Administrator-elevated games or tools, either run `AutoClicker.exe` as Administrator or set `uac_admin=True` in `auto_clicker.spec` before building. Because the build runs windowed (`console=False`), check `%APPDATA%\AutoClicker\autoclicker.log` if an unexpected error occurs.
