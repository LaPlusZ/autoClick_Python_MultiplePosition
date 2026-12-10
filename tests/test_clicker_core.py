import pytest


def test_snapshot_isolation_on_init(input_stubs):
    ClickerThread = input_stubs.clicker_core.ClickerThread
    actions = [{"type": "click", "x": 10, "y": 20, "move_before_click": False}]
    thread = ClickerThread(actions, 0.1)

    actions[0]["x"] = 999
    actions.append({"type": "keypress", "key": "a"})

    assert thread.actions == [{"type": "click", "x": 10, "y": 20, "move_before_click": False}]


@pytest.mark.parametrize("bad_actions", [None, []])
def test_invalid_actions_raise_value_error(input_stubs, bad_actions):
    ClickerThread = input_stubs.clicker_core.ClickerThread
    with pytest.raises(ValueError):
        ClickerThread(bad_actions, 0.1)


@pytest.mark.parametrize(
    "bad_interval",
    [0, -0.5, float("nan"), float("inf"), float("-inf"), True, False, "0.1"],
)
def test_invalid_interval_raises_value_error(input_stubs, bad_interval):
    ClickerThread = input_stubs.clicker_core.ClickerThread
    with pytest.raises(ValueError):
        ClickerThread([{"type": "keypress", "key": "a"}], bad_interval)


def test_empty_actions_guard_in_run_prevents_spin_and_calls_on_finish(input_stubs):
    ClickerThread = input_stubs.clicker_core.ClickerThread
    finished = []
    errors = []
    thread = ClickerThread(
        [{"type": "keypress", "key": "a"}],
        0.1,
        on_error=errors.append,
        on_finish=lambda: finished.append(True),
    )
    thread.actions.clear()
    thread.run()

    assert finished == [True]
    assert errors == []


def test_mouse_up_released_in_finally_and_callbacks_invoked(input_stubs):
    ClickerThread = input_stubs.clicker_core.ClickerThread
    pd = input_stubs.pydirectinput
    calls = input_stubs.calls

    mouse_up_attempts = []

    def flaky_mouse_up():
        mouse_up_attempts.append(True)
        if len(mouse_up_attempts) == 1:
            raise RuntimeError("mouseUp failed")
        calls["mouse_ups"] += 1

    pd.mouseUp = flaky_mouse_up

    errors = []
    finished = []
    thread = ClickerThread(
        [{"type": "click", "x": 10, "y": 20, "move_before_click": False}],
        0.1,
        on_error=errors.append,
        on_finish=lambda: finished.append(True),
    )
    thread.run()

    assert calls["mouse_downs"] == 1
    assert len(mouse_up_attempts) == 2
    assert calls["mouse_ups"] == 1
    assert len(errors) == 1
    assert isinstance(errors[0], RuntimeError)
    assert finished == [True]


def test_pause_set_to_zero_and_callback_exceptions_swallowed(input_stubs):
    ClickerThread = input_stubs.clicker_core.ClickerThread
    pg = input_stubs.pyautogui
    pd = input_stubs.pydirectinput

    def bad_on_error(_exc):
        raise RuntimeError("broken error callback")

    def bad_on_finish():
        raise RuntimeError("broken finish callback")

    pg.press = lambda _k: (_ for _ in ()).throw(ValueError("boom"))

    thread = ClickerThread(
        [{"type": "keypress", "key": "a"}],
        0.1,
        on_error=bad_on_error,
        on_finish=bad_on_finish,
    )
    # Should not raise out of run() even when both callbacks raise.
    thread.run()

    assert pg.PAUSE == 0
    assert pd.PAUSE == 0


def test_next_time_clamped_on_overrun_prevents_burst_catchup(input_stubs, monkeypatch):
    clicker_core = input_stubs.clicker_core
    pg = input_stubs.pyautogui

    # Fake clock: initial=10.0; first action takes 5.0s (now=15.0);
    # second action completes at 15.02s -> should sleep ~0.08s instead of 0!
    times = iter([10.0, 15.0, 15.02])
    monkeypatch.setattr(clicker_core.time, "perf_counter", lambda: next(times))

    wait_calls = []
    press_count = 0

    def counting_press(_key):
        nonlocal press_count
        press_count += 1

    pg.press = counting_press

    thread = clicker_core.ClickerThread([{"type": "keypress", "key": "a"}], 0.1)

    def fake_wait(timeout):
        wait_calls.append(timeout)
        thread.stop()
        return True

    monkeypatch.setattr(thread._stop_event, "wait", fake_wait)
    thread.run()

    assert press_count == 2
    assert len(wait_calls) == 1
    assert wait_calls[0] == pytest.approx(0.08, abs=1e-6)


def test_virtual_desktop_negative_coords_and_edge_safe_wiggle(input_stubs):
    ClickerThread = input_stubs.clicker_core.ClickerThread
    pg = input_stubs.pyautogui
    calls = input_stubs.calls

    thread = ClickerThread(
        [
            {"type": "click", "x": -500, "y": 100, "move_before_click": False},
            {"type": "click", "x": -500, "y": 100, "move_before_click": True},
        ],
        0.05,
        move_duration=0.0,
    )

    thread.move_slightly(-500, 100)
    thread.move_slightly(1919, 500)

    assert calls["moves"] == [(-500, 100, 0.0), (1919, 500, 0.0)]
    assert calls["rels"] == [(1, 0), (-1, 0), (-1, 0), (1, 0)]
    assert sum(dx for dx, _ in calls["rels"]) == 0

    # Fallback when pyautogui.size() raises
    pg.size = lambda: (_ for _ in ()).throw(RuntimeError("no size"))
    calls["rels"].clear()
    thread.move_slightly(1919, 500)
    assert calls["rels"] == [(1, 0), (-1, 0)]


def test_stop_checked_right_before_mouse_down(input_stubs):
    ClickerThread = input_stubs.clicker_core.ClickerThread
    pg = input_stubs.pyautogui
    calls = input_stubs.calls

    thread = ClickerThread(
        [{"type": "click", "x": 50, "y": 60, "move_before_click": False}],
        0.1,
    )

    def stop_during_move(x, y, duration=0.0):
        calls["moves"].append((x, y, duration))
        thread.stop()

    pg.moveTo = stop_during_move
    thread.run()

    assert calls["moves"] == [(50, 60, 0.0)]
    assert calls["mouse_downs"] == 0
    assert calls["mouse_ups"] == 0


@pytest.mark.parametrize("bad_max_loops", [-1, True, False, 1.5, "3"])
def test_invalid_max_loops_raises_value_error(input_stubs, bad_max_loops):
    ClickerThread = input_stubs.clicker_core.ClickerThread
    with pytest.raises(ValueError):
        ClickerThread([{"type": "keypress", "key": "a"}], 0.1, max_loops=bad_max_loops)


@pytest.mark.parametrize("bad_val", [-0.1, float("nan"), float("inf"), True, "1"])
def test_invalid_start_delay_and_jitter_raise_value_error(input_stubs, bad_val):
    ClickerThread = input_stubs.clicker_core.ClickerThread
    with pytest.raises(ValueError):
        ClickerThread([{"type": "keypress", "key": "a"}], 0.1, start_delay=bad_val)
    with pytest.raises(ValueError):
        ClickerThread([{"type": "keypress", "key": "a"}], 0.1, jitter=bad_val)


def test_max_loops_start_delay_and_on_action_callback(input_stubs, monkeypatch):
    ClickerThread = input_stubs.clicker_core.ClickerThread
    calls = input_stubs.calls
    seen_indices = []
    waits = []

    def bad_then_good_on_action(idx):
        seen_indices.append(idx)
        if idx == 1:
            raise RuntimeError("observer error")

    thread = ClickerThread(
        [
            {"type": "keypress", "key": "a"},
            {"type": "keypress", "key": "b"},
        ],
        0.05,
        max_loops=2,
        start_delay=0.25,
        on_action=bad_then_good_on_action,
    )
    monkeypatch.setattr(thread._stop_event, "wait", lambda t: waits.append(t) or False)
    thread.run()

    assert thread.completed_loops == 2
    assert seen_indices == [0, 1, 0, 1]
    assert calls["presses"] == ["a", "b", "a", "b"]
    assert waits[0] == 0.25

    # max_loops=0 is treated as None (infinite until stopped)
    inf_thread = ClickerThread([{"type": "keypress", "key": "a"}], 0.05, max_loops=0)
    assert inf_thread.max_loops is None


def test_multi_click_button_hold_and_finally_releases_active_button(input_stubs, monkeypatch):
    ClickerThread = input_stubs.clicker_core.ClickerThread
    pd = input_stubs.pydirectinput
    calls = input_stubs.calls
    waits = []

    # Left click uses 0-arg mouseDown/mouseUp; right click uses button="right"
    thread = ClickerThread(
        [
            {"type": "click", "x": 10, "y": 20, "button": "left", "clicks": 1},
            {
                "type": "click",
                "x": 30,
                "y": 40,
                "button": "right",
                "clicks": 2,
                "hold_duration": 0.03,
            },
        ],
        0.05,
        max_loops=1,
    )
    monkeypatch.setattr(thread._stop_event, "wait", lambda t: waits.append(t) or False)
    thread.run()

    assert calls["mouse_down_calls"] == [
        ((), {}),
        ((), {"button": "right"}),
        ((), {"button": "right"}),
    ]
    assert calls["mouse_up_calls"] == [
        ((), {}),
        ((), {"button": "right"}),
        ((), {"button": "right"}),
    ]
    assert waits.count(0.03) == 2

    # If mouseUp raises while right button is down, finally releases button="right"
    released = []
    errors = []

    def up_fail_once(*args, **kwargs):
        released.append((args, kwargs))
        if len(released) == 1:
            raise RuntimeError("release fail")

    pd.mouseUp = up_fail_once
    err_thread = ClickerThread(
        [{"type": "click", "x": 1, "y": 2, "button": "right"}],
        0.05,
        on_error=errors.append,
        max_loops=1,
    )
    err_thread.run()

    assert released == [((), {"button": "right"}), ((), {"button": "right"})]
    assert len(errors) == 1


def test_keypress_combo_and_delay_action_and_delay_after_jitter(input_stubs, monkeypatch):
    clicker_core = input_stubs.clicker_core
    calls = input_stubs.calls
    waits = []

    monkeypatch.setattr(clicker_core.random, "uniform", lambda _a, _b: -0.5)
    thread = clicker_core.ClickerThread(
        [
            {"type": "keypress", "key": "ctrl+shift+c", "delay_after": 0.2},
            {"type": "delay", "duration": 0.75},
        ],
        0.1,
        jitter=0.4,
        max_loops=1,
    )

    clock = iter([10.0, 10.0, 11.0])
    monkeypatch.setattr(clicker_core.time, "perf_counter", lambda: next(clock))
    monkeypatch.setattr(thread._stop_event, "wait", lambda t: waits.append(t) or False)
    thread.run()

    assert calls["hotkey_presses"] == [("ctrl", "shift", "c")]
    # delay_after=0.2 + (-0.5) clamped to 0.0 -> no interval wait; only delay action 0.75s
    assert waits == [0.75]


def test_injected_input_driver_clock_and_action_dataclasses():
    from clicker_core import ClickerThread
    from models import ClickAction, DelayAction, KeyPressAction

    class FakeDriver:
        def __init__(self):
            self.events = []

        def configure_pauses(self):
            self.events.append(("configure_pauses",))

        def move_to(self, x, y, duration=0.0):
            self.events.append(("move_to", x, y, duration))

        def screen_size(self):
            return (1920, 1080)

        def move_rel(self, dx, dy):
            self.events.append(("move_rel", dx, dy))

        def mouse_down(self, button="left"):
            self.events.append(("mouse_down", button))

        def mouse_up(self, button="left"):
            self.events.append(("mouse_up", button))

        def press_key(self, key):
            self.events.append(("press_key", key))

        def hotkey(self, *keys):
            self.events.append(("hotkey", keys))

    driver = FakeDriver()
    clock_ticks = iter([100.0, 100.0, 100.12, 100.5])
    waits = []
    seen_actions = []

    thread = ClickerThread(
        [
            ClickAction(x=1919, y=50, move_before_click=True, button="middle", clicks=1),
            KeyPressAction(key="ctrl+a"),
            DelayAction(duration=0.25),
        ],
        interval=0.1,
        max_loops=1,
        jitter=0.05,
        on_action=seen_actions.append,
        input_driver=driver,
        clock=lambda: next(clock_ticks),
        rand_uniform=lambda _a, _b: 0.02,
    )
    thread._stop_event.wait = lambda t: waits.append(round(t, 4)) or False
    thread.run()

    assert seen_actions == [0, 1, 2]
    assert thread.completed_loops == 1
    assert driver.events == [
        ("configure_pauses",),
        ("move_to", 1919, 50, 0.0),
        ("move_rel", -1, 0),
        ("move_rel", 1, 0),
        ("mouse_down", "middle"),
        ("mouse_up", "middle"),
        ("hotkey", ("ctrl", "a")),
    ]
    assert waits == [0.12, 0.12, 0.25]


