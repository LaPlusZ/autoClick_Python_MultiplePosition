from __future__ import annotations

import copy
import math
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any, Callable, Iterable

from controller import (
    parse_optional_delay,
    validate_hotkey_pair,
    validate_keypress_name,
)


class BaseModalDialog(tk.Toplevel):
    """Shared modal dialog lifecycle (transient, grab_set, Return/Escape, cleanup)."""

    def __init__(
        self,
        parent: tk.Misc,
        title: str,
        on_close: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self._on_close_cb = on_close
        self._closed = False

        self.title(title)
        self.transient(parent)  # type: ignore[arg-type]
        self.grab_set()

        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Destroy>", self._handle_destroy)
        self.bind("<Return>", self._handle_return)
        self.bind("<Escape>", self.close)

    def _notify_closed(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._on_close_cb is not None:
            self._on_close_cb()

    def close(self, *_args: Any) -> None:
        self._notify_closed()
        if self.winfo_exists():
            self.destroy()

    def _handle_destroy(self, event: tk.Event[Any]) -> None:
        if event.widget is self:
            self._notify_closed()

    def _handle_return(self, event: tk.Event[Any]) -> str | None:
        return self.on_confirm(event)

    def on_confirm(self, *_args: Any) -> str | None:
        return None


class AddKeyPressDialog(BaseModalDialog):
    """Modal dialog for adding a key press or '+'-separated hotkey combo."""

    def __init__(
        self,
        parent: tk.Misc,
        valid_keys: Iterable[str] | None,
        on_submit: Callable[[dict[str, Any]], None],
        keysym_mapper: Callable[[tk.Event[Any]], str] | None = None,
        on_close: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent, "Add Key Press", on_close=on_close)
        self._valid_keys = list(valid_keys) if valid_keys is not None else None
        self._on_submit = on_submit
        self._keysym_mapper = keysym_mapper
        self._capturing = False

        self.bind("<KeyPress>", self._on_dialog_keypress)

        sorted_keys = sorted({str(k).lower() for k in (self._valid_keys or [])})
        self.key_var = tk.StringVar(self)
        self.delay_var = tk.StringVar(self)

        tk.Label(self, text="Enter key or combo (e.g. ctrl+c):").pack(
            pady=(8, 2), padx=12
        )
        self.combo = ttk.Combobox(
            self, textvariable=self.key_var, values=sorted_keys, width=22
        )
        self.combo.pack(pady=2, padx=12)
        self.combo.focus_set()

        self.capture_button = tk.Button(
            self, text="Capture Key", command=self._start_capture
        )
        self.capture_button.pack(pady=4)

        tk.Label(self, text="Delay after (s, optional):").pack(pady=(4, 2), padx=12)
        self.delay_entry = tk.Entry(self, textvariable=self.delay_var, width=22)
        self.delay_entry.pack(pady=2, padx=12)

        tk.Button(self, text="Add", command=self.on_confirm).pack(pady=(6, 10))

    def _start_capture(self) -> None:
        self._capturing = True
        self.capture_button.config(text="Press a key...")
        self.focus_set()

    def _on_dialog_keypress(self, event: tk.Event[Any]) -> str | None:
        if not self._capturing:
            return None
        self._capturing = False
        self.capture_button.config(text="Capture Key")
        if self._keysym_mapper is not None:
            detected = self._keysym_mapper(event)
        else:
            detected = (event.keysym or "").lower()
        if detected:
            self.key_var.set(detected)
        self.combo.focus_set()
        return "break"

    def on_confirm(self, *_args: Any) -> str | None:
        if self._capturing:
            return "break"
        key, err = validate_keypress_name(self.key_var.get(), self._valid_keys)
        if err is not None or key is None:
            messagebox.showwarning("Warning", err or "Invalid key.", parent=self)
            return None
        delay_after, delay_err = parse_optional_delay(self.delay_var.get())
        if delay_err is not None:
            messagebox.showwarning("Warning", delay_err, parent=self)
            return None

        action: dict[str, Any] = {"type": "keypress", "key": key}
        if delay_after is not None:
            action["delay_after"] = delay_after
        self._on_submit(action)
        self.close()
        return None


class AddDelayDialog(BaseModalDialog):
    """Modal dialog for adding an explicit wait/delay step."""

    def __init__(
        self,
        parent: tk.Misc,
        on_submit: Callable[[dict[str, Any]], None],
        on_close: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent, "Add Delay", on_close=on_close)
        self._on_submit = on_submit

        tk.Label(self, text="Duration (s):").pack(pady=(8, 2), padx=12)
        self.duration_entry = tk.Entry(self, width=18)
        self.duration_entry.insert(0, "0.5")
        self.duration_entry.pack(pady=2, padx=12)
        self.duration_entry.focus_set()

        tk.Button(self, text="Add", command=self.on_confirm).pack(pady=(6, 10))

    def on_confirm(self, *_args: Any) -> str | None:
        try:
            duration = float(self.duration_entry.get().strip())
        except ValueError:
            messagebox.showerror(
                "Invalid",
                "Duration must be a finite positive number.",
                parent=self,
            )
            return None
        if not math.isfinite(duration) or duration <= 0:
            messagebox.showerror(
                "Invalid",
                "Duration must be a finite positive number.",
                parent=self,
            )
            return None

        self._on_submit({"type": "delay", "duration": duration})
        self.close()
        return None


class EditActionDialog(BaseModalDialog):
    """Modal dialog for editing click, keypress, or delay actions."""

    def __init__(
        self,
        parent: tk.Misc,
        action: dict[str, Any],
        valid_keys: Iterable[str] | None,
        on_submit: Callable[[dict[str, Any]], None],
        on_close: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent, "Edit Action", on_close=on_close)
        self._action = copy.deepcopy(action)
        self._valid_keys = list(valid_keys) if valid_keys is not None else None
        self._on_submit = on_submit

        action_type = self._action.get("type")
        if action_type == "click":
            tk.Label(self, text="X:").pack(padx=12, pady=(6, 0))
            self.x_entry = tk.Entry(self)
            self.x_entry.insert(0, str(self._action["x"]))
            self.x_entry.pack(padx=12)
            self.x_entry.focus_set()

            tk.Label(self, text="Y:").pack(padx=12)
            self.y_entry = tk.Entry(self)
            self.y_entry.insert(0, str(self._action["y"]))
            self.y_entry.pack(padx=12)

            tk.Label(self, text="Button:").pack(padx=12)
            self.button_var = tk.StringVar(
                self, value=self._action.get("button", "left")
            )
            self.button_combo = ttk.Combobox(
                self,
                textvariable=self.button_var,
                values=["left", "right", "middle"],
                state="readonly",
                width=17,
            )
            self.button_combo.pack(padx=12)

            tk.Label(self, text="Clicks (1-10):").pack(padx=12)
            self.clicks_entry = tk.Entry(self)
            self.clicks_entry.insert(0, str(self._action.get("clicks", 1)))
            self.clicks_entry.pack(padx=12)

            tk.Label(self, text="Hold (s):").pack(padx=12)
            self.hold_entry = tk.Entry(self)
            self.hold_entry.insert(0, str(self._action.get("hold_duration", 0.0)))
            self.hold_entry.pack(padx=12)

            tk.Label(self, text="Delay after (s, optional):").pack(padx=12)
            self.delay_after_entry = tk.Entry(self)
            if self._action.get("delay_after") is not None:
                self.delay_after_entry.insert(0, str(self._action["delay_after"]))
            self.delay_after_entry.pack(padx=12)

            self.move_var = tk.BooleanVar(
                self, value=self._action.get("move_before_click", False)
            )
            tk.Checkbutton(
                self, text="Move Before Click", variable=self.move_var
            ).pack(padx=12, pady=(4, 0))

        elif action_type == "keypress":
            sorted_keys = sorted({str(k).lower() for k in (self._valid_keys or [])})
            tk.Label(self, text="Key / Combo:").pack(padx=12, pady=(6, 0))
            self.key_var = tk.StringVar(self, value=self._action["key"])
            self.key_combo = ttk.Combobox(
                self, textvariable=self.key_var, values=sorted_keys, width=22
            )
            self.key_combo.pack(padx=12)
            self.key_combo.focus_set()

            tk.Label(self, text="Delay after (s, optional):").pack(padx=12)
            self.delay_after_entry = tk.Entry(self)
            if self._action.get("delay_after") is not None:
                self.delay_after_entry.insert(0, str(self._action["delay_after"]))
            self.delay_after_entry.pack(padx=12)

        elif action_type == "delay":
            tk.Label(self, text="Duration (s):").pack(padx=12, pady=(6, 0))
            self.duration_entry = tk.Entry(self)
            self.duration_entry.insert(0, str(self._action["duration"]))
            self.duration_entry.pack(padx=12)
            self.duration_entry.focus_set()

        else:
            tk.Label(self, text=f"Unsupported action type: {action_type}").pack(
                padx=12, pady=12
            )

        tk.Button(self, text="Save", command=self.on_confirm).pack(pady=10)

    def on_confirm(self, *_args: Any) -> str | None:
        action_type = self._action.get("type")
        try:
            if action_type == "click":
                new_x = int(self.x_entry.get().strip())
                new_y = int(self.y_entry.get().strip())
                button = self.button_var.get().strip() or "left"
                if button not in ("left", "right", "middle"):
                    messagebox.showerror(
                        "Invalid",
                        "Button must be left, right, or middle.",
                        parent=self,
                    )
                    return None
                clicks = int(self.clicks_entry.get().strip())
                if not (1 <= clicks <= 10):
                    messagebox.showerror(
                        "Invalid",
                        "Clicks must be between 1 and 10.",
                        parent=self,
                    )
                    return None
                hold_duration = float(self.hold_entry.get().strip() or "0")
                if not math.isfinite(hold_duration) or hold_duration < 0:
                    messagebox.showerror(
                        "Invalid",
                        "Hold duration must be >= 0.",
                        parent=self,
                    )
                    return None
                delay_after, delay_err = parse_optional_delay(
                    self.delay_after_entry.get()
                )
                if delay_err is not None:
                    messagebox.showerror("Invalid", delay_err, parent=self)
                    return None

                updated: dict[str, Any] = {
                    "type": "click",
                    "x": new_x,
                    "y": new_y,
                    "move_before_click": bool(self.move_var.get()),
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
                new_key, err = validate_keypress_name(
                    self.key_var.get(), self._valid_keys
                )
                if err is not None or new_key is None:
                    messagebox.showerror("Invalid", err or "Invalid key.", parent=self)
                    return None
                delay_after, delay_err = parse_optional_delay(
                    self.delay_after_entry.get()
                )
                if delay_err is not None:
                    messagebox.showerror("Invalid", delay_err, parent=self)
                    return None
                updated = {"type": "keypress", "key": new_key}
                if delay_after is not None:
                    updated["delay_after"] = delay_after
                action_to_save = updated

            elif action_type == "delay":
                duration = float(self.duration_entry.get().strip())
                if not math.isfinite(duration) or duration <= 0:
                    messagebox.showerror(
                        "Invalid",
                        "Duration must be a finite positive number.",
                        parent=self,
                    )
                    return None
                action_to_save = {"type": "delay", "duration": duration}

            else:
                self.close()
                return None

            self._on_submit(action_to_save)
            self.close()
        except ValueError:
            messagebox.showerror(
                "Invalid",
                "Numeric fields must contain valid numbers.",
                parent=self,
            )
        return None


class HotkeysDialog(BaseModalDialog):
    """Modal dialog for configuring global Start/Stop and Add Position hotkeys."""

    def __init__(
        self,
        parent: tk.Misc,
        toggle_hotkey: str,
        add_pos_hotkey: str,
        on_submit: Callable[[str, str], bool],
        on_close: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent, "Configure Hotkeys", on_close=on_close)
        self._on_submit = on_submit

        tk.Label(self, text="Start / Stop Hotkey:").pack(padx=12, pady=(8, 2))
        self.toggle_entry = tk.Entry(self, width=18)
        self.toggle_entry.insert(0, toggle_hotkey)
        self.toggle_entry.pack(padx=12)
        self.toggle_entry.focus_set()

        tk.Label(self, text="Add Position Hotkey:").pack(padx=12, pady=(8, 2))
        self.add_pos_entry = tk.Entry(self, width=18)
        self.add_pos_entry.insert(0, add_pos_hotkey)
        self.add_pos_entry.pack(padx=12)

        tk.Button(self, text="Save", command=self.on_confirm).pack(pady=10)

    def on_confirm(self, *_args: Any) -> str | None:
        pair, err = validate_hotkey_pair(
            self.toggle_entry.get(), self.add_pos_entry.get()
        )
        if err is not None or pair is None:
            messagebox.showerror("Invalid", err or "Invalid hotkeys.", parent=self)
            return None

        new_toggle, new_add_pos = pair
        try:
            accepted = self._on_submit(new_toggle, new_add_pos)
        except Exception as exc:
            messagebox.showerror(
                "Invalid Hotkey",
                f"Failed to register hotkey: {exc}",
                parent=self,
            )
            return None

        if accepted:
            self.close()
        return None
