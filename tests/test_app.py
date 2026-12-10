import importlib
import logging
import sys
import threading
import time
import tkinter as tk
from types import SimpleNamespace

import pytest

import preset_manager


@pytest.fixture
def app_ctx(input_stubs, tmp_path, monkeypatch):
    """Create a hidden AutoClickerApp backed by isolated stubs and temp presets file."""
    presets_path = tmp_path / "presets.json"
    monkeypatch.setattr(preset_manager, "PRESETS_FILE", str(presets_path))

    import app as app_mod

    app_mod = importlib.reload(app_mod)

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tkinter display unavailable: {exc}")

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
                instance.on_close()
        except tk.TclError:
            pass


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
    assert len(after_calls) == 1
    assert after_calls[0][0] == 0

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


def test_deepcopy_preset_isolation(app_ctx, monkeypatch):
    app = app_ctx.app
    monkeypatch.setattr(app_ctx.mod.messagebox, "showinfo", lambda *a, **k: None)

    app.presets = {
        "alpha": [{"type": "click", "x": 10, "y": 20, "move_before_click": False}],
        "beta": [{"type": "keypress", "key": "a"}],
    }
    app.update_preset_menu()
    app.current_preset_var.set("alpha")

    # Mutating working list must not mutate saved preset before Save.
    app.click_positions[0]["x"] = 999
    assert app.presets["alpha"][0]["x"] == 10

    app.save_current_preset()
    assert app.presets["alpha"][0]["x"] == 999
    app.click_positions[0]["x"] = 123
    assert app.presets["alpha"][0]["x"] == 999


def test_editing_locked_while_busy_and_direct_button_bindings(app_ctx, monkeypatch):
    app = app_ctx.app
    root = app_ctx.root

    assert app.start_button.cget("command")
    assert app.stop_button.cget("command")

    class FakeWorker:
        def __init__(self, actions, interval, on_error=None, on_finish=None):
            self.actions = actions
            self.interval = interval
            self.on_error = on_error
            self.on_finish = on_finish
            self.alive = True
            self.stopped = False

        def start(self):
            pass

        def is_alive(self):
            return self.alive

        def stop(self):
            self.stopped = True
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
    assert str(app.add_pos_button.cget("state")) == tk.DISABLED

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
        def __init__(self, actions, interval, on_error=None, on_finish=None):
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
        def __init__(self, actions, interval, on_error=None, on_finish=None):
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


def test_keyboard_keys_validation(app_ctx):
    app = app_ctx.app
    assert app._validate_keypress_name("  ENTER ") == ("enter", None)
    assert app._validate_keypress_name("   ")[0] is None
    assert app._validate_keypress_name("not_a_real_key")[0] is None


def test_listbox_bbox_right_click_and_unknown_action_fallback(app_ctx, monkeypatch):
    app = app_ctx.app
    root = app_ctx.root
    popups = []
    monkeypatch.setattr(app.context_menu, "tk_popup", lambda x, y: popups.append((x, y)))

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


def test_on_close_unhooks_hotkeys(app_ctx):
    app = app_ctx.app
    root = app_ctx.root
    app.on_close()
    assert app_ctx.stubs.calls["unhook_count"] == 1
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
