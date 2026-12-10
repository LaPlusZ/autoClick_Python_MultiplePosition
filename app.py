import copy
import ctypes
import inspect
import logging
import math
import os
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
import keyboard
import pyautogui

# Import our separated modules
import preset_manager
from clicker_core import ClickerThread

logger = logging.getLogger("AutoClicker")

_TK_KEYSYM_MAP = {
    "return": "enter",
    "kp_enter": "enter",
    "control_l": "ctrl",
    "control_r": "ctrl",
    "shift_l": "shift",
    "shift_r": "shift",
    "alt_l": "alt",
    "alt_r": "alt",
    "win_l": "win",
    "win_r": "win",
    "super_l": "win",
    "super_r": "win",
    "prior": "pageup",
    "next": "pagedown",
    "caps_lock": "capslock",
    "num_lock": "numlock",
    "scroll_lock": "scrolllock",
    "print": "printscreen",
    "escape": "esc",
    "period": ".",
    "comma": ",",
    "slash": "/",
    "backslash": "\\",
    "minus": "-",
    "equal": "=",
    "plus": "+",
    "bracketleft": "[",
    "bracketright": "]",
    "semicolon": ";",
    "apostrophe": "'",
    "grave": "`",
}


def get_log_file_path():
    """Return the default OS-appropriate path for windowed crash logs."""
    if os.name == "nt":
        appdata = os.environ.get("APPDATA", "").strip()
        if appdata:
            return os.path.join(appdata, "AutoClicker", "autoclicker.log")
    return os.path.join(os.path.expanduser("~"), ".auto_clicker", "autoclicker.log")


def _log_uncaught_exception(exc_type, exc_value, exc_traceback):
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc_value, exc_traceback)
        return
    logger.critical(
        "Uncaught exception",
        exc_info=(exc_type, exc_value, exc_traceback),
    )


def configure_logging(log_file=None):
    """Configure UTF-8 file logging and global exception hook, returning the log path."""
    target_path = get_log_file_path() if log_file is None else os.fspath(log_file)
    resolved_path = os.path.abspath(target_path)
    parent_dir = os.path.dirname(resolved_path)
    os.makedirs(parent_dir, exist_ok=True)

    logger.setLevel(logging.INFO)
    existing_same = False
    for handler in list(logger.handlers):
        if isinstance(handler, logging.FileHandler):
            if os.path.abspath(handler.baseFilename) == resolved_path:
                existing_same = True
            else:
                logger.removeHandler(handler)
                handler.close()

    if not existing_same:
        file_handler = logging.FileHandler(resolved_path, encoding="utf-8")
        file_handler.setLevel(logging.INFO)
        file_handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        )
        logger.addHandler(file_handler)

    sys.excepthook = _log_uncaught_exception
    return resolved_path


def install_tk_exception_hook(root):
    """Install a Tkinter callback exception handler that logs uncaught UI errors."""
    def report_callback_exception(exc_type, exc_value, exc_traceback):
        logger.error(
            "Tkinter callback exception",
            exc_info=(exc_type, exc_value, exc_traceback),
        )

    root.report_callback_exception = report_callback_exception


def enable_dpi_awareness():
    """Enable Windows DPI awareness before creating the Tk root window."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


class AutoClickerApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Auto Clicker")
        self.root.resizable(True, True)
        self.root.configure(bg="#F1F1F1")

        # Application State
        self.click_positions = []
        self.presets = {}
        self.preset_settings = {}
        self.clicker_thread = None
        self._stopping = False
        self._stopping_thread = None
        self._worker_error = None
        self._modal_open = False
        self._active_dialog = None
        self._dirty = False
        self._current_preset_name = ""
        self._suppress_dirty_trace = False
        self._suppress_preset_trace = False
        self._cursor_after_id = None
        self._pick_after_id = None
        self._pick_remaining = 0
        self.toggle_hotkey = "F6"
        self.add_pos_hotkey = "F8"
        self._hotkey_handles = []
        self.interval_entries = []
        self.playback_widgets = []

        # Build the GUI
        self.create_preset_frame()
        self.create_interval_frame()
        self.create_playback_frame()
        self.create_position_frame()
        self.create_control_frame()
        self.create_status_bar()
        self.root.update_idletasks()
        self.root.minsize(self.root.winfo_reqwidth(), self.root.winfo_reqheight())

        # Bind listbox shortcuts, context menu & window close cleanup
        self.listbox.bind("<Button-3>", self.on_right_click)
        self.listbox.bind("<Double-Button-1>", lambda _e: self.edit_selected())
        self.listbox.bind("<Delete>", lambda _e: self.remove_position())
        self.listbox.bind("<Alt-Up>", self.move_action_up)
        self.listbox.bind("<Alt-Down>", self.move_action_down)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        # Setup Hotkeys (marshaled onto the Tk main thread)
        self._register_hotkeys()

        # Load initial data
        self.load_all_presets()

        # Start live cursor readout
        self._update_cursor_preview()

    # --- Thread-safe Dispatch, Hotkeys & Modal Helpers ---
    def _dispatch_to_ui(self, callback):
        try:
            self.root.after(0, callback)
        except (tk.TclError, RuntimeError):
            pass

    def _on_f6_hotkey(self):
        self._dispatch_to_ui(self._handle_f6_hotkey)

    def _on_f8_hotkey(self):
        self._dispatch_to_ui(self._handle_f8_hotkey)

    def _handle_f6_hotkey(self):
        if self._modal_open:
            return
        self.toggle_clicking()

    def _handle_f8_hotkey(self):
        if self._modal_open:
            return
        self.add_current_position()

    def _unregister_hotkeys(self):
        remove_fn = getattr(keyboard, "remove_hotkey", None)
        if callable(remove_fn) and self._hotkey_handles:
            for handle in list(self._hotkey_handles):
                try:
                    remove_fn(handle)
                except Exception:
                    pass
            self._hotkey_handles.clear()
            return
        self._hotkey_handles.clear()
        try:
            keyboard.unhook_all_hotkeys()
        except Exception:
            pass

    def _register_hotkeys(self):
        if self._hotkey_handles:
            self._unregister_hotkeys()
        h1 = keyboard.add_hotkey(self.toggle_hotkey, self._on_f6_hotkey)
        h2 = keyboard.add_hotkey(self.add_pos_hotkey, self._on_f8_hotkey)
        self._hotkey_handles = [
            h if h is not None else name
            for h, name in ((h1, self.toggle_hotkey), (h2, self.add_pos_hotkey))
        ]

    def _update_hotkey_labels(self):
        self.start_button.config(text=f"Start ({self.toggle_hotkey})")
        self.stop_button.config(text=f"Stop ({self.toggle_hotkey})")
        self.add_pos_button.config(text=f"Add Pos ({self.add_pos_hotkey})")

    def _is_busy(self):
        return self._stopping or (
            self.clicker_thread is not None and self.clicker_thread.is_alive()
        )

    def _show_modal_message(self, dialog_func, *args, **kwargs):
        was_open = self._modal_open
        self._modal_open = True
        try:
            return dialog_func(*args, **kwargs)
        finally:
            self._modal_open = was_open

    def _mark_dirty(self, dirty=True):
        self._dirty = bool(dirty)
        preset = self.current_preset_var.get() or self._current_preset_name
        suffix = "*" if self._dirty else ""
        if preset:
            self.root.title(f"Auto Clicker - {preset}{suffix}")
        else:
            self.root.title(f"Auto Clicker{suffix}")

    def _on_setting_var_change(self, *_args):
        if not self._suppress_dirty_trace and not self._is_busy():
            self._mark_dirty(True)

    def _confirm_unsaved_changes(self):
        if not self._dirty:
            return True
        choice = self._show_modal_message(
            messagebox.askyesnocancel,
            "Unsaved Changes",
            "You have unsaved changes. Save before continuing?",
        )
        if choice is None:
            return False
        if choice is True:
            return bool(self.save_current_preset())
        return True

    # --- Preset Management ---
    def create_preset_frame(self):
        preset_frame = tk.LabelFrame(self.root, text="Preset Management")
        preset_frame.pack(fill="x", padx=10, pady=(10, 5))

        top_row = tk.Frame(preset_frame)
        top_row.pack(fill="x", padx=5, pady=(5, 2))

        self.current_preset_var = tk.StringVar(self.root)
        self.current_preset_var.trace_add("write", self.on_preset_select)

        self.preset_menu = tk.OptionMenu(top_row, self.current_preset_var, "")
        self.preset_menu.config(width=19)
        self.preset_menu.pack(side=tk.LEFT, padx=(0, 5))

        self.save_preset_button = tk.Button(top_row, text="Save", command=self.save_current_preset, width=10)
        self.save_preset_button.pack(side=tk.LEFT, padx=(0, 5))
        self.save_as_preset_button = tk.Button(top_row, text="Save As...", command=self.save_preset_as, width=10)
        self.save_as_preset_button.pack(side=tk.LEFT, padx=(0, 5))
        self.delete_preset_button = tk.Button(top_row, text="Delete", command=self.delete_current_preset, width=10)
        self.delete_preset_button.pack(side=tk.LEFT)

        bottom_row = tk.Frame(preset_frame)
        bottom_row.pack(fill="x", padx=5, pady=(2, 5))

        self.import_preset_button = tk.Button(bottom_row, text="Import...", command=self.import_preset_dialog, width=10)
        self.import_preset_button.pack(side=tk.LEFT, padx=(0, 5))
        self.export_preset_button = tk.Button(bottom_row, text="Export...", command=self.export_preset_dialog, width=10)
        self.export_preset_button.pack(side=tk.LEFT, padx=(0, 5))
        self.hotkeys_button = tk.Button(bottom_row, text="Hotkeys...", command=self.open_hotkeys_dialog, width=10)
        self.hotkeys_button.pack(side=tk.LEFT, padx=(0, 5))

        self.cursor_pos_label = tk.Label(bottom_row, text="Cursor: (0, 0)", anchor="e")
        self.cursor_pos_label.pack(side=tk.RIGHT, padx=(5, 0))

    def load_all_presets(self):
        self.presets = preset_manager.load_presets()
        warning = preset_manager.get_last_load_warning()
        self.preset_settings = preset_manager.load_preset_settings()
        self.update_preset_menu()

        self._dirty = False
        if self.presets:
            first_preset_name = sorted(self.presets.keys())[0]
            self.current_preset_var.set(first_preset_name)
        else:
            self._current_preset_name = ""
            self.current_preset_var.set("")
            self._mark_dirty(False)

        if warning:
            self.update_status(f"Preset warning: {warning}")
            self._show_modal_message(messagebox.showwarning, "Preset Warning", warning)

    def update_preset_menu(self):
        menu = self.preset_menu["menu"]
        menu.delete(0, "end")
        sorted_presets = sorted(self.presets.keys())
        for name in sorted_presets:
            menu.add_command(label=name, command=lambda value=name: self.current_preset_var.set(value))

    def _apply_preset_settings(self, preset_name):
        settings = self.preset_settings.get(preset_name, {})
        self._suppress_dirty_trace = True
        try:
            self.hours_var.set(str(settings.get("hours", "0")))
            self.mins_var.set(str(settings.get("mins", "0")))
            self.secs_var.set(str(settings.get("secs", "0")))
            self.milliseconds_var.set(str(settings.get("milliseconds", "300")))
            self.max_loops_var.set(str(settings.get("max_loops", "0")))
            start_delay = settings.get("start_delay", 0)
            jitter = settings.get("jitter", 0)
            self.start_delay_var.set("0" if start_delay == 0 else f"{float(start_delay):g}")
            self.jitter_var.set("0" if jitter == 0 else f"{float(jitter):g}")
        finally:
            self._suppress_dirty_trace = False

    def _collect_preset_settings(self):
        interval_vars = {
            "hours": self.hours_var.get().strip(),
            "mins": self.mins_var.get().strip(),
            "secs": self.secs_var.get().strip(),
            "milliseconds": self.milliseconds_var.get().strip(),
        }
        for key, raw in interval_vars.items():
            try:
                val = float(raw)
            except ValueError:
                raise ValueError(f"Invalid {key} interval value.")
            if not math.isfinite(val) or val < 0:
                raise ValueError(f"Invalid {key} interval value.")

        options = self.get_playback_options()
        if options is None:
            raise ValueError("Invalid playback options.")

        return {
            **interval_vars,
            "max_loops": 0 if options["max_loops"] is None else options["max_loops"],
            "start_delay": options["start_delay"],
            "jitter": options["jitter"],
        }

    def on_preset_select(self, *args):
        if self._suppress_preset_trace:
            return
        if self._is_busy():
            if self._current_preset_name:
                self._suppress_preset_trace = True
                try:
                    self.current_preset_var.set(self._current_preset_name)
                finally:
                    self._suppress_preset_trace = False
            return

        selected_preset = self.current_preset_var.get()
        if selected_preset not in self.presets:
            return

        if self._dirty and selected_preset != self._current_preset_name:
            if not self._confirm_unsaved_changes():
                self._suppress_preset_trace = True
                try:
                    self.current_preset_var.set(self._current_preset_name)
                finally:
                    self._suppress_preset_trace = False
                return

        self.click_positions = copy.deepcopy(self.presets[selected_preset])
        self._current_preset_name = selected_preset
        self._apply_preset_settings(selected_preset)
        self._mark_dirty(False)
        self.update_listbox(select_index=0 if self.click_positions else None)
        self.update_status(f"Loaded preset: {selected_preset}")

    def _save_presets_safely(self, candidate_presets, candidate_settings=None):
        try:
            preset_manager.save_presets(candidate_presets)
            if candidate_settings is not None:
                preset_manager.save_preset_settings(candidate_settings)
            return True
        except (OSError, ValueError) as exc:
            self.update_status(f"Error saving presets: {exc}")
            self._show_modal_message(
                messagebox.showerror,
                "Save Error",
                f"Failed to save presets: {exc}",
            )
            return False

    def save_current_preset(self):
        if self._is_busy():
            return False
        preset_name = self.current_preset_var.get()
        if not preset_name:
            self._show_modal_message(
                messagebox.showwarning,
                "Warning",
                "No preset selected. Use 'Save As...' to create one.",
            )
            return False

        try:
            current_settings = self._collect_preset_settings()
        except ValueError as exc:
            self.update_status(f"Error: {exc}")
            self._show_modal_message(messagebox.showerror, "Invalid Settings", str(exc))
            return False

        updated_presets = copy.deepcopy(self.presets)
        updated_presets[preset_name] = copy.deepcopy(self.click_positions)
        updated_settings = copy.deepcopy(self.preset_settings)
        updated_settings[preset_name] = current_settings
        if not self._save_presets_safely(updated_presets, updated_settings):
            return False
        self.presets = updated_presets
        self.preset_settings = updated_settings
        self._current_preset_name = preset_name
        self._mark_dirty(False)
        self.update_status(f"Preset '{preset_name}' saved.")
        return True

    def save_preset_as(self):
        if self._is_busy():
            return
        raw_name = self._show_modal_message(
            simpledialog.askstring,
            "Save As",
            "Enter a name for the new preset:",
        )
        if raw_name is None:
            return
        preset_name = raw_name.strip()
        if not preset_name:
            self._show_modal_message(
                messagebox.showwarning,
                "Warning",
                "Preset name cannot be empty.",
            )
            return
        if preset_name in self.presets:
            confirmed = self._show_modal_message(
                messagebox.askyesno,
                "Confirm Overwrite",
                f"Preset '{preset_name}' already exists. Overwrite it?",
            )
            if not confirmed:
                return

        try:
            current_settings = self._collect_preset_settings()
        except ValueError as exc:
            self.update_status(f"Error: {exc}")
            self._show_modal_message(messagebox.showerror, "Invalid Settings", str(exc))
            return

        updated_presets = copy.deepcopy(self.presets)
        updated_presets[preset_name] = copy.deepcopy(self.click_positions)
        updated_settings = copy.deepcopy(self.preset_settings)
        updated_settings[preset_name] = current_settings
        if not self._save_presets_safely(updated_presets, updated_settings):
            return
        self.presets = updated_presets
        self.preset_settings = updated_settings
        self.update_preset_menu()
        self._dirty = False
        self._current_preset_name = preset_name
        self._suppress_preset_trace = True
        try:
            self.current_preset_var.set(preset_name)
        finally:
            self._suppress_preset_trace = False
        self._mark_dirty(False)
        self.update_status(f"Preset '{preset_name}' created.")

    def delete_current_preset(self):
        if self._is_busy():
            return
        preset_name = self.current_preset_var.get()
        if not preset_name:
            self._show_modal_message(
                messagebox.showwarning,
                "Warning",
                "No preset selected to delete.",
            )
            return
        confirmed = self._show_modal_message(
            messagebox.askyesno,
            "Confirm Delete",
            f"Are you sure you want to delete the preset '{preset_name}'?",
        )
        if confirmed:
            updated_presets = copy.deepcopy(self.presets)
            del updated_presets[preset_name]
            if not updated_presets:
                updated_presets["default"] = []
            updated_settings = copy.deepcopy(self.preset_settings)
            updated_settings.pop(preset_name, None)
            if not self._save_presets_safely(updated_presets, updated_settings):
                return
            self.presets = updated_presets
            self.preset_settings = updated_settings
            self.update_preset_menu()
            self._dirty = False
            first_preset = sorted(self.presets.keys())[0]
            self.current_preset_var.set(first_preset)

    def import_preset_dialog(self):
        if self._is_busy():
            return
        if self._dirty and not self._confirm_unsaved_changes():
            return

        path = self._show_modal_message(
            filedialog.askopenfilename,
            title="Import Preset",
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
        )
        if not path:
            return

        try:
            name, actions, settings = preset_manager.import_preset(path)
        except (OSError, ValueError) as exc:
            self.update_status(f"Import failed: {exc}")
            self._show_modal_message(
                messagebox.showerror,
                "Import Error",
                f"Failed to import preset: {exc}",
            )
            return

        if name in self.presets:
            confirmed = self._show_modal_message(
                messagebox.askyesno,
                "Confirm Overwrite",
                f"Preset '{name}' already exists. Overwrite it?",
            )
            if not confirmed:
                return

        updated_presets = copy.deepcopy(self.presets)
        updated_presets[name] = copy.deepcopy(actions)
        updated_settings = copy.deepcopy(self.preset_settings)
        if settings is not None:
            updated_settings[name] = settings
        else:
            updated_settings.pop(name, None)

        if not self._save_presets_safely(updated_presets, updated_settings):
            return

        self.presets = updated_presets
        self.preset_settings = updated_settings
        self.update_preset_menu()
        self._dirty = False
        self.current_preset_var.set(name)
        self.update_status(f"Imported preset '{name}'.")

    def export_preset_dialog(self):
        if self._is_busy():
            return
        preset_name = (self.current_preset_var.get() or "preset").strip() or "preset"
        path = self._show_modal_message(
            filedialog.asksaveasfilename,
            title="Export Preset",
            defaultextension=".json",
            initialfile=f"{preset_name}.json",
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
        )
        if not path:
            return

        try:
            settings = self._collect_preset_settings()
        except ValueError as exc:
            self.update_status(f"Export failed: {exc}")
            self._show_modal_message(messagebox.showerror, "Invalid Settings", str(exc))
            return

        try:
            preset_manager.export_preset(
                path,
                preset_name,
                copy.deepcopy(self.click_positions),
                settings=settings,
            )
        except (OSError, ValueError) as exc:
            self.update_status(f"Export failed: {exc}")
            self._show_modal_message(
                messagebox.showerror,
                "Export Error",
                f"Failed to export preset: {exc}",
            )
            return

        self.update_status(f"Exported preset '{preset_name}'.")

    # --- Click Interval & Playback Options ---
    def create_interval_frame(self):
        settings_frame = tk.LabelFrame(self.root, text="Click Interval")
        settings_frame.pack(fill="x", padx=10, pady=5)

        self.hours_var = tk.StringVar(value="0")
        self.mins_var = tk.StringVar(value="0")
        self.secs_var = tk.StringVar(value="0")
        self.milliseconds_var = tk.StringVar(value="300")

        interval_vars = [self.hours_var, self.mins_var, self.secs_var, self.milliseconds_var]
        labels = ["hours", "mins", "secs", "milliseconds"]

        self.interval_entries = []
        for text, var in zip(labels, interval_vars):
            var.trace_add("write", self._on_setting_var_change)
            entry = tk.Entry(settings_frame, textvariable=var, width=8, justify="right")
            entry.pack(side=tk.LEFT, padx=5, pady=5)
            self.interval_entries.append(entry)
            tk.Label(settings_frame, text=text).pack(side=tk.LEFT)

    def create_playback_frame(self):
        playback_frame = tk.LabelFrame(self.root, text="Playback Options")
        playback_frame.pack(fill="x", padx=10, pady=5)

        self.max_loops_var = tk.StringVar(value="0")
        self.start_delay_var = tk.StringVar(value="0")
        self.jitter_var = tk.StringVar(value="0")
        self.always_on_top_var = tk.BooleanVar(value=False)

        for var in (self.max_loops_var, self.start_delay_var, self.jitter_var):
            var.trace_add("write", self._on_setting_var_change)

        tk.Label(playback_frame, text="Loops (0=∞):").pack(side=tk.LEFT, padx=(5, 2), pady=5)
        self.max_loops_entry = tk.Entry(playback_frame, textvariable=self.max_loops_var, width=5, justify="right")
        self.max_loops_entry.pack(side=tk.LEFT, padx=(0, 6), pady=5)

        tk.Label(playback_frame, text="Start Delay (s):").pack(side=tk.LEFT, padx=(0, 2), pady=5)
        self.start_delay_entry = tk.Entry(playback_frame, textvariable=self.start_delay_var, width=5, justify="right")
        self.start_delay_entry.pack(side=tk.LEFT, padx=(0, 6), pady=5)

        tk.Label(playback_frame, text="Jitter (s):").pack(side=tk.LEFT, padx=(0, 2), pady=5)
        self.jitter_entry = tk.Entry(playback_frame, textvariable=self.jitter_var, width=5, justify="right")
        self.jitter_entry.pack(side=tk.LEFT, padx=(0, 6), pady=5)

        self.always_on_top_check = tk.Checkbutton(
            playback_frame,
            text="Always on top",
            variable=self.always_on_top_var,
            command=self.toggle_always_on_top,
        )
        self.always_on_top_check.pack(side=tk.RIGHT, padx=5, pady=5)

        self.playback_widgets = [
            self.max_loops_entry,
            self.start_delay_entry,
            self.jitter_entry,
            self.always_on_top_check,
        ]

    def toggle_always_on_top(self):
        try:
            self.root.attributes("-topmost", bool(self.always_on_top_var.get()))
        except tk.TclError:
            pass

    def get_interval(self):
        try:
            values = [
                float(self.hours_var.get()),
                float(self.mins_var.get()),
                float(self.secs_var.get()),
                float(self.milliseconds_var.get()),
            ]
        except ValueError:
            self.update_status("Error: Invalid interval value.")
            return None

        if any((not math.isfinite(v) or v < 0) for v in values):
            self.update_status("Error: Invalid interval value.")
            return None

        h, m, s, ms = values
        total = (h * 3600) + (m * 60) + s + (ms / 1000)
        if not math.isfinite(total):
            self.update_status("Error: Invalid interval value.")
            return None
        return total

    def get_playback_options(self):
        try:
            raw_loops = self.max_loops_var.get().strip()
            max_loops = int(raw_loops)
        except ValueError:
            self.update_status("Error: Invalid playback options.")
            return None

        if max_loops < 0:
            self.update_status("Error: Invalid playback options.")
            return None

        try:
            start_delay = float(self.start_delay_var.get().strip())
            jitter = float(self.jitter_var.get().strip())
        except ValueError:
            self.update_status("Error: Invalid playback options.")
            return None

        if (
            not math.isfinite(start_delay)
            or start_delay < 0
            or not math.isfinite(jitter)
            or jitter < 0
        ):
            self.update_status("Error: Invalid playback options.")
            return None

        return {
            "max_loops": None if max_loops == 0 else max_loops,
            "start_delay": start_delay,
            "jitter": jitter,
        }

    # --- Position Management ---
    def create_position_frame(self):
        position_frame = tk.LabelFrame(self.root, text="Click Positions")
        position_frame.pack(fill="both", expand=True, padx=10, pady=5)

        list_frame = tk.Frame(position_frame)
        list_frame.pack(padx=5, pady=5, side="left", fill="both", expand=True)

        self.listbox_scrollbar = tk.Scrollbar(list_frame, orient=tk.VERTICAL)
        self.listbox = tk.Listbox(
            list_frame,
            width=40,
            height=8,
            yscrollcommand=self.listbox_scrollbar.set,
        )
        self.listbox_scrollbar.config(command=self.listbox.yview)
        self.listbox.pack(side=tk.LEFT, fill="both", expand=True)
        self.listbox_scrollbar.pack(side=tk.RIGHT, fill="y")

        self.context_menu = tk.Menu(self.root, tearoff=0)
        self.context_menu.add_command(label="Edit", command=self.edit_selected)
        self.context_menu.add_command(label="Duplicate", command=self.duplicate_selected)
        self.context_menu.add_command(label="Move Up", command=self.move_action_up)
        self.context_menu.add_command(label="Move Down", command=self.move_action_down)
        self.context_menu.add_separator()
        self.context_menu.add_command(label="Remove", command=self.remove_position)

        button_row_frame = tk.Frame(position_frame)
        button_row_frame.pack(pady=4, side=tk.LEFT, padx=5, fill="y")

        self.add_pos_button = tk.Button(
            button_row_frame,
            text=f"Add Pos ({self.add_pos_hotkey})",
            command=self.add_current_position,
            width=14,
        )
        self.pick_pos_button = tk.Button(
            button_row_frame,
            text="Pick (3s)",
            command=self.start_pick_countdown,
            width=14,
        )
        self.add_key_button = tk.Button(
            button_row_frame,
            text="Add Key",
            command=self.add_keypress_popup,
            width=14,
        )
        self.add_delay_button = tk.Button(
            button_row_frame,
            text="Add Delay",
            command=self.add_delay_popup,
            width=14,
        )
        self.move_up_button = tk.Button(
            button_row_frame,
            text="Move Up",
            command=self.move_action_up,
            width=14,
        )
        self.move_down_button = tk.Button(
            button_row_frame,
            text="Move Down",
            command=self.move_action_down,
            width=14,
        )
        self.duplicate_button = tk.Button(
            button_row_frame,
            text="Duplicate",
            command=self.duplicate_selected,
            width=14,
        )
        self.remove_pos_button = tk.Button(
            button_row_frame,
            text="Remove Selected",
            command=self.remove_position,
            width=14,
        )
        self.clear_all_button = tk.Button(
            button_row_frame,
            text="Clear All",
            command=self.clear_all_actions,
            width=14,
        )

        self.add_pos_button.grid(row=0, column=0, padx=2, pady=2, sticky="ew")
        self.pick_pos_button.grid(row=0, column=1, padx=2, pady=2, sticky="ew")
        self.add_key_button.grid(row=1, column=0, padx=2, pady=2, sticky="ew")
        self.add_delay_button.grid(row=1, column=1, padx=2, pady=2, sticky="ew")
        self.move_up_button.grid(row=2, column=0, padx=2, pady=2, sticky="ew")
        self.move_down_button.grid(row=2, column=1, padx=2, pady=2, sticky="ew")
        self.duplicate_button.grid(row=3, column=0, padx=2, pady=2, sticky="ew")
        self.remove_pos_button.grid(row=3, column=1, padx=2, pady=2, sticky="ew")
        self.clear_all_button.grid(row=4, column=0, columnspan=2, padx=2, pady=2, sticky="ew")

    def _format_action(self, action):
        action_type = action.get("type")
        if action_type == "click":
            move_text = " (MC)" if action.get("move_before_click", False) else ""
            parts = [f"Click: {action['x']}, {action['y']}{move_text}"]
            button = action.get("button", "left")
            if button != "left":
                parts.append(f"[{button}]")
            clicks = action.get("clicks", 1)
            if clicks != 1:
                parts.append(f"x{clicks}")
            hold = action.get("hold_duration", 0.0)
            if hold and hold > 0:
                parts.append(f"hold={hold:g}s")
            delay_after = action.get("delay_after")
            if delay_after is not None:
                parts.append(f"wait={delay_after:g}s")
            return " ".join(parts)

        if action_type == "keypress":
            text = f"Key Press: {action['key']}"
            delay_after = action.get("delay_after")
            if delay_after is not None:
                text += f" wait={delay_after:g}s"
            return text

        if action_type == "delay":
            return f"Delay: {float(action['duration']):g}s"

        return f"Unknown action: {action.get('type', 'unknown')}"

    def update_listbox(self, select_index=None):
        prev_yview = self.listbox.yview()
        prev_selection = self.listbox.curselection()
        target_index = select_index
        if target_index is None and prev_selection:
            target_index = prev_selection[0]

        was_disabled = str(self.listbox.cget("state")) == tk.DISABLED
        if was_disabled:
            self.listbox.config(state=tk.NORMAL)

        self.listbox.delete(0, tk.END)
        for action in self.click_positions:
            self.listbox.insert(tk.END, self._format_action(action))

        count = self.listbox.size()
        if target_index is not None and count > 0:
            clamped = max(0, min(target_index, count - 1))
            self.listbox.selection_set(clamped)
            self.listbox.activate(clamped)

        if prev_yview:
            self.listbox.yview_moveto(prev_yview[0])

        if was_disabled:
            self.listbox.config(state=tk.DISABLED)

    def _update_cursor_preview(self):
        self._cursor_after_id = None
        try:
            if not self.root.winfo_exists():
                return
            x, y = pyautogui.position()
            self.cursor_pos_label.config(text=f"Cursor: ({x}, {y})")
            self._cursor_after_id = self.root.after(100, self._update_cursor_preview)
        except (tk.TclError, RuntimeError):
            pass
        except Exception:
            try:
                self._cursor_after_id = self.root.after(100, self._update_cursor_preview)
            except (tk.TclError, RuntimeError):
                pass

    def start_pick_countdown(self):
        if self._is_busy() or self._pick_after_id is not None:
            return
        self._pick_remaining = 3
        self.update_status(f"Move cursor to target... {self._pick_remaining}s")
        self._pick_after_id = self.root.after(1000, self._tick_pick_countdown)

    def _tick_pick_countdown(self):
        self._pick_after_id = None
        if self._is_busy():
            return
        self._pick_remaining -= 1
        if self._pick_remaining > 0:
            self.update_status(f"Move cursor to target... {self._pick_remaining}s")
            try:
                self._pick_after_id = self.root.after(1000, self._tick_pick_countdown)
            except (tk.TclError, RuntimeError):
                pass
        else:
            self.add_current_position()

    def add_current_position(self):
        if self._is_busy():
            return
        x, y = pyautogui.position()
        self.click_positions.append({"type": "click", "x": x, "y": y, "move_before_click": True})
        self.update_listbox(select_index=len(self.click_positions) - 1)
        self._mark_dirty(True)
        self.update_status(f"Added position ({x}, {y}). Press 'Save' to keep changes.")

    def remove_position(self):
        if self._is_busy():
            return
        try:
            index = self.listbox.curselection()[0]
            del self.click_positions[index]
            new_sel = min(index, len(self.click_positions) - 1) if self.click_positions else None
            self.update_listbox(select_index=new_sel)
            self._mark_dirty(True)
            self.update_status("Removed position. Press 'Save' to keep changes.")
        except IndexError:
            self._show_modal_message(messagebox.showwarning, "Warning", "Select a position to remove")

    def move_action_up(self, _event=None):
        if self._is_busy():
            return "break"
        selection = self.listbox.curselection()
        if not selection:
            return "break"
        index = selection[0]
        if index <= 0:
            return "break"
        self.click_positions[index - 1], self.click_positions[index] = (
            self.click_positions[index],
            self.click_positions[index - 1],
        )
        self.update_listbox(select_index=index - 1)
        self.listbox.see(index - 1)
        self._mark_dirty(True)
        self.update_status("Moved action up. Press 'Save' to keep changes.")
        return "break"

    def move_action_down(self, _event=None):
        if self._is_busy():
            return "break"
        selection = self.listbox.curselection()
        if not selection:
            return "break"
        index = selection[0]
        if index >= len(self.click_positions) - 1:
            return "break"
        self.click_positions[index + 1], self.click_positions[index] = (
            self.click_positions[index],
            self.click_positions[index + 1],
        )
        self.update_listbox(select_index=index + 1)
        self.listbox.see(index + 1)
        self._mark_dirty(True)
        self.update_status("Moved action down. Press 'Save' to keep changes.")
        return "break"

    def duplicate_selected(self, _event=None):
        if self._is_busy():
            return
        selection = self.listbox.curselection()
        if not selection:
            self._show_modal_message(messagebox.showwarning, "Warning", "Select an action to duplicate.")
            return
        index = selection[0]
        cloned = copy.deepcopy(self.click_positions[index])
        self.click_positions.insert(index + 1, cloned)
        self.update_listbox(select_index=index + 1)
        self.listbox.see(index + 1)
        self._mark_dirty(True)
        self.update_status("Duplicated action. Press 'Save' to keep changes.")

    def clear_all_actions(self):
        if self._is_busy() or not self.click_positions:
            return
        confirmed = self._show_modal_message(
            messagebox.askyesno,
            "Confirm Clear",
            "Are you sure you want to clear all actions?",
        )
        if confirmed:
            self.click_positions.clear()
            self.update_listbox()
            self._mark_dirty(True)
            self.update_status("Cleared all actions. Press 'Save' to keep changes.")

    def _validate_keypress_name(self, raw_key):
        stripped = raw_key.strip()
        if not stripped:
            return None, "Key cannot be empty."
        parts = [part.strip().lower() for part in stripped.split("+")]
        if any(not part for part in parts):
            return None, "Key combo cannot contain empty key segments."
        valid_keys = getattr(pyautogui, "KEYBOARD_KEYS", None)
        if valid_keys is not None:
            allowed = {str(k).lower() for k in valid_keys}
            for part in parts:
                if part not in allowed:
                    return None, f"Unsupported key '{part}'."
        return "+".join(parts), None

    def _parse_optional_delay_after(self, raw_value):
        stripped = raw_value.strip()
        if not stripped:
            return None, None
        try:
            delay = float(stripped)
        except ValueError:
            return None, "Delay after must be a valid number."
        if not math.isfinite(delay) or delay < 0:
            return None, "Delay after must be a finite non-negative number."
        return delay, None

    def _focus_active_dialog(self):
        if self._active_dialog is None:
            return False
        try:
            if self._active_dialog.winfo_exists():
                self._active_dialog.lift()
                self._active_dialog.focus_force()
                return True
        except tk.TclError:
            pass
        self._active_dialog = None
        return False

    def _keysym_to_pyautogui_key(self, event):
        keysym_lower = (event.keysym or "").lower()
        valid_keys = getattr(pyautogui, "KEYBOARD_KEYS", None)
        allowed = {str(k).lower() for k in valid_keys} if valid_keys is not None else None

        mapped = _TK_KEYSYM_MAP.get(keysym_lower)
        if mapped and (allowed is None or mapped in allowed):
            return mapped
        if keysym_lower and (allowed is None or keysym_lower in allowed):
            return keysym_lower
        char_lower = (event.char or "").strip().lower()
        if char_lower and (allowed is None or char_lower in allowed):
            return char_lower
        return mapped or keysym_lower

    def add_keypress_popup(self):
        if self._is_busy():
            return
        if self._focus_active_dialog():
            return

        self._modal_open = True
        popup = tk.Toplevel(self.root)
        self._active_dialog = popup
        popup.title("Add Key Press")
        popup.transient(self.root)
        popup.grab_set()

        capturing = {"active": False}

        def close_popup(*_args):
            self._modal_open = False
            if self._active_dialog is popup:
                self._active_dialog = None
            if popup.winfo_exists():
                popup.destroy()

        def on_destroy(event):
            if event.widget is popup:
                self._modal_open = False
                if self._active_dialog is popup:
                    self._active_dialog = None

        def start_capture():
            capturing["active"] = True
            capture_btn.config(text="Press a key...")
            popup.focus_set()

        def on_dialog_keypress(event):
            if not capturing["active"]:
                return
            capturing["active"] = False
            capture_btn.config(text="Capture Key")
            detected = self._keysym_to_pyautogui_key(event)
            if detected:
                key_var.set(detected)
            combo.focus_set()
            return "break"

        def confirm(*_args):
            if capturing["active"]:
                return "break"
            key, err = self._validate_keypress_name(key_var.get())
            if err is not None:
                messagebox.showwarning("Warning", err, parent=popup)
                return
            delay_after, delay_err = self._parse_optional_delay_after(delay_var.get())
            if delay_err is not None:
                messagebox.showwarning("Warning", delay_err, parent=popup)
                return

            action = {"type": "keypress", "key": key}
            if delay_after is not None:
                action["delay_after"] = delay_after
            self.click_positions.append(action)
            self.update_listbox(select_index=len(self.click_positions) - 1)
            self._mark_dirty(True)
            self.update_status(f"Added key press ({key}). Press 'Save' to keep changes.")
            close_popup()

        popup.protocol("WM_DELETE_WINDOW", close_popup)
        popup.bind("<Destroy>", on_destroy)
        popup.bind("<KeyPress>", on_dialog_keypress)
        popup.bind("<Return>", confirm)
        popup.bind("<Escape>", close_popup)

        sorted_keys = sorted({str(k).lower() for k in getattr(pyautogui, "KEYBOARD_KEYS", [])})
        key_var = tk.StringVar()
        delay_var = tk.StringVar()

        tk.Label(popup, text="Enter key or combo (e.g. ctrl+c):").pack(pady=(8, 2), padx=12)
        combo = ttk.Combobox(popup, textvariable=key_var, values=sorted_keys, width=22)
        combo.pack(pady=2, padx=12)
        combo.focus_set()

        capture_btn = tk.Button(popup, text="Capture Key", command=start_capture)
        capture_btn.pack(pady=4)

        tk.Label(popup, text="Delay after (s, optional):").pack(pady=(4, 2), padx=12)
        delay_entry = tk.Entry(popup, textvariable=delay_var, width=22)
        delay_entry.pack(pady=2, padx=12)

        tk.Button(popup, text="Add", command=confirm).pack(pady=(6, 10))

    def add_delay_popup(self):
        if self._is_busy():
            return
        if self._focus_active_dialog():
            return

        self._modal_open = True
        popup = tk.Toplevel(self.root)
        self._active_dialog = popup
        popup.title("Add Delay")
        popup.transient(self.root)
        popup.grab_set()

        def close_popup(*_args):
            self._modal_open = False
            if self._active_dialog is popup:
                self._active_dialog = None
            if popup.winfo_exists():
                popup.destroy()

        def on_destroy(event):
            if event.widget is popup:
                self._modal_open = False
                if self._active_dialog is popup:
                    self._active_dialog = None

        def confirm(*_args):
            try:
                duration = float(duration_entry.get().strip())
            except ValueError:
                messagebox.showerror("Invalid", "Duration must be a finite positive number.", parent=popup)
                return
            if not math.isfinite(duration) or duration <= 0:
                messagebox.showerror("Invalid", "Duration must be a finite positive number.", parent=popup)
                return

            self.click_positions.append({"type": "delay", "duration": duration})
            self.update_listbox(select_index=len(self.click_positions) - 1)
            self._mark_dirty(True)
            self.update_status(f"Added delay ({duration:g}s). Press 'Save' to keep changes.")
            close_popup()

        popup.protocol("WM_DELETE_WINDOW", close_popup)
        popup.bind("<Destroy>", on_destroy)
        popup.bind("<Return>", confirm)
        popup.bind("<Escape>", close_popup)

        tk.Label(popup, text="Duration (s):").pack(pady=(8, 2), padx=12)
        duration_entry = tk.Entry(popup, width=18)
        duration_entry.insert(0, "0.5")
        duration_entry.pack(pady=2, padx=12)
        duration_entry.focus_set()

        tk.Button(popup, text="Add", command=confirm).pack(pady=(6, 10))

    def on_right_click(self, event):
        if self._is_busy() or self.listbox.size() == 0:
            return
        index = self.listbox.nearest(event.y)
        bbox = self.listbox.bbox(index)
        if not bbox or not (bbox[1] <= event.y < bbox[1] + bbox[3]):
            return
        try:
            self.listbox.selection_clear(0, tk.END)
            self.listbox.selection_set(index)
            self.listbox.activate(index)
            self.context_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.context_menu.grab_release()

    def edit_selected(self):
        if self._is_busy():
            return
        if self._focus_active_dialog():
            return
        try:
            index = self.listbox.curselection()[0]
        except IndexError:
            self._show_modal_message(messagebox.showwarning, "Warning", "No item selected to edit.")
            return

        action = copy.deepcopy(self.click_positions[index])
        self._modal_open = True
        edit_window = tk.Toplevel(self.root)
        self._active_dialog = edit_window
        edit_window.title("Edit Action")
        edit_window.transient(self.root)
        edit_window.grab_set()

        def close_edit_window(*_args):
            self._modal_open = False
            if self._active_dialog is edit_window:
                self._active_dialog = None
            if edit_window.winfo_exists():
                edit_window.destroy()

        def on_destroy(event):
            if event.widget is edit_window:
                self._modal_open = False
                if self._active_dialog is edit_window:
                    self._active_dialog = None

        def save_changes(*_args):
            action_type = action.get("type")
            try:
                if action_type == "click":
                    new_x = int(x_entry.get().strip())
                    new_y = int(y_entry.get().strip())
                    button = button_var.get().strip() or "left"
                    if button not in ("left", "right", "middle"):
                        messagebox.showerror("Invalid", "Button must be left, right, or middle.", parent=edit_window)
                        return
                    clicks = int(clicks_entry.get().strip())
                    if not (1 <= clicks <= 10):
                        messagebox.showerror("Invalid", "Clicks must be between 1 and 10.", parent=edit_window)
                        return
                    hold_duration = float(hold_entry.get().strip() or "0")
                    if not math.isfinite(hold_duration) or hold_duration < 0:
                        messagebox.showerror("Invalid", "Hold duration must be >= 0.", parent=edit_window)
                        return
                    delay_after, delay_err = self._parse_optional_delay_after(delay_after_entry.get())
                    if delay_err is not None:
                        messagebox.showerror("Invalid", delay_err, parent=edit_window)
                        return

                    updated = {
                        "type": "click",
                        "x": new_x,
                        "y": new_y,
                        "move_before_click": bool(move_var_edit.get()),
                    }
                    if button != "left":
                        updated["button"] = button
                    if clicks != 1:
                        updated["clicks"] = clicks
                    if hold_duration > 0:
                        updated["hold_duration"] = hold_duration
                    if delay_after is not None:
                        updated["delay_after"] = delay_after
                    action_to_save = updated

                elif action_type == "keypress":
                    new_key, err = self._validate_keypress_name(key_var.get())
                    if err is not None:
                        messagebox.showerror("Invalid", err, parent=edit_window)
                        return
                    delay_after, delay_err = self._parse_optional_delay_after(delay_after_entry.get())
                    if delay_err is not None:
                        messagebox.showerror("Invalid", delay_err, parent=edit_window)
                        return
                    updated = {"type": "keypress", "key": new_key}
                    if delay_after is not None:
                        updated["delay_after"] = delay_after
                    action_to_save = updated

                elif action_type == "delay":
                    duration = float(duration_entry.get().strip())
                    if not math.isfinite(duration) or duration <= 0:
                        messagebox.showerror("Invalid", "Duration must be a finite positive number.", parent=edit_window)
                        return
                    action_to_save = {"type": "delay", "duration": duration}

                else:
                    close_edit_window()
                    return

                self.click_positions[index] = action_to_save
                self.update_listbox(select_index=index)
                self._mark_dirty(True)
                self.update_status("Action edited. Press 'Save' to keep changes.")
                close_edit_window()

            except ValueError:
                messagebox.showerror("Invalid", "Numeric fields must contain valid numbers.", parent=edit_window)

        edit_window.protocol("WM_DELETE_WINDOW", close_edit_window)
        edit_window.bind("<Destroy>", on_destroy)
        edit_window.bind("<Return>", save_changes)
        edit_window.bind("<Escape>", close_edit_window)

        action_type = action.get("type")
        if action_type == "click":
            tk.Label(edit_window, text="X:").pack(padx=12, pady=(6, 0))
            x_entry = tk.Entry(edit_window)
            x_entry.insert(0, str(action["x"]))
            x_entry.pack(padx=12)
            x_entry.focus_set()

            tk.Label(edit_window, text="Y:").pack(padx=12)
            y_entry = tk.Entry(edit_window)
            y_entry.insert(0, str(action["y"]))
            y_entry.pack(padx=12)

            tk.Label(edit_window, text="Button:").pack(padx=12)
            button_var = tk.StringVar(value=action.get("button", "left"))
            button_combo = ttk.Combobox(
                edit_window,
                textvariable=button_var,
                values=["left", "right", "middle"],
                state="readonly",
                width=17,
            )
            button_combo.pack(padx=12)

            tk.Label(edit_window, text="Clicks (1-10):").pack(padx=12)
            clicks_entry = tk.Entry(edit_window)
            clicks_entry.insert(0, str(action.get("clicks", 1)))
            clicks_entry.pack(padx=12)

            tk.Label(edit_window, text="Hold (s):").pack(padx=12)
            hold_entry = tk.Entry(edit_window)
            hold_entry.insert(0, str(action.get("hold_duration", 0.0)))
            hold_entry.pack(padx=12)

            tk.Label(edit_window, text="Delay after (s, optional):").pack(padx=12)
            delay_after_entry = tk.Entry(edit_window)
            if action.get("delay_after") is not None:
                delay_after_entry.insert(0, str(action["delay_after"]))
            delay_after_entry.pack(padx=12)

            move_var_edit = tk.BooleanVar(value=action.get("move_before_click", False))
            tk.Checkbutton(edit_window, text="Move Before Click", variable=move_var_edit).pack(padx=12, pady=(4, 0))

        elif action_type == "keypress":
            sorted_keys = sorted({str(k).lower() for k in getattr(pyautogui, "KEYBOARD_KEYS", [])})
            tk.Label(edit_window, text="Key / Combo:").pack(padx=12, pady=(6, 0))
            key_var = tk.StringVar(value=action["key"])
            key_combo = ttk.Combobox(edit_window, textvariable=key_var, values=sorted_keys, width=22)
            key_combo.pack(padx=12)
            key_combo.focus_set()

            tk.Label(edit_window, text="Delay after (s, optional):").pack(padx=12)
            delay_after_entry = tk.Entry(edit_window)
            if action.get("delay_after") is not None:
                delay_after_entry.insert(0, str(action["delay_after"]))
            delay_after_entry.pack(padx=12)

        elif action_type == "delay":
            tk.Label(edit_window, text="Duration (s):").pack(padx=12, pady=(6, 0))
            duration_entry = tk.Entry(edit_window)
            duration_entry.insert(0, str(action["duration"]))
            duration_entry.pack(padx=12)
            duration_entry.focus_set()

        else:
            tk.Label(edit_window, text=f"Unsupported action type: {action_type}").pack(padx=12, pady=12)

        tk.Button(edit_window, text="Save", command=save_changes).pack(pady=10)

    def open_hotkeys_dialog(self):
        if self._is_busy():
            return
        if self._focus_active_dialog():
            return

        self._modal_open = True
        dialog = tk.Toplevel(self.root)
        self._active_dialog = dialog
        dialog.title("Configure Hotkeys")
        dialog.transient(self.root)
        dialog.grab_set()

        def close_dialog(*_args):
            self._modal_open = False
            if self._active_dialog is dialog:
                self._active_dialog = None
            if dialog.winfo_exists():
                dialog.destroy()

        def on_destroy(event):
            if event.widget is dialog:
                self._modal_open = False
                if self._active_dialog is dialog:
                    self._active_dialog = None

        def save_hotkeys(*_args):
            new_toggle = toggle_entry.get().strip()
            new_add_pos = add_pos_entry.get().strip()
            if not new_toggle or not new_add_pos:
                messagebox.showerror("Invalid", "Hotkeys cannot be empty.", parent=dialog)
                return
            if new_toggle.lower() == new_add_pos.lower():
                messagebox.showerror("Invalid", "Start/Stop and Add Position hotkeys must differ.", parent=dialog)
                return

            prev_toggle = self.toggle_hotkey
            prev_add_pos = self.add_pos_hotkey
            self.toggle_hotkey = new_toggle
            self.add_pos_hotkey = new_add_pos
            try:
                self._register_hotkeys()
            except Exception as exc:
                self.toggle_hotkey = prev_toggle
                self.add_pos_hotkey = prev_add_pos
                try:
                    self._register_hotkeys()
                except Exception:
                    pass
                messagebox.showerror("Invalid Hotkey", f"Failed to register hotkey: {exc}", parent=dialog)
                return

            self._update_hotkey_labels()
            self.update_status(f"Hotkeys updated: Start/Stop={self.toggle_hotkey}, Add Pos={self.add_pos_hotkey}")
            close_dialog()

        dialog.protocol("WM_DELETE_WINDOW", close_dialog)
        dialog.bind("<Destroy>", on_destroy)
        dialog.bind("<Return>", save_hotkeys)
        dialog.bind("<Escape>", close_dialog)

        tk.Label(dialog, text="Start / Stop Hotkey:").pack(padx=12, pady=(8, 2))
        toggle_entry = tk.Entry(dialog, width=18)
        toggle_entry.insert(0, self.toggle_hotkey)
        toggle_entry.pack(padx=12)
        toggle_entry.focus_set()

        tk.Label(dialog, text="Add Position Hotkey:").pack(padx=12, pady=(8, 2))
        add_pos_entry = tk.Entry(dialog, width=18)
        add_pos_entry.insert(0, self.add_pos_hotkey)
        add_pos_entry.pack(padx=12)

        tk.Button(dialog, text="Save", command=save_hotkeys).pack(pady=10)

    # --- Controls & Status ---
    def create_control_frame(self):
        control_frame = tk.LabelFrame(self.root, text="Controls")
        control_frame.pack(fill="x", padx=10, pady=5)

        self.start_button = tk.Button(
            control_frame,
            text=f"Start ({self.toggle_hotkey})",
            command=self.start_clicking,
            height=2,
        )
        self.start_button.pack(side="left", expand=True, fill="both", padx=5, pady=5)

        self.stop_button = tk.Button(
            control_frame,
            text=f"Stop ({self.toggle_hotkey})",
            command=self.stop_clicking,
            height=2,
            state=tk.DISABLED,
        )
        self.stop_button.pack(side="left", expand=True, fill="both", padx=5, pady=5)

    def create_status_bar(self):
        self.status_label = tk.Label(self.root, text="Status: Idle", anchor=tk.CENTER)
        self.status_label.pack(side=tk.BOTTOM, fill="x")

    def update_status(self, text):
        self.status_label.config(text=f"Status: {text}")

    def _set_editing_enabled(self, enabled):
        state = tk.NORMAL if enabled else tk.DISABLED
        for widget in (
            self.preset_menu,
            self.save_preset_button,
            self.save_as_preset_button,
            self.delete_preset_button,
            self.import_preset_button,
            self.export_preset_button,
            self.hotkeys_button,
            self.add_pos_button,
            self.pick_pos_button,
            self.add_key_button,
            self.add_delay_button,
            self.move_up_button,
            self.move_down_button,
            self.duplicate_button,
            self.remove_pos_button,
            self.clear_all_button,
            self.listbox,
            *self.interval_entries,
            *self.playback_widgets,
        ):
            widget.config(state=state)

    # --- Core Clicker Logic ---
    def toggle_clicking(self):
        if self._stopping:
            return
        if self.clicker_thread and self.clicker_thread.is_alive():
            self.stop_clicking()
        else:
            self.start_clicking()

    def _on_worker_action(self, thread, idx):
        if self._stopping or thread is not self.clicker_thread:
            return
        if not (0 <= idx < self.listbox.size()):
            return
        was_disabled = str(self.listbox.cget("state")) == tk.DISABLED
        if was_disabled:
            self.listbox.config(state=tk.NORMAL)
        self.listbox.selection_clear(0, tk.END)
        self.listbox.selection_set(idx)
        self.listbox.activate(idx)
        self.listbox.see(idx)
        if was_disabled:
            self.listbox.config(state=tk.DISABLED)

    def _on_worker_error(self, thread, exc):
        if thread is not self.clicker_thread and thread is not self._stopping_thread:
            return
        logger.error("Clicker worker error: %s", exc, exc_info=exc)
        self._worker_error = f"Error: {exc}"
        self.update_status(self._worker_error)

    def _on_worker_finish(self, thread):
        if self._stopping:
            return
        if thread is not self.clicker_thread:
            return
        self.clicker_thread = None
        self.start_button.config(state=tk.NORMAL)
        self.stop_button.config(state=tk.DISABLED)
        self._set_editing_enabled(True)
        if self._worker_error is None:
            max_loops = getattr(thread, "max_loops", None)
            completed_loops = getattr(thread, "completed_loops", 0)
            if max_loops is not None and completed_loops >= max_loops:
                self.update_status(f"Completed ({completed_loops} loops)")
            else:
                self.update_status("Stopped")

    def start_clicking(self):
        if self._is_busy():
            return
        if not self.click_positions:
            self.update_status("No actions to perform.")
            return

        interval = self.get_interval()
        if interval is None:
            return
        if interval <= 0:
            self.update_status("Interval must be positive.")
            return

        playback_options = self.get_playback_options()
        if playback_options is None:
            return

        if self._pick_after_id is not None:
            try:
                self.root.after_cancel(self._pick_after_id)
            except (tk.TclError, RuntimeError):
                pass
            self._pick_after_id = None

        actions_snapshot = copy.deepcopy(self.click_positions)
        created_thread = []

        def handle_error(exc):
            worker = created_thread[0] if created_thread else None
            self._dispatch_to_ui(lambda w=worker, e=exc: self._on_worker_error(w, e))

        def handle_finish():
            worker = created_thread[0] if created_thread else None
            self._dispatch_to_ui(lambda w=worker: self._on_worker_finish(w))

        def handle_action(idx):
            worker = created_thread[0] if created_thread else None
            self._dispatch_to_ui(lambda w=worker, i=idx: self._on_worker_action(w, i))

        worker_kwargs = {
            "on_error": handle_error,
            "on_finish": handle_finish,
        }
        try:
            sig_params = inspect.signature(ClickerThread).parameters
        except (TypeError, ValueError):
            sig_params = {}
        accepts_var_kw = any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig_params.values()
        )
        optional_kwargs = {
            "max_loops": playback_options["max_loops"],
            "start_delay": playback_options["start_delay"],
            "jitter": playback_options["jitter"],
            "on_action": handle_action,
        }
        for key, val in optional_kwargs.items():
            if accepts_var_kw or key in sig_params:
                worker_kwargs[key] = val

        try:
            thread = ClickerThread(actions_snapshot, interval, **worker_kwargs)
        except ValueError as exc:
            self.update_status(f"Error: {exc}")
            return

        created_thread.append(thread)
        self._worker_error = None
        self.clicker_thread = thread
        self.update_status("Clicking...")
        self.start_button.config(state=tk.DISABLED)
        self.stop_button.config(state=tk.NORMAL)
        self._set_editing_enabled(False)

        thread.start()

    def stop_clicking(self):
        if self._stopping:
            return
        thread = self.clicker_thread
        if thread is None:
            self.start_button.config(state=tk.NORMAL)
            self.stop_button.config(state=tk.DISABLED)
            self._set_editing_enabled(True)
            if self._worker_error is None:
                self.update_status("Stopped")
            return

        self._stopping = True
        self._stopping_thread = thread
        self.clicker_thread = None
        thread.stop()

        self.start_button.config(state=tk.DISABLED)
        self.stop_button.config(state=tk.DISABLED)
        self._set_editing_enabled(False)
        if self._worker_error is None:
            self.update_status("Stopping...")

        thread.join(timeout=0.02)
        self._poll_stop_thread()

    def _poll_stop_thread(self):
        thread = self._stopping_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=0.02)
            if thread.is_alive():
                try:
                    self.root.after(20, self._poll_stop_thread)
                except (tk.TclError, RuntimeError):
                    self._stopping = False
                    self._stopping_thread = None
                return
        self._finalize_stop()

    def _finalize_stop(self):
        self._stopping = False
        self._stopping_thread = None
        self.start_button.config(state=tk.NORMAL)
        self.stop_button.config(state=tk.DISABLED)
        self._set_editing_enabled(True)
        if self._worker_error is None:
            self.update_status("Stopped")

    def on_close(self, confirm=True):
        if confirm and self._dirty and not self._confirm_unsaved_changes():
            return

        for timer_attr in ("_cursor_after_id", "_pick_after_id"):
            after_id = getattr(self, timer_attr, None)
            if after_id is not None:
                try:
                    self.root.after_cancel(after_id)
                except (tk.TclError, RuntimeError):
                    pass
                setattr(self, timer_attr, None)

        thread = self.clicker_thread or self._stopping_thread
        self._stopping = True
        self.clicker_thread = None
        self._stopping_thread = None
        if thread is not None:
            try:
                thread.stop()
            except Exception:
                pass
            if thread.is_alive():
                thread.join(timeout=1.0)

        self._unregister_hotkeys()
        self.root.destroy()


if __name__ == "__main__":
    configure_logging()
    enable_dpi_awareness()
    root = tk.Tk()
    install_tk_exception_hook(root)
    app = AutoClickerApp(root)
    root.mainloop()
