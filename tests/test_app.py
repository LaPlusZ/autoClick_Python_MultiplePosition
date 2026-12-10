import gc
import importlib
import json
import logging
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk
from types import SimpleNamespace

import pytest

import preset_manager


def _find_widgets(parent, widget_type):
    found = []
    for child in parent.winfo_children():
        if isinstance(child, widget_type):
            found.append(child)
        found.extend(_find_widgets(child, widget_type))
    return found


@pytest.fixture
def app_ctx(input_stubs, tmp_path, monkeypatch):
    """Create a hidden AutoClickerApp backed by isolated stubs and temp presets file."""
    presets_path = tmp_path / "presets.json"
    monkeypatch.setattr(preset_manager, "PRESETS_FILE", str(presets_path))

    import app as app_mod

    app_mod = importlib.reload(app_mod)

    root = None
    last_exc = None
    for attempt in range(2):
        try:
            root = tk.Tk()
            break
        except tk.TclError as exc:
            last_exc = exc
            gc.collect()
            if attempt == 0:
                time.sleep(0.05)
    if root is None:
        pytest.skip(f"Tkinter display unavailable: {last_exc}")

    root.withdraw()
    instance = app_mod.AutoClickerApp(root)

    try:
        yield SimpleNamespace(
            app=instance,
            root=root,
            mod=app_mod,
            stubs=input_stubs,
            presets_path=presets_path,
        )
    finally:
        try:
            if root.winfo_exists():
                root.update_idletasks()
                instance.on_close(confirm=False)
        except tk.TclError:
            pass
        gc.collect()


def test_hotkeys_marshaled_via_root_after_and_modal_gating(app_ctx, monkeypatch):
    app = app_ctx.app
    root = app_ctx.root
    hotkeys = app_ctx.stubs.calls["hotkeys"]

    assert "F6" in hotkeys
    assert "F8" in hotkeys

    after_calls = []
    orig_after = root.after

    def spy_after(delay, callback, *args):
        after_calls.append((delay, callback))
        return orig_after(delay, callback, *args)

    monkeypatch.setattr(root, "after", spy_after)

    hotkeys["F8"]()
    assert any(delay == 0 for delay, _ in after_calls)

    root.update()
    assert len(app.click_positions) == 1

    # While _modal_open is True, hotkeys are ignored.
    app._modal_open = True
    app._handle_f8_hotkey()
    assert len(app.click_positions) == 1

    started = []
    monkeypatch.setattr(app, "toggle_clicking", lambda: started.append(True))
    app._handle_f6_hotkey()
    assert started == []
    app._modal_open = False
    app._handle_f6_hotkey()
    assert started == [True]


def test_deepcopy_preset_isolation(app_ctx):
    app = app_ctx.app

    app.presets = {
        "alpha": [{"type": "click", "x": 10, "y": 20, "move_before_click": False}],
        "beta": [{"type": "keypress", "key": "a"}],
    }
    app.update_preset_menu()
    app.current_preset_var.set("alpha")

    # Mutating working list must not mutate saved preset before Save.
    app.click_positions[0]["x"] = 999
    assert app.presets["alpha"][0]["x"] == 10

    assert app.save_current_preset() is True
    assert app.presets["alpha"][0]["x"] == 999
    app.click_positions[0]["x"] = 123
    assert app.presets["alpha"][0]["x"] == 999


def test_editing_locked_while_busy_and_direct_button_bindings(app_ctx, monkeypatch):
    app = app_ctx.app
    root = app_ctx.root

    assert app.start_button.cget("command")
    assert app.stop_button.cget("command")

    class FakeWorker:
        def __init__(self, actions, interval, on_error=None, on_finish=None, **_kw):
            self.actions = actions
            self.interval = interval
            self.on_error = on_error
            self.on_finish = on_finish
            self.alive = True

        def start(self):
            pass

        def is_alive(self):
            return self.alive

        def stop(self):
            self.alive = False

        def join(self, timeout=None):
            pass

    monkeypatch.setattr(app_ctx.mod, "ClickerThread", FakeWorker)

    app.click_positions = [{"type": "keypress", "key": "a"}]
    app.update_listbox()
    app.start_clicking()

    assert str(app.start_button.cget("state")) == tk.DISABLED
    assert str(app.stop_button.cget("state")) == tk.NORMAL
    assert str(app.listbox.cget("state")) == tk.DISABLED
    for widget in (
        app.add_pos_button,
        app.pick_pos_button,
        app.add_key_button,
        app.add_delay_button,
        app.move_up_button,
        app.move_down_button,
        app.duplicate_button,
        app.clear_all_button,
        app.import_preset_button,
        app.export_preset_button,
        app.hotkeys_button,
        app.max_loops_entry,
        app.start_delay_entry,
        app.jitter_entry,
        app.always_on_top_check,
    ):
        assert str(widget.cget("state")) == tk.DISABLED

    # Calling editing operations while busy must be ignored.
    app.add_current_position()
    assert len(app.click_positions) == 1

    app.stop_button.invoke()
    root.update()
    assert str(app.start_button.cget("state")) == tk.NORMAL
    assert str(app.stop_button.cget("state")) == tk.DISABLED
    assert str(app.listbox.cget("state")) == tk.NORMAL

    # Invoking stop_button when already stopped must NOT start clicking.
    app.stop_button.invoke()
    assert app.clicker_thread is None


def test_worker_error_status_preserved_on_finish(app_ctx, monkeypatch):
    app = app_ctx.app
    root = app_ctx.root
    captured = {}

    class ErrorWorker:
        def __init__(self, actions, interval, on_error=None, on_finish=None, **_kw):
            captured["on_error"] = on_error
            captured["on_finish"] = on_finish
            self.alive = True

        def start(self):
            self.alive = False
            captured["on_error"](RuntimeError("failsafe triggered"))
            captured["on_finish"]()

        def is_alive(self):
            return self.alive

        def stop(self):
            self.alive = False

        def join(self, timeout=None):
            pass

    monkeypatch.setattr(app_ctx.mod, "ClickerThread", ErrorWorker)
    app.click_positions = [{"type": "keypress", "key": "a"}]
    app.start_clicking()
    root.update()

    assert "failsafe triggered" in app.status_label.cget("text")
    assert str(app.start_button.cget("state")) == tk.NORMAL
    assert str(app.stop_button.cget("state")) == tk.DISABLED


def test_safe_stop_blocks_overlapping_start_until_thread_exits(app_ctx, monkeypatch):
    app = app_ctx.app
    root = app_ctx.root
    release = threading.Event()

    class SlowWorker:
        def __init__(self, actions, interval, on_error=None, on_finish=None, **_kw):
            self.thread = threading.Thread(target=lambda: release.wait(timeout=2.0), daemon=True)

        def start(self):
            self.thread.start()

        def is_alive(self):
            return self.thread.is_alive()

        def stop(self):
            pass

        def join(self, timeout=None):
            self.thread.join(timeout=timeout)

    monkeypatch.setattr(app_ctx.mod, "ClickerThread", SlowWorker)
    app.click_positions = [{"type": "keypress", "key": "a"}]
    app.start_clicking()
    app.stop_clicking()

    assert app._stopping is True
    assert str(app.start_button.cget("state")) == tk.DISABLED
    assert str(app.stop_button.cget("state")) == tk.DISABLED

    # Cannot start a second thread while the old one is still stopping.
    app.start_clicking()
    assert app.clicker_thread is None

    release.set()
    for _ in range(30):
        root.update()
        if not app._stopping:
            break
        time.sleep(0.02)

    assert app._stopping is False
    assert str(app.start_button.cget("state")) == tk.NORMAL


@pytest.mark.parametrize("bad_ms", ["nan", "inf", "-inf", "-1", "abc"])
def test_invalid_intervals_rejected_without_fallback(app_ctx, bad_ms):
    app = app_ctx.app
    app.click_positions = [{"type": "keypress", "key": "a"}]
    app.hours_var.set("0")
    app.mins_var.set("0")
    app.secs_var.set("0")
    app.milliseconds_var.set(bad_ms)

    assert app.get_interval() is None
    app.start_clicking()
    assert app.status_label.cget("text") == "Status: Error: Invalid interval value."
    assert app.clicker_thread is None


def test_zero_interval_rejected_on_start(app_ctx):
    app = app_ctx.app
    app.click_positions = [{"type": "keypress", "key": "a"}]
    app.hours_var.set("0")
    app.mins_var.set("0")
    app.secs_var.set("0")
    app.milliseconds_var.set("0")

    assert app.get_interval() == 0.0
    app.start_clicking()
    assert app.status_label.cget("text") == "Status: Interval must be positive."
    assert app.clicker_thread is None


def test_enable_dpi_awareness_fallback_and_non_win32(app_ctx, monkeypatch):
    app_mod = app_ctx.mod
    called = []

    monkeypatch.setattr(app_mod.sys, "platform", "linux")
    app_mod.enable_dpi_awareness()
    assert called == []

    fake_shcore = SimpleNamespace(
        SetProcessDpiAwareness=lambda _lvl: (_ for _ in ()).throw(OSError("unsupported"))
    )
    fake_user32 = SimpleNamespace(SetProcessDPIAware=lambda: called.append("user32"))
    monkeypatch.setattr(app_mod.sys, "platform", "win32")
    monkeypatch.setattr(
        app_mod.ctypes,
        "windll",
        SimpleNamespace(shcore=fake_shcore, user32=fake_user32),
        raising=False,
    )
    app_mod.enable_dpi_awareness()
    assert called == ["user32"]


def test_window_is_resizable_with_minsize(app_ctx):
    root = app_ctx.root
    assert root.resizable() == (1, 1)
    min_w, min_h = root.minsize()
    assert min_w > 0
    assert min_h > 0


def test_save_preset_as_strip_and_overwrite_confirm(app_ctx, monkeypatch):
    app = app_ctx.app
    warnings = []
    confirms = []

    monkeypatch.setattr(app_ctx.mod.messagebox, "showwarning", lambda *a, **k: warnings.append(a))

    # Whitespace-only name is rejected.
    monkeypatch.setattr(app_ctx.mod.simpledialog, "askstring", lambda *a, **k: "   ")
    app.save_preset_as()
    assert len(warnings) == 1

    # Valid name is stripped and saved; overwriting prompts confirmation.
    monkeypatch.setattr(app_ctx.mod.simpledialog, "askstring", lambda *a, **k: "  combo  ")
    app.click_positions = [{"type": "keypress", "key": "a"}]
    app.save_preset_as()
    assert "combo" in app.presets

    monkeypatch.setattr(app_ctx.mod.simpledialog, "askstring", lambda *a, **k: "combo")
    monkeypatch.setattr(
        app_ctx.mod.messagebox,
        "askyesno",
        lambda *a, **k: confirms.append(a) or False,
    )
    app.click_positions = [{"type": "keypress", "key": "b"}]
    app.save_preset_as()
    assert len(confirms) == 1
    assert app.presets["combo"] == [{"type": "keypress", "key": "a"}]


def test_sorted_preset_selection_on_load_and_delete(app_ctx, monkeypatch):
    app = app_ctx.app
    preset_manager.save_presets(
        {
            "zeta": [{"type": "keypress", "key": "a"}],
            "alpha": [{"type": "keypress", "key": "b"}],
            "mid": [{"type": "keypress", "key": "c"}],
        },
        presets_file=app_ctx.presets_path,
    )
    app.load_all_presets()
    assert app.current_preset_var.get() == "alpha"

    monkeypatch.setattr(app_ctx.mod.messagebox, "askyesno", lambda *a, **k: True)
    app.delete_current_preset()
    assert app.current_preset_var.get() == "mid"


def test_keyboard_keys_validation_and_combos(app_ctx):
    app = app_ctx.app
    assert app._validate_keypress_name("  ENTER ") == ("enter", None)
    assert app._validate_keypress_name(" CTRL + C ") == ("ctrl+c", None)
    assert app._validate_keypress_name("   ")[0] is None
    assert app._validate_keypress_name("ctrl+")[0] is None
    assert app._validate_keypress_name("ctrl+not_a_real_key")[0] is None


def test_listbox_scrollbar_bbox_right_click_and_unknown_action_fallback(app_ctx, monkeypatch):
    app = app_ctx.app
    root = app_ctx.root
    popups = []
    monkeypatch.setattr(app.context_menu, "tk_popup", lambda x, y: popups.append((x, y)))

    assert app.listbox_scrollbar.cget("command")
    assert app.listbox.cget("yscrollcommand")
    menu_labels = [
        app.context_menu.entrycget(i, "label")
        for i in range(app.context_menu.index("end") + 1)
        if app.context_menu.type(i) == "command"
    ]
    assert menu_labels == ["Edit", "Duplicate", "Move Up", "Move Down", "Remove"]

    app.click_positions = [
        {"type": "click", "x": 10, "y": 20, "move_before_click": True},
        {"type": "mystery"},
    ]
    app.update_listbox()
    assert app.listbox.size() == 2
    assert app.listbox.get(1) == "Unknown action: mystery"

    root.update_idletasks()
    # Empty/below-items coordinate should NOT open context menu.
    app.on_right_click(SimpleNamespace(y=500, x_root=10, y_root=500))
    assert popups == []

    # Clicking inside row 0 bbox opens context menu and selects row 0.
    bbox = app.listbox.bbox(0)
    if bbox:
        app.on_right_click(SimpleNamespace(y=bbox[1] + 1, x_root=10, y_root=10))
        assert len(popups) == 1
        assert app.listbox.curselection() == (0,)


def test_move_duplicate_clear_and_selection_preservation(app_ctx, monkeypatch):
    app = app_ctx.app
    app.click_positions = [
        {"type": "keypress", "key": "a"},
        {"type": "keypress", "key": "b"},
        {"type": "keypress", "key": "c"},
    ]
    app.update_listbox(select_index=1)
    assert app.listbox.curselection() == (1,)

    app.move_action_up()
    assert [a["key"] for a in app.click_positions] == ["b", "a", "c"]
    assert app.listbox.curselection() == (0,)

    app.move_action_down()
    assert [a["key"] for a in app.click_positions] == ["a", "b", "c"]
    assert app.listbox.curselection() == (1,)

    app.duplicate_selected()
    assert [a["key"] for a in app.click_positions] == ["a", "b", "b", "c"]
    assert app.listbox.curselection() == (2,)
    assert app._dirty is True

    monkeypatch.setattr(app_ctx.mod.messagebox, "askyesno", lambda *a, **k: False)
    app.clear_all_actions()
    assert len(app.click_positions) == 4

    monkeypatch.setattr(app_ctx.mod.messagebox, "askyesno", lambda *a, **k: True)
    app.clear_all_actions()
    assert app.click_positions == []


def test_add_delay_keypress_combo_and_rich_edit_dialogs(app_ctx):
    app = app_ctx.app

    # 1. Add Delay dialog
    app.add_delay_popup()
    delay_dlg = app._active_dialog
    assert delay_dlg is not None
    entries = _find_widgets(delay_dlg, tk.Entry)
    entries[0].delete(0, tk.END)
    entries[0].insert(0, "1.25")
    buttons = _find_widgets(delay_dlg, tk.Button)
    buttons[0].invoke()
    assert app.click_positions[-1] == {"type": "delay", "duration": 1.25}
    assert app.listbox.get(0) == "Delay: 1.25s"

    # 2. Add Keypress dialog with ttk.Combobox, combo key, and delay_after
    app.add_keypress_popup()
    kp_dlg = app._active_dialog
    combos = _find_widgets(kp_dlg, ttk.Combobox)
    assert len(combos) == 1
    assert "enter" in combos[0].cget("values")
    combos[0].set("ctrl+c")
    kp_entries = [w for w in _find_widgets(kp_dlg, tk.Entry) if not isinstance(w, ttk.Combobox)]
    kp_entries[0].insert(0, "0.4")
    kp_buttons = _find_widgets(kp_dlg, tk.Button)
    add_btn = next(b for b in kp_buttons if b.cget("text") == "Add")
    add_btn.invoke()
    assert app.click_positions[-1] == {"type": "keypress", "key": "ctrl+c", "delay_after": 0.4}
    assert app.listbox.get(1) == "Key Press: ctrl+c wait=0.4s"

    # 3. Edit Click action with rich fields (button, clicks, hold_duration, delay_after)
    app.click_positions.insert(0, {"type": "click", "x": 10, "y": 20, "move_before_click": False})
    app.update_listbox(select_index=0)
    app.edit_selected()
    edit_dlg = app._active_dialog
    edit_combos = _find_widgets(edit_dlg, ttk.Combobox)
    edit_combos[0].set("right")
    edit_entries = [w for w in _find_widgets(edit_dlg, tk.Entry) if not isinstance(w, ttk.Combobox)]
    # edit_entries order: X, Y, Clicks, Hold, Delay after
    edit_entries[2].delete(0, tk.END)
    edit_entries[2].insert(0, "2")
    edit_entries[3].delete(0, tk.END)
    edit_entries[3].insert(0, "0.15")
    edit_entries[4].delete(0, tk.END)
    edit_entries[4].insert(0, "0.5")
    save_btn = next(b for b in _find_widgets(edit_dlg, tk.Button) if b.cget("text") == "Save")
    save_btn.invoke()

    assert app.click_positions[0] == {
        "type": "click",
        "x": 10,
        "y": 20,
        "move_before_click": False,
        "button": "right",
        "clicks": 2,
        "hold_duration": 0.15,
        "delay_after": 0.5,
    }
    assert app.listbox.get(0) == "Click: 10, 20 [right] x2 hold=0.15s wait=0.5s"


def test_playback_options_on_action_highlight_and_natural_completion(app_ctx, monkeypatch):
    app = app_ctx.app
    root = app_ctx.root
    captured = {}

    class InspectWorker:
        def __init__(self, actions, interval, **kwargs):
            captured["actions"] = actions
            captured["interval"] = interval
            captured["kwargs"] = kwargs
            self.max_loops = kwargs.get("max_loops")
            self.completed_loops = 0
            self.alive = True

        def start(self):
            captured["kwargs"]["on_action"](1)
            self.completed_loops = 3
            self.alive = False
            captured["kwargs"]["on_finish"]()

        def is_alive(self):
            return self.alive

        def stop(self):
            self.alive = False

        def join(self, timeout=None):
            pass

    monkeypatch.setattr(app_ctx.mod, "ClickerThread", InspectWorker)

    app.click_positions = [
        {"type": "keypress", "key": "a"},
        {"type": "keypress", "key": "b"},
    ]
    app.update_listbox()
    app.max_loops_var.set("3")
    app.start_delay_var.set("0.5")
    app.jitter_var.set("0.1")

    topmost_calls = []
    monkeypatch.setattr(
        root,
        "attributes",
        lambda *args: topmost_calls.append(args),
    )
    app.always_on_top_var.set(True)
    app.toggle_always_on_top()
    assert topmost_calls[-1] == ("-topmost", True)

    app.start_clicking()
    root.update()

    assert captured["kwargs"]["max_loops"] == 3
    assert captured["kwargs"]["start_delay"] == 0.5
    assert captured["kwargs"]["jitter"] == 0.1
    assert app.listbox.curselection() == (1,)
    assert app.status_label.cget("text") == "Status: Completed (3 loops)"

    # Invalid playback option blocks start
    app.max_loops_var.set("-2")
    assert app.get_playback_options() is None
    app.start_clicking()
    assert app.status_label.cget("text") == "Status: Error: Invalid playback options."


def test_live_cursor_preview_and_pick_countdown(app_ctx, monkeypatch):
    app = app_ctx.app
    root = app_ctx.root
    pg = app_ctx.stubs.pyautogui

    pg.position = lambda: (777, 888)
    app._update_cursor_preview()
    assert app.cursor_pos_label.cget("text") == "Cursor: (777, 888)"
    assert app._cursor_after_id is not None

    # Cancel scheduled pick timer and drive countdown ticks directly
    app.start_pick_countdown()
    assert app._pick_after_id is not None
    assert "3s" in app.status_label.cget("text")
    root.after_cancel(app._pick_after_id)
    app._pick_after_id = None

    app._tick_pick_countdown()
    assert "2s" in app.status_label.cget("text")
    if app._pick_after_id is not None:
        root.after_cancel(app._pick_after_id)
        app._pick_after_id = None

    app._tick_pick_countdown()
    assert "1s" in app.status_label.cget("text")
    if app._pick_after_id is not None:
        root.after_cancel(app._pick_after_id)
        app._pick_after_id = None

    app._tick_pick_countdown()
    assert app.click_positions[-1] == {
        "type": "click",
        "x": 777,
        "y": 888,
        "move_before_click": True,
    }


def test_custom_hotkeys_rebinding_updates_labels_and_rolls_back(app_ctx, monkeypatch):
    app = app_ctx.app
    kb = app_ctx.stubs.keyboard
    calls = app_ctx.stubs.calls

    app.open_hotkeys_dialog()
    dlg = app._active_dialog
    entries = _find_widgets(dlg, tk.Entry)
    entries[0].delete(0, tk.END)
    entries[0].insert(0, "F9")
    entries[1].delete(0, tk.END)
    entries[1].insert(0, "F10")
    save_btn = next(b for b in _find_widgets(dlg, tk.Button) if b.cget("text") == "Save")
    save_btn.invoke()

    assert app.toggle_hotkey == "F9"
    assert app.add_pos_hotkey == "F10"
    assert "F9" in calls["hotkeys"]
    assert "F10" in calls["hotkeys"]
    assert app.start_button.cget("text") == "Start (F9)"
    assert app.stop_button.cget("text") == "Stop (F9)"
    assert app.add_pos_button.cget("text") == "Add Pos (F10)"

    # Rollback when add_hotkey fails for the new key
    orig_add = kb.add_hotkey

    def fail_on_bad(key, cb):
        if key == "BADKEY":
            raise ValueError("invalid hotkey")
        return orig_add(key, cb)

    monkeypatch.setattr(kb, "add_hotkey", fail_on_bad)
    monkeypatch.setattr(app_ctx.mod.messagebox, "showerror", lambda *a, **k: None)

    app.open_hotkeys_dialog()
    dlg2 = app._active_dialog
    entries2 = _find_widgets(dlg2, tk.Entry)
    entries2[0].delete(0, tk.END)
    entries2[0].insert(0, "BADKEY")
    save_btn2 = next(b for b in _find_widgets(dlg2, tk.Button) if b.cget("text") == "Save")
    save_btn2.invoke()

    assert app.toggle_hotkey == "F9"
    assert app.add_pos_hotkey == "F10"
    assert "F9" in calls["hotkeys"]


def test_dirty_state_per_preset_settings_and_import_export(app_ctx, tmp_path, monkeypatch):
    app = app_ctx.app
    root = app_ctx.root
    prompts = []
    infos = []

    monkeypatch.setattr(app_ctx.mod.messagebox, "showinfo", lambda *a, **k: infos.append(a))

    # Clean state: title has no '*', switching presets does not prompt
    assert app._dirty is False
    assert not root.title().endswith("*")

    app.presets = {
        "alpha": [{"type": "keypress", "key": "a"}],
        "beta": [{"type": "keypress", "key": "b"}],
    }
    app.update_preset_menu()
    app.current_preset_var.set("alpha")

    # Modifying interval/playback or actions sets _dirty=True and adds '*'
    app.milliseconds_var.set("750")
    app.max_loops_var.set("4")
    app.start_delay_var.set("1.5")
    app.jitter_var.set("0.2")
    assert app._dirty is True
    assert root.title().endswith("*")

    # Non-blocking save clears _dirty and saves per-preset settings without showinfo
    assert app.save_current_preset() is True
    assert app._dirty is False
    assert not root.title().endswith("*")
    assert infos == []
    saved_settings = preset_manager.load_preset_settings(app_ctx.presets_path)
    assert saved_settings["alpha"]["milliseconds"] == "750"
    assert saved_settings["alpha"]["max_loops"] == 4
    assert saved_settings["alpha"]["start_delay"] == 1.5
    assert saved_settings["alpha"]["jitter"] == 0.2

    # Switching to beta loads beta's default settings, then switching back restores alpha's
    app.current_preset_var.set("beta")
    assert app.milliseconds_var.get() == "300"
    assert app.max_loops_var.get() == "0"
    app.current_preset_var.set("alpha")
    assert app.milliseconds_var.get() == "750"
    assert app.max_loops_var.get() == "4"

    # When dirty, switching presets prompts askyesnocancel; Cancel aborts switch
    app.add_current_position()
    assert app._dirty is True
    monkeypatch.setattr(
        app_ctx.mod.messagebox,
        "askyesnocancel",
        lambda *a, **k: prompts.append(a) or None,
    )
    app.current_preset_var.set("beta")
    assert len(prompts) == 1
    assert app.current_preset_var.get() == "alpha"

    # When dirty, on_close(confirm=True) prompts and Cancel aborts close
    app.on_close(confirm=True)
    assert len(prompts) == 2
    assert root.winfo_exists()

    # Discard changes and test Export / Import
    monkeypatch.setattr(app_ctx.mod.messagebox, "askyesnocancel", lambda *a, **k: False)
    export_file = tmp_path / "exported_alpha.json"
    monkeypatch.setattr(
        app_ctx.mod.filedialog,
        "asksaveasfilename",
        lambda **k: str(export_file),
    )
    app.export_preset_dialog()
    assert export_file.exists()
    exported_payload = json.loads(export_file.read_text(encoding="utf-8"))
    assert exported_payload["name"] == "alpha"

    import_file = tmp_path / "imported_macro.json"
    preset_manager.export_preset(
        import_file,
        "gamma",
        [{"type": "delay", "duration": 0.8}],
        settings={"milliseconds": "150", "max_loops": 2},
    )
    monkeypatch.setattr(
        app_ctx.mod.filedialog,
        "askopenfilename",
        lambda **k: str(import_file),
    )
    app.import_preset_dialog()
    assert "gamma" in app.presets
    assert app.current_preset_var.get() == "gamma"
    assert app.milliseconds_var.get() == "150"
    assert app.max_loops_var.get() == "2"


def test_on_close_unhooks_hotkeys(app_ctx):
    app = app_ctx.app
    root = app_ctx.root
    app.on_close(confirm=False)
    assert len(app_ctx.stubs.calls["removed_hotkeys"]) == 2
    assert app_ctx.stubs.calls["hotkeys"] == {}
    try:
        exists = bool(root.winfo_exists())
    except tk.TclError:
        exists = False
    assert not exists


def test_logging_paths_and_configure_logging(app_ctx, tmp_path, monkeypatch):
    app_mod = app_ctx.mod
    orig_excepthook = sys.excepthook
    log_path = tmp_path / "logs" / "autoclicker.log"

    try:
        monkeypatch.setattr(app_mod.os, "name", "nt")
        monkeypatch.setenv("APPDATA", r"C:\Users\Bob\AppData\Roaming")
        assert app_mod.get_log_file_path().endswith(
            r"AutoClicker\autoclicker.log"
        )

        monkeypatch.setattr(app_mod.os, "name", "posix")
        assert app_mod.get_log_file_path().endswith("autoclicker.log")

        resolved_1 = app_mod.configure_logging(log_path)
        resolved_2 = app_mod.configure_logging(log_path)
        assert resolved_1 == resolved_2
        assert log_path.exists()

        file_handlers = [
            h for h in app_mod.logger.handlers if isinstance(h, logging.FileHandler)
        ]
        assert len(file_handlers) == 1

        app_mod.logger.info("hello log")
        app_mod.install_tk_exception_hook(app_ctx.root)
        try:
            raise ValueError("tk boom")
        except ValueError:
            app_ctx.root.report_callback_exception(*sys.exc_info())

        for h in file_handlers:
            h.flush()

        text = log_path.read_text(encoding="utf-8")
        assert "hello log" in text
        assert "Tkinter callback exception" in text
        assert "tk boom" in text
    finally:
        sys.excepthook = orig_excepthook
        for h in list(app_mod.logger.handlers):
            if isinstance(h, logging.FileHandler):
                app_mod.logger.removeHandler(h)
                h.close()


def test_ttk_combobox_preset_menu_and_dependency_injection(input_stubs, tmp_path, monkeypatch):
    import app as app_mod

    app_mod = importlib.reload(app_mod)
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tkinter display unavailable: {exc}")

    root.withdraw()
    fake_hotkeys = {}
    removed = []

    class FakeHotkeyBackend:
        def add_hotkey(self, key, cb):
            fake_hotkeys[key] = cb
            return key

        def remove_hotkey(self, handle):
            removed.append(handle)
            fake_hotkeys.pop(handle, None)

        def unhook_all_hotkeys(self):
            fake_hotkeys.clear()

    store = preset_manager.PresetStore(tmp_path / "injected" / "presets.json")
    store.save_presets(
        {
            "zeta": [{"type": "keypress", "key": "a"}],
            "alpha": [{"type": "keypress", "key": "b"}],
        }
    )

    try:
        # 1. auto_register_hotkeys=False, auto_load_presets=False skips startup I/O/hotkeys
        app_no_init = app_mod.AutoClickerApp(
            root,
            hotkey_backend=FakeHotkeyBackend(),
            preset_store=store,
            auto_register_hotkeys=False,
            auto_load_presets=False,
        )
        assert isinstance(app_no_init.preset_menu, ttk.Combobox)
        assert fake_hotkeys == {}
        assert app_no_init.presets == {}
        app_no_init._cursor_after_id and root.after_cancel(app_no_init._cursor_after_id)
        app_no_init._cursor_after_id = None
        for child in list(root.winfo_children()):
            child.destroy()

        # 2. Full injection with auto init uses injected store and hotkey backend
        app = app_mod.AutoClickerApp(
            root,
            hotkey_backend=FakeHotkeyBackend(),
            preset_store=store,
        )
        assert isinstance(app.preset_menu, ttk.Combobox)
        assert tuple(app.preset_menu.cget("values")) == ("alpha", "zeta")
        assert str(app.preset_menu.cget("state")) == "readonly"
        assert set(fake_hotkeys.keys()) == {"F6", "F8"}

        app._set_editing_enabled(False)
        assert str(app.preset_menu.cget("state")) == tk.DISABLED
        app._set_editing_enabled(True)
        assert str(app.preset_menu.cget("state")) == "readonly"

        app.on_close(confirm=False)
        assert removed == ["F6", "F8"]
    finally:
        try:
            if root.winfo_exists():
                root.destroy()
        except tk.TclError:
            pass

