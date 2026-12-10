import json
import os
from pathlib import Path

import pytest

import preset_manager


def test_get_default_presets_path_windows_and_fallback(monkeypatch):
    monkeypatch.setattr(preset_manager.os, "name", "nt")
    monkeypatch.setenv("APPDATA", r"C:\Users\Alice\AppData\Roaming")
    win_path = preset_manager.get_default_presets_path()
    assert win_path == os.path.join(r"C:\Users\Alice\AppData\Roaming", "AutoClicker", "presets.json")

    monkeypatch.setenv("APPDATA", "   ")
    fallback_win = preset_manager.get_default_presets_path()
    assert fallback_win == os.path.join(os.path.expanduser("~"), ".auto_clicker", "presets.json")

    monkeypatch.setattr(preset_manager.os, "name", "posix")
    posix_path = preset_manager.get_default_presets_path()
    assert posix_path == os.path.join(os.path.expanduser("~"), ".auto_clicker", "presets.json")


def test_atomic_utf8_round_trip_and_warning_cleared(tmp_path):
    target = tmp_path / "nested" / "presets.json"
    data = {
        "ゲーム": [
            {"type": "click", "x": -250, "y": 400, "move_before_click": True},
            {"type": "keypress", "key": "enter"},
        ]
    }
    preset_manager.save_presets(data, presets_file=target)
    assert target.exists()

    loaded = preset_manager.load_presets(presets_file=target)
    assert loaded == data
    assert preset_manager.get_last_load_warning() is None
    assert "ゲーム" in target.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "bad_payload",
    [
        [],
        "not a dict",
        {"": []},
        {"   ": []},
        {"default": "not a list"},
        {"default": ["not a dict"]},
        {"default": [{"type": "unknown"}]},
        {"default": [{"type": "click", "x": True, "y": 10, "move_before_click": False}]},
        {"default": [{"type": "click", "x": 10, "y": False, "move_before_click": False}]},
        {"default": [{"type": "click", "x": 10.5, "y": 20, "move_before_click": False}]},
        {"default": [{"type": "click", "x": 10, "y": 20, "move_before_click": "yes"}]},
        {"default": [{"type": "keypress", "key": ""}]},
        {"default": [{"type": "keypress", "key": "   "}]},
        {"default": [{"type": "keypress", "key": 123}]},
    ],
)
def test_save_presets_rejects_invalid_schema(tmp_path, bad_payload):
    target = tmp_path / "presets.json"
    with pytest.raises(ValueError):
        preset_manager.save_presets(bad_payload, presets_file=target)
    assert not target.exists()


def test_save_normalizes_missing_move_before_click(tmp_path):
    target = tmp_path / "presets.json"
    preset_manager.save_presets(
        {"default": [{"type": "click", "x": 10, "y": 20}]},
        presets_file=target,
    )
    loaded = preset_manager.load_presets(presets_file=target)
    assert loaded == {"default": [{"type": "click", "x": 10, "y": 20, "move_before_click": False}]}


def test_load_sanitizes_partial_invalid_entries_and_sets_warning(tmp_path):
    target = tmp_path / "presets.json"
    raw = {
        "": [{"type": "keypress", "key": "a"}],
        "bad_type": "not_a_list",
        "good": [
            {"type": "click", "x": 5, "y": 6, "move_before_click": True},
            {"type": "click", "x": True, "y": 6},
            {"type": "keypress", "key": "  "},
            {"type": "keypress", "key": "space"},
        ],
    }
    target.write_text(json.dumps(raw), encoding="utf-8")

    loaded = preset_manager.load_presets(presets_file=target)
    assert loaded == {
        "good": [
            {"type": "click", "x": 5, "y": 6, "move_before_click": True},
            {"type": "keypress", "key": "space"},
        ]
    }
    warning = preset_manager.get_last_load_warning()
    assert warning is not None
    assert "Skipped" in warning


@pytest.mark.parametrize("raw_text", ["{corrupt json", "[1, 2, 3]"])
def test_corrupt_or_invalid_top_level_json_creates_backup_and_warns(tmp_path, raw_text):
    target = tmp_path / "presets.json"
    target.write_text(raw_text, encoding="utf-8")

    loaded = preset_manager.load_presets(presets_file=target)
    assert loaded == {"default": []}
    warning = preset_manager.get_last_load_warning()
    assert warning is not None

    backups = list(tmp_path.glob("presets.json.corrupt.*.bak"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == raw_text

    # Warning is reset on next clean load.
    clean = tmp_path / "clean.json"
    preset_manager.save_presets({"default": []}, presets_file=clean)
    preset_manager.load_presets(presets_file=clean)
    assert preset_manager.get_last_load_warning() is None


def test_migration_from_cwd_presets_json_keeps_local_file(tmp_path, monkeypatch):
    cwd_dir = tmp_path / "cwd"
    cwd_dir.mkdir()
    local_presets = cwd_dir / "presets.json"
    payload = {"migrated": [{"type": "keypress", "key": "a"}]}
    local_presets.write_text(json.dumps(payload), encoding="utf-8")

    target = tmp_path / "appdata" / "presets.json"
    monkeypatch.chdir(cwd_dir)
    monkeypatch.setattr(preset_manager, "PRESETS_FILE", str(target))

    loaded = preset_manager.load_presets()
    assert loaded == payload
    assert target.exists()
    assert local_presets.exists()


def test_migration_from_cwd_positions_json_removes_old_file_after_save(tmp_path, monkeypatch):
    cwd_dir = tmp_path / "cwd"
    cwd_dir.mkdir()
    local_positions = cwd_dir / "positions.json"
    local_positions.write_text(
        json.dumps([{"type": "click", "x": 100, "y": 200, "move_before_click": False}]),
        encoding="utf-8",
    )

    target = tmp_path / "appdata" / "presets.json"
    monkeypatch.chdir(cwd_dir)
    monkeypatch.setattr(preset_manager, "PRESETS_FILE", str(target))

    loaded = preset_manager.load_presets()
    assert loaded == {"default": [{"type": "click", "x": 100, "y": 200, "move_before_click": False}]}
    assert target.exists()
    assert not local_positions.exists()


@pytest.mark.parametrize("bad_positions", ["{bad", '{"not": "a list"}'])
def test_corrupt_positions_json_backs_up_and_warns(tmp_path, monkeypatch, bad_positions):
    cwd_dir = tmp_path / "cwd"
    cwd_dir.mkdir()
    local_positions = cwd_dir / "positions.json"
    local_positions.write_text(bad_positions, encoding="utf-8")

    target = tmp_path / "appdata" / "presets.json"
    monkeypatch.chdir(cwd_dir)
    monkeypatch.setattr(preset_manager, "PRESETS_FILE", str(target))

    loaded = preset_manager.load_presets()
    assert loaded == {"default": []}
    assert preset_manager.get_last_load_warning() is not None
    assert local_positions.exists()
    backups = list(cwd_dir.glob("positions.json.corrupt.*.bak"))
    assert len(backups) == 1


def test_positions_migration_does_not_delete_if_save_fails(tmp_path, monkeypatch):
    cwd_dir = tmp_path / "cwd"
    cwd_dir.mkdir()
    local_positions = cwd_dir / "positions.json"
    local_positions.write_text(json.dumps([{"type": "keypress", "key": "a"}]), encoding="utf-8")

    target = tmp_path / "appdata" / "presets.json"
    monkeypatch.chdir(cwd_dir)
    monkeypatch.setattr(preset_manager, "PRESETS_FILE", str(target))

    def fail_save(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(preset_manager, "save_presets", fail_save)

    with pytest.raises(OSError, match="disk full"):
        preset_manager.load_presets()
    assert local_positions.exists()


def test_save_write_error_cleans_temp_file_and_preserves_existing(tmp_path, monkeypatch):
    target = tmp_path / "presets.json"
    original = {"default": [{"type": "keypress", "key": "a"}]}
    preset_manager.save_presets(original, presets_file=target)

    def fail_replace(src, dst):
        raise OSError("replace failed")

    monkeypatch.setattr(preset_manager.os, "replace", fail_replace)

    with pytest.raises(OSError, match="replace failed"):
        preset_manager.save_presets({"default": []}, presets_file=target)

    assert json.loads(target.read_text(encoding="utf-8")) == original
    leftover_tmps = list(Path(tmp_path).glob(".presets_*.tmp"))
    assert leftover_tmps == []


def test_extended_click_keypress_and_delay_actions_round_trip(tmp_path):
    target = tmp_path / "presets.json"
    data = {
        "extended": [
            # Default optional values should be omitted on normalization
            {
                "type": "click",
                "x": 10,
                "y": 20,
                "move_before_click": False,
                "button": "left",
                "clicks": 1,
                "hold_duration": 0.0,
                "delay_after": None,
            },
            # Non-default optional values should be preserved
            {
                "type": "click",
                "x": 30,
                "y": 40,
                "move_before_click": True,
                "button": "right",
                "clicks": 2,
                "hold_duration": 0.25,
                "delay_after": 0.5,
            },
            {"type": "keypress", "key": "ctrl + shift + s", "delay_after": 0.1},
            {"type": "delay", "duration": 2},
        ]
    }
    preset_manager.save_presets(data, presets_file=target)
    loaded = preset_manager.load_presets(presets_file=target)
    assert loaded == {
        "extended": [
            {"type": "click", "x": 10, "y": 20, "move_before_click": False},
            {
                "type": "click",
                "x": 30,
                "y": 40,
                "move_before_click": True,
                "button": "right",
                "clicks": 2,
                "hold_duration": 0.25,
                "delay_after": 0.5,
            },
            {"type": "keypress", "key": "ctrl+shift+s", "delay_after": 0.1},
            {"type": "delay", "duration": 2.0},
        ]
    }


@pytest.mark.parametrize(
    "bad_action",
    [
        {"type": "click", "x": 1, "y": 2, "button": "side"},
        {"type": "click", "x": 1, "y": 2, "clicks": 0},
        {"type": "click", "x": 1, "y": 2, "clicks": 11},
        {"type": "click", "x": 1, "y": 2, "clicks": True},
        {"type": "click", "x": 1, "y": 2, "clicks": 1.5},
        {"type": "click", "x": 1, "y": 2, "hold_duration": -0.1},
        {"type": "click", "x": 1, "y": 2, "hold_duration": True},
        {"type": "click", "x": 1, "y": 2, "hold_duration": float("nan")},
        {"type": "click", "x": 1, "y": 2, "delay_after": -1},
        {"type": "click", "x": 1, "y": 2, "delay_after": float("inf")},
        {"type": "keypress", "key": "ctrl+"},
        {"type": "keypress", "key": "+c"},
        {"type": "keypress", "key": "ctrl++c"},
        {"type": "keypress", "key": "a", "delay_after": -0.5},
        {"type": "delay", "duration": 0},
        {"type": "delay", "duration": -1},
        {"type": "delay", "duration": True},
        {"type": "delay", "duration": float("nan")},
        {"type": "delay", "duration": float("inf")},
    ],
)
def test_save_presets_rejects_invalid_extended_actions(tmp_path, bad_action):
    target = tmp_path / "presets.json"
    with pytest.raises(ValueError):
        preset_manager.save_presets({"default": [bad_action]}, presets_file=target)


def test_preset_settings_persistence_and_sanitization(tmp_path, monkeypatch):
    presets_path = tmp_path / "app" / "presets.json"
    monkeypatch.setattr(preset_manager, "PRESETS_FILE", str(presets_path))

    assert preset_manager.get_settings_path() == os.path.join(
        str(tmp_path / "app"), "preset_settings.json"
    )
    assert preset_manager.load_preset_settings() == {}

    settings = {
        "default": {
            "hours": "0",
            "mins": "1",
            "secs": "2",
            "milliseconds": "500",
            "max_loops": 5,
            "start_delay": 1.5,
            "jitter": 0.05,
        }
    }
    preset_manager.save_preset_settings(settings)
    assert preset_manager.load_preset_settings() == settings

    # Corrupt settings JSON returns {} safely
    settings_file = Path(preset_manager.get_settings_path())
    settings_file.write_text("{bad json", encoding="utf-8")
    assert preset_manager.load_preset_settings() == {}

    # Partially invalid fields are sanitized on load
    settings_file.write_text(
        json.dumps(
            {
                "": {"max_loops": 1},
                "bad": "not_a_dict",
                "good": {
                    "hours": "-1",
                    "mins": "2",
                    "milliseconds": "nan",
                    "max_loops": True,
                    "start_delay": -5,
                    "jitter": 0.2,
                },
            }
        ),
        encoding="utf-8",
    )
    assert preset_manager.load_preset_settings() == {
        "good": {"mins": "2", "jitter": 0.2}
    }

    with pytest.raises(ValueError):
        preset_manager.save_preset_settings({"default": {"max_loops": -1}})
    with pytest.raises(ValueError):
        preset_manager.save_preset_settings({"default": {"hours": "nan"}})
    with pytest.raises(ValueError):
        preset_manager.save_preset_settings({"default": {"unknown_key": 1}})


def test_export_and_import_preset_round_trip_and_plain_list(tmp_path):
    export_file = tmp_path / "my_preset.json"
    actions = [
        {"type": "click", "x": 10, "y": 20, "move_before_click": True, "button": "middle"},
        {"type": "delay", "duration": 0.5},
    ]
    settings = {"milliseconds": "250", "max_loops": 3}

    preset_manager.export_preset(export_file, "combat", actions, settings=settings)
    name, loaded_actions, loaded_settings = preset_manager.import_preset(export_file)
    assert name == "combat"
    assert loaded_actions == actions
    assert loaded_settings == settings

    # Plain action list fallback uses filename stem
    plain_file = tmp_path / "plain_macro.json"
    plain_file.write_text(json.dumps([{"type": "keypress", "key": "f8"}]), encoding="utf-8")
    p_name, p_actions, p_settings = preset_manager.import_preset(plain_file)
    assert p_name == "plain_macro"
    assert p_actions == [{"type": "keypress", "key": "f8"}]
    assert p_settings is None

    # Invalid JSON / schema raises ValueError; missing file raises OSError
    bad_file = tmp_path / "bad.json"
    bad_file.write_text("{not valid", encoding="utf-8")
    with pytest.raises(ValueError):
        preset_manager.import_preset(bad_file)

    with pytest.raises(OSError):
        preset_manager.import_preset(tmp_path / "does_not_exist.json")


def test_preset_store_isolation_and_full_lifecycle(tmp_path):
    store_a = preset_manager.PresetStore(tmp_path / "dir_a" / "presets.json")
    store_b = preset_manager.PresetStore(tmp_path / "dir_b" / "presets.json")

    assert store_a.settings_path.endswith(os.path.join("dir_a", "preset_settings.json"))
    assert store_b.settings_path.endswith(os.path.join("dir_b", "preset_settings.json"))

    store_a.save_presets({"alpha": [{"type": "keypress", "key": "enter"}]})
    store_a.save_preset_settings({"alpha": {"milliseconds": "200", "max_loops": 2}})

    assert store_a.load_presets() == {"alpha": [{"type": "keypress", "key": "enter"}]}
    assert store_a.last_load_warning is None
    assert store_a.load_preset_settings() == {"alpha": {"milliseconds": "200", "max_loops": 2}}

    # store_b remains completely isolated
    assert store_b.load_presets() == {"default": []}
    assert store_b.load_preset_settings() == {}

    # Corrupt store_b file records warning on store_b only
    Path(store_b.presets_path).parent.mkdir(parents=True, exist_ok=True)
    Path(store_b.presets_path).write_text("{corrupt", encoding="utf-8")
    assert store_b.load_presets() == {"default": []}
    assert store_b.last_load_warning is not None
    assert store_a.last_load_warning is None

    # Export / import via store_a
    export_file = tmp_path / "exported.json"
    store_a.export_preset(
        export_file,
        "alpha",
        [{"type": "delay", "duration": 0.5}],
        settings={"max_loops": 3},
    )
    name, actions, settings = store_a.import_preset(export_file)
    assert name == "alpha"
    assert actions == [{"type": "delay", "duration": 0.5}]
    assert settings == {"max_loops": 3}


