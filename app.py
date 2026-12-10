import copy
import ctypes
import logging
import math
import os
import sys
import tkinter as tk
from tkinter import messagebox, simpledialog
import keyboard
import pyautogui

# Import our separated modules
import preset_manager
from clicker_core import ClickerThread

logger = logging.getLogger("AutoClicker")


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
        self.clicker_thread = None
        self._stopping = False
        self._stopping_thread = None
        self._worker_error = None
        self._modal_open = False
        self._active_dialog = None
        self.interval_entries = []

        # Build the GUI
        self.create_preset_frame()
        self.create_interval_frame()
        self.create_position_frame()
        self.create_control_frame()
        self.create_status_bar()
        self.root.update_idletasks()
        self.root.minsize(self.root.winfo_reqwidth(), self.root.winfo_reqheight())

        # Bind right-click menu & window close cleanup
        self.listbox.bind("<Button-3>", self.on_right_click)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        # Setup Hotkeys (marshaled onto the Tk main thread)
        keyboard.add_hotkey("F6", self._on_f6_hotkey)
        keyboard.add_hotkey("F8", self._on_f8_hotkey)

        # Load initial data
        self.load_all_presets()

    # --- Thread-safe Dispatch & Modal Helpers ---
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

    # --- Preset Management ---
    def create_preset_frame(self):
        preset_frame = tk.LabelFrame(self.root, text="Preset Management")
        preset_frame.pack(fill="x", padx=10, pady=(10, 5))

        self.current_preset_var = tk.StringVar(self.root)
        self.current_preset_var.trace_add("write", self.on_preset_select)

        self.preset_menu = tk.OptionMenu(preset_frame, self.current_preset_var, "")
        self.preset_menu.config(width=19)
        self.preset_menu.pack(side=tk.LEFT, padx=5, pady=5)

        self.save_preset_button = tk.Button(preset_frame, text="Save", command=self.save_current_preset, width=10)
        self.save_preset_button.pack(side=tk.LEFT, padx=(0,5), pady=5)
        self.save_as_preset_button = tk.Button(preset_frame, text="Save As...", command=self.save_preset_as, width=10)
        self.save_as_preset_button.pack(side=tk.LEFT, padx=(0,5), pady=5)
        self.delete_preset_button = tk.Button(preset_frame, text="Delete", command=self.delete_current_preset, width=10)
        self.delete_preset_button.pack(side=tk.LEFT, pady=5)

    def load_all_presets(self):
        self.presets = preset_manager.load_presets()
        warning = preset_manager.get_last_load_warning()
        self.update_preset_menu()
        
        if self.presets:
            first_preset_name = sorted(self.presets.keys())[0]
            self.current_preset_var.set(first_preset_name)
        else:
            self.current_preset_var.set("")

        if warning:
            self.update_status(f"Preset warning: {warning}")
            self._show_modal_message(messagebox.showwarning, "Preset Warning", warning)

    def update_preset_menu(self):
        menu = self.preset_menu["menu"]
        menu.delete(0, "end")
        sorted_presets = sorted(self.presets.keys())
        for name in sorted_presets:
            menu.add_command(label=name, command=lambda value=name: self.current_preset_var.set(value))

    def on_preset_select(self, *args):
        if self._is_busy():
            return
        selected_preset = self.current_preset_var.get()
        if selected_preset in self.presets:
            self.click_positions = copy.deepcopy(self.presets[selected_preset])
            self.update_listbox()
            self.update_status(f"Loaded preset: {selected_preset}")

    def _save_presets_safely(self, candidate_presets):
        try:
            preset_manager.save_presets(candidate_presets)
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
            return
        preset_name = self.current_preset_var.get()
        if not preset_name:
            self._show_modal_message(
                messagebox.showwarning,
                "Warning",
                "No preset selected. Use 'Save As...' to create one.",
            )
            return
        updated_presets = copy.deepcopy(self.presets)
        updated_presets[preset_name] = copy.deepcopy(self.click_positions)
        if not self._save_presets_safely(updated_presets):
            return
        self.presets = updated_presets
        self.update_status(f"Preset '{preset_name}' saved.")
        self._show_modal_message(
            messagebox.showinfo,
            "Success",
            f"Preset '{preset_name}' has been saved.",
        )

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
        updated_presets = copy.deepcopy(self.presets)
        updated_presets[preset_name] = copy.deepcopy(self.click_positions)
        if not self._save_presets_safely(updated_presets):
            return
        self.presets = updated_presets
        self.update_preset_menu()
        self.current_preset_var.set(preset_name)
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
            if not self._save_presets_safely(updated_presets):
                return
            self.presets = updated_presets
            self.update_preset_menu()
            first_preset = sorted(self.presets.keys())[0]
            self.current_preset_var.set(first_preset)

    # --- Click Interval ---
    def create_interval_frame(self):
        settings_frame = tk.LabelFrame(self.root, text="Click Interval")
        settings_frame.pack(fill="x", padx=10, pady=5)

        self.hours_var = tk.StringVar(value="0")
        self.mins_var = tk.StringVar(value="0")
        self.secs_var = tk.StringVar(value="0")
        self.milliseconds_var = tk.StringVar(value="300")

        vars = [self.hours_var, self.mins_var, self.secs_var, self.milliseconds_var]
        labels = ["hours", "mins", "secs", "milliseconds"]
        
        self.interval_entries = []
        for text, var in zip(labels, vars):
            entry = tk.Entry(settings_frame, textvariable=var, width=8, justify="right")
            entry.pack(side=tk.LEFT, padx=5, pady=5)
            self.interval_entries.append(entry)
            tk.Label(settings_frame, text=text).pack(side=tk.LEFT)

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

    # --- Position Management ---
    def create_position_frame(self):
        position_frame = tk.LabelFrame(self.root, text="Click Positions")
        position_frame.pack(fill="x", padx=10, pady=5)

        self.listbox = tk.Listbox(position_frame, width=40, height=8)
        self.listbox.pack(padx=5, pady=5, side="left")

        self.context_menu = tk.Menu(self.root, tearoff=0)
        self.context_menu.add_command(label="Edit", command=self.edit_selected)

        button_row_frame = tk.Frame(position_frame)
        button_row_frame.pack(pady=2, side=tk.LEFT, padx=5)

        self.add_pos_button = tk.Button(button_row_frame, text="Add Pos (F8)", command=self.add_current_position, height=2, width=21)
        self.add_pos_button.pack(pady=2)
        self.add_key_button = tk.Button(button_row_frame, text="Add Key", command=self.add_keypress_popup, height=2, width=21)
        self.add_key_button.pack(pady=2)
        self.remove_pos_button = tk.Button(button_row_frame, text="Remove Selected", command=self.remove_position, height=2, width=21)
        self.remove_pos_button.pack(pady=2)

    def update_listbox(self):
        self.listbox.delete(0, tk.END)
        for action in self.click_positions:
            if action["type"] == "click":
                move_text = " (MC)" if action.get("move_before_click", False) else ""
                self.listbox.insert(tk.END, f"Click: {action['x']}, {action['y']}{move_text}")
            elif action["type"] == "keypress":
                self.listbox.insert(tk.END, f"Key Press: {action['key']}")
            else:
                self.listbox.insert(tk.END, f"Unknown action: {action.get('type', 'unknown')}")

    def add_current_position(self):
        if self._is_busy():
            return
        x, y = pyautogui.position()
        self.click_positions.append({"type": "click", "x": x, "y": y, "move_before_click": True}) # Defaulting 'move' to True
        self.update_listbox()
        self.update_status(f"Added position ({x}, {y}). Press 'Save' to keep changes.")

    def remove_position(self):
        if self._is_busy():
            return
        try:
            index = self.listbox.curselection()[0]
            del self.click_positions[index]
            self.update_listbox()
            self.update_status("Removed position. Press 'Save' to keep changes.")
        except IndexError:
            self._show_modal_message(messagebox.showwarning, "Warning", "Select a position to remove")

    def _validate_keypress_name(self, raw_key):
        stripped = raw_key.strip()
        if not stripped:
            return None, "Key cannot be empty."
        normalized = stripped.lower()
        valid_keys = getattr(pyautogui, "KEYBOARD_KEYS", None)
        if valid_keys is not None:
            allowed = {str(k).lower() for k in valid_keys}
            if normalized not in allowed:
                return None, f"Unsupported key '{stripped}'."
        return normalized, None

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
            key, err = self._validate_keypress_name(entry.get())
            if err is None:
                self.click_positions.append({"type": "keypress", "key": key})
                self.update_listbox()
                self.update_status(f"Added key press ({key}). Press 'Save' to keep changes.")
                close_popup()
            else:
                messagebox.showwarning("Warning", err, parent=popup)

        popup.protocol("WM_DELETE_WINDOW", close_popup)
        popup.bind("<Destroy>", on_destroy)
        popup.bind("<Return>", confirm)
        popup.bind("<Escape>", close_popup)

        tk.Label(popup, text="Enter key to press:").pack(pady=5, padx=12)
        entry = tk.Entry(popup, width=20)
        entry.pack(pady=2, padx=12)
        entry.focus_set()
        tk.Button(popup, text="Add", command=confirm).pack(pady=5)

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
            try:
                if action["type"] == "click":
                    new_x = int(x_entry.get())
                    new_y = int(y_entry.get())
                    move = move_var_edit.get()
                    action.update({"x": new_x, "y": new_y, "move_before_click": move})
                elif action["type"] == "keypress":
                    new_key, err = self._validate_keypress_name(key_entry.get())
                    if err is not None:
                        messagebox.showerror("Invalid", err, parent=edit_window)
                        return
                    action["key"] = new_key
                
                self.click_positions[index] = action
                self.update_listbox()
                self.update_status("Action edited. Press 'Save' to keep changes.")
                close_edit_window()

            except ValueError:
                messagebox.showerror("Invalid", "X and Y must be integers.", parent=edit_window)

        edit_window.protocol("WM_DELETE_WINDOW", close_edit_window)
        edit_window.bind("<Destroy>", on_destroy)
        edit_window.bind("<Return>", save_changes)
        edit_window.bind("<Escape>", close_edit_window)

        if action["type"] == "click":
            tk.Label(edit_window, text="X:").pack(padx=12)
            x_entry = tk.Entry(edit_window)
            x_entry.insert(0, str(action["x"]))
            x_entry.pack(padx=12)
            x_entry.focus_set()

            tk.Label(edit_window, text="Y:").pack(padx=12)
            y_entry = tk.Entry(edit_window)
            y_entry.insert(0, str(action["y"]))
            y_entry.pack(padx=12)

            move_var_edit = tk.BooleanVar(value=action.get("move_before_click", False))
            tk.Checkbutton(edit_window, text="Move Before Click", variable=move_var_edit).pack(padx=12)
        
        elif action["type"] == "keypress":
            tk.Label(edit_window, text="Key:").pack(padx=12)
            key_entry = tk.Entry(edit_window)
            key_entry.insert(0, action["key"])
            key_entry.pack(padx=12)
            key_entry.focus_set()

        tk.Button(edit_window, text="Save", command=save_changes).pack(pady=10)

    # --- Controls & Status ---
    def create_control_frame(self):
        control_frame = tk.LabelFrame(self.root, text="Controls")
        control_frame.pack(fill="x", padx=10, pady=5)

        self.start_button = tk.Button(control_frame, text="Start (F6)", command=self.start_clicking, height=2)
        self.start_button.pack(side="left", expand=True, fill="both", padx=5, pady=5)

        self.stop_button = tk.Button(control_frame, text="Stop (F6)", command=self.stop_clicking, height=2, state=tk.DISABLED)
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
            self.add_pos_button,
            self.add_key_button,
            self.remove_pos_button,
            self.listbox,
            *self.interval_entries,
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

        actions_snapshot = copy.deepcopy(self.click_positions)
        created_thread = []

        def handle_error(exc):
            worker = created_thread[0] if created_thread else None
            self._dispatch_to_ui(lambda w=worker, e=exc: self._on_worker_error(w, e))

        def handle_finish():
            worker = created_thread[0] if created_thread else None
            self._dispatch_to_ui(lambda w=worker: self._on_worker_finish(w))

        try:
            thread = ClickerThread(
                actions_snapshot,
                interval,
                on_error=handle_error,
                on_finish=handle_finish,
            )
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

    def on_close(self):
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
        try:
            keyboard.unhook_all_hotkeys()
        except Exception:
            pass
        self.root.destroy()


if __name__ == "__main__":
    configure_logging()
    enable_dpi_awareness()
    root = tk.Tk()
    install_tk_exception_hook(root)
    app = AutoClickerApp(root)
    root.mainloop()
