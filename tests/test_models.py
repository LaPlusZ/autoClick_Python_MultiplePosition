import sys

import pytest

import models


def test_models_has_no_tkinter_dependency():
    assert "tkinter" not in models.__dict__


def test_click_action_defaults_formatting_and_round_trip():
    minimal = models.ClickAction(x=10, y=-20)
    assert minimal.to_dict() == {
        "type": "click",
        "x": 10,
        "y": -20,
        "move_before_click": False,
    }
    assert minimal.format_label() == "Click: 10, -20"

    rich = models.ClickAction(
        x=30,
        y=40,
        move_before_click=True,
        button="right",
        clicks=3,
        hold_duration=0.25,
        delay_after=0.5,
    )
    assert rich.to_dict() == {
        "type": "click",
        "x": 30,
        "y": 40,
        "move_before_click": True,
        "button": "right",
        "clicks": 3,
        "hold_duration": 0.25,
        "delay_after": 0.5,
    }
    assert rich.format_label() == "Click: 30, 40 (MC) [right] x3 hold=0.25s wait=0.5s"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"x": True, "y": 1},
        {"x": 1, "y": 1.5},
        {"x": 1, "y": 2, "move_before_click": "yes"},
        {"x": 1, "y": 2, "button": "extra"},
        {"x": 1, "y": 2, "clicks": 0},
        {"x": 1, "y": 2, "clicks": 11},
        {"x": 1, "y": 2, "clicks": True},
        {"x": 1, "y": 2, "hold_duration": -0.1},
        {"x": 1, "y": 2, "hold_duration": float("nan")},
        {"x": 1, "y": 2, "delay_after": -1},
        {"x": 1, "y": 2, "delay_after": float("inf")},
    ],
)
def test_click_action_validation_errors(kwargs):
    with pytest.raises(ValueError):
        models.ClickAction(**kwargs)


def test_keypress_and_delay_actions():
    kp = models.KeyPressAction(key="ctrl + shift + c", delay_after=0.2)
    assert kp.key == "ctrl+shift+c"
    assert kp.to_dict() == {"type": "keypress", "key": "ctrl+shift+c", "delay_after": 0.2}
    assert kp.format_label() == "Key Press: ctrl+shift+c wait=0.2s"

    delay = models.DelayAction(duration=2)
    assert delay.duration == 2.0
    assert delay.to_dict() == {"type": "delay", "duration": 2.0}
    assert delay.format_label() == "Delay: 2s"

    with pytest.raises(ValueError):
        models.KeyPressAction(key="ctrl+")
    with pytest.raises(ValueError):
        models.KeyPressAction(key="   ")
    with pytest.raises(ValueError):
        models.DelayAction(duration=0)
    with pytest.raises(ValueError):
        models.DelayAction(duration=True)


def test_action_converters_and_format_fallback():
    click = models.action_from_dict({"type": "click", "x": 5, "y": 6})
    assert isinstance(click, models.ClickAction)
    assert models.action_to_dict(click) == {
        "type": "click",
        "x": 5,
        "y": 6,
        "move_before_click": False,
    }
    assert models.format_action_label(click) == "Click: 5, 6"
    assert models.format_action_label({"type": "keypress", "key": "enter"}) == "Key Press: enter"
    assert models.format_action_label({"type": "mystery"}) == "Unknown action: mystery"
    assert models.format_action_label("bad") == "Unknown action: unknown"

    with pytest.raises(ValueError):
        models.action_from_dict({"type": "mystery"})


def test_preset_settings_and_settings_from_dict():
    default = models.PresetSettings()
    assert default.to_dict() == {
        "hours": "0",
        "mins": "0",
        "secs": "0",
        "milliseconds": "300",
        "max_loops": 0,
        "start_delay": 0.0,
        "jitter": 0.0,
    }

    parsed = models.settings_from_dict(
        {"milliseconds": "150", "max_loops": 4, "start_delay": 1.5, "jitter": 0.1}
    )
    assert parsed.milliseconds == "150"
    assert parsed.max_loops == 4
    assert parsed.start_delay == 1.5
    assert parsed.jitter == 0.1

    with pytest.raises(ValueError):
        models.settings_from_dict({"max_loops": -1})
    with pytest.raises(ValueError):
        models.settings_from_dict({"hours": "nan"})
    with pytest.raises(ValueError):
        models.settings_from_dict({"extra_field": 1})
