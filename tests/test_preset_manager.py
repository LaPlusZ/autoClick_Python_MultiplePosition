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
