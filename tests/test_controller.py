import pytest

import controller
from preset_manager import PresetStore


def test_controller_has_no_tkinter_dependency():
    assert "tkinter" not in controller.__dict__


def test_parse_interval():
    assert controller.parse_interval("0", "0", "0", "300") == pytest.approx(0.3)
    assert controller.parse_interval("1", "2", "3", "500") == pytest.approx(3723.5)
    assert controller.parse_interval("0", "0", "0", "0") == 0.0

    for bad in ("-1", "nan", "inf", "-inf", "abc", ""):
        assert controller.parse_interval("0", "0", "0", bad) is None
    assert controller.parse_interval("-0.1", "0", "0", "0") is None


def test_parse_playback_options():
    assert controller.parse_playback_options("0", "0", "0") == (0, 0.0, 0.0)
    assert controller.parse_playback_options(" 5 ", " 1.5 ", " 0.25 ") == (5, 1.5, 0.25)

    for args in (
        ("-1", "0", "0"),
        ("1.5", "0", "0"),
        ("abc", "0", "0"),
        ("1", "-0.1", "0"),
        ("1", "nan", "0"),
        ("1", "0", "-0.1"),
        ("1", "0", "inf"),
        ("1", "0", "bad"),
    ):
        assert controller.parse_playback_options(*args) is None


def test_validate_keypress_name():
    valid = ["a", "ctrl", "shift", "enter"]
    assert controller.validate_keypress_name("  ENTER ", valid) == ("enter", None)
    assert controller.validate_keypress_name(" CTRL + Shift + a ", valid) == (
        "ctrl+shift+a",
        None,
    )
    assert controller.validate_keypress_name("   ", valid)[0] is None
    assert controller.validate_keypress_name("ctrl+", valid)[0] is None
    assert controller.validate_keypress_name("ctrl+unknown", valid)[0] is None
    assert controller.validate_keypress_name("anything", None) == ("anything", None)


def test_parse_optional_delay_and_validate_hotkey_pair():
    assert controller.parse_optional_delay("   ") == (None, None)
    assert controller.parse_optional_delay("0") == (0.0, None)
    assert controller.parse_optional_delay("1.25") == (1.25, None)
    assert controller.parse_optional_delay("-1")[0] is None
    assert controller.parse_optional_delay("nan")[0] is None
    assert controller.parse_optional_delay("abc")[0] is None

    assert controller.validate_hotkey_pair(" F6 ", " F8 ") == (("F6", "F8"), None)
    assert controller.validate_hotkey_pair("", "F8")[0] is None
    assert controller.validate_hotkey_pair("F6", "  ")[0] is None
    assert controller.validate_hotkey_pair("f6", "F6")[0] is None


def test_action_list_helpers():
    actions = [{"id": 1}, {"id": 2}, {"id": 3}]
    assert controller.move_action_up(actions, 0) is None
    assert controller.move_action_up(actions, 1) == 0
    assert [a["id"] for a in actions] == [2, 1, 3]

    assert controller.move_action_down(actions, 2) is None
    assert controller.move_action_down(actions, 0) == 1
    assert [a["id"] for a in actions] == [1, 2, 3]

    assert controller.duplicate_action(actions, 5) is None
    assert controller.duplicate_action(actions, 1) == 2
    assert [a["id"] for a in actions] == [1, 2, 2, 3]
    actions[2]["id"] = 99
    assert actions[1]["id"] == 2


def test_collect_settings_dict():
    settings = controller.collect_settings_dict("0", "1", "2", "500", "3", "0.5", "0.1")
    assert settings == {
        "hours": "0",
        "mins": "1",
        "secs": "2",
        "milliseconds": "500",
        "max_loops": 3,
        "start_delay": 0.5,
        "jitter": 0.1,
    }
    with pytest.raises(ValueError):
        controller.collect_settings_dict("-1", "0", "0", "300", "0", "0", "0")
    with pytest.raises(ValueError):
        controller.collect_settings_dict("0", "0", "0", "300", "-1", "0", "0")


def test_auto_clicker_controller_lifecycle_with_preset_store(tmp_path):
    store = PresetStore(tmp_path / "presets.json")
    store.save_presets(
        {
            "zeta": [{"type": "keypress", "key": "a"}],
            "alpha": [{"type": "click", "x": 10, "y": 20, "move_before_click": False}],
        }
    )
    store.save_preset_settings({"alpha": {"milliseconds": "250", "max_loops": 2}})

    ctrl = controller.AutoClickerController(store=store)
    first, warning = ctrl.load_all()
    assert first == "alpha"
    assert warning is None
    assert ctrl.current_preset == "alpha"
    assert ctrl.dirty is False

    # Mutating active actions doesn't mutate stored preset until save_current
    ctrl.actions[0]["x"] = 77
    assert ctrl.presets["alpha"][0]["x"] == 10
    ctrl.save_current(settings={"milliseconds": "150", "max_loops": 4})
    assert ctrl.presets["alpha"][0]["x"] == 77
    assert ctrl.preset_settings["alpha"]["max_loops"] == 4

    assert ctrl.select_preset("missing") is False
    assert ctrl.select_preset("zeta") is True
    assert ctrl.current_preset == "zeta"

    created = ctrl.save_as("  gamma  ", settings={"milliseconds": "100"})
    assert created == "gamma"
    assert ctrl.current_preset == "gamma"

    # Delete presets down to empty -> restores 'default'
    assert ctrl.delete_current() == "alpha"
    assert ctrl.delete_current() == "zeta"
    assert ctrl.delete_current() == "default"
    assert ctrl.presets == {"default": []}

    # Export & import via controller
    export_file = tmp_path / "exported.json"
    ctrl.actions = [{"type": "delay", "duration": 0.75}]
    ctrl.export_preset(export_file, "exported", settings={"max_loops": 5})

    imp_name, imp_actions, imp_settings = ctrl.import_preset(export_file)
    assert imp_name == "exported"
    ctrl.apply_imported_preset(imp_name, imp_actions, imp_settings)
    assert ctrl.current_preset == "exported"
    assert ctrl.actions == [{"type": "delay", "duration": 0.75}]
    assert ctrl.preset_settings["exported"] == {"max_loops": 5}
