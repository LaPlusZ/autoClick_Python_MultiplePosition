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
