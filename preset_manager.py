from __future__ import annotations

from datetime import datetime
import json
import os
import shutil
import tempfile
from typing import Any


def get_default_presets_path() -> str:
    """Return the default OS-appropriate path for storing presets."""
    if os.name == "nt":
        appdata = os.environ.get("APPDATA", "").strip()
        if appdata:
            return os.path.join(appdata, "AutoClicker", "presets.json")
    return os.path.join(os.path.expanduser("~"), ".auto_clicker", "presets.json")


PRESETS_FILE = get_default_presets_path()
_last_load_warning: str | None = None


def get_last_load_warning() -> str | None:
    """Return any warning recorded during the most recent load_presets() call."""
    return _last_load_warning


def _set_warning(message: str) -> None:
    global _last_load_warning
    if _last_load_warning:
        _last_load_warning = f"{_last_load_warning} {message}"
    else:
        _last_load_warning = message


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_and_normalize_action(action: Any) -> dict[str, Any]:
    if not isinstance(action, dict):
        raise ValueError("Action must be a dict.")

    action_type = action.get("type")
    if action_type == "click":
        x = action.get("x")
        y = action.get("y")
        if not _is_strict_int(x) or not _is_strict_int(y):
            raise ValueError("Click action 'x' and 'y' must be integers (not bool).")

        if "move_before_click" in action:
            move_before_click = action["move_before_click"]
            if not isinstance(move_before_click, bool):
                raise ValueError("Click action 'move_before_click' must be a bool.")
        else:
            move_before_click = False

        return {
            "type": "click",
            "x": x,
            "y": y,
            "move_before_click": move_before_click,
        }

    if action_type == "keypress":
        key = action.get("key")
        if not isinstance(key, str) or not key.strip():
            raise ValueError("Keypress action 'key' must be a non-empty string.")
        return {"type": "keypress", "key": key}

    raise ValueError(f"Unsupported action type: {action_type!r}")


def _validate_presets_for_save(presets_data: Any) -> dict[str, list[dict[str, Any]]]:
    if not isinstance(presets_data, dict):
        raise ValueError("Presets data must be a dictionary.")

    validated: dict[str, list[dict[str, Any]]] = {}
    for name, actions in presets_data.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Preset name must be a non-empty string.")
        if not isinstance(actions, list):
            raise ValueError(f"Preset '{name}' must map to a list of actions.")
        validated[name] = [_validate_and_normalize_action(a) for a in actions]

    return validated


def _sanitize_action_list(actions: list[Any], context: str) -> tuple[list[dict[str, Any]], int]:
    valid_actions: list[dict[str, Any]] = []
    skipped = 0
    for item in actions:
        try:
            valid_actions.append(_validate_and_normalize_action(item))
        except ValueError:
            skipped += 1
    if skipped:
        _set_warning(f"Skipped {skipped} invalid action(s) in {context}.")
    return valid_actions, skipped


def _sanitize_presets_dict(raw_data: dict[Any, Any]) -> dict[str, list[dict[str, Any]]]:
    sanitized: dict[str, list[dict[str, Any]]] = {}
    skipped_presets = 0

    for name, actions in raw_data.items():
        if not isinstance(name, str) or not name.strip() or not isinstance(actions, list):
            skipped_presets += 1
            continue
        valid_actions, _ = _sanitize_action_list(actions, f"preset '{name}'")
        sanitized[name] = valid_actions

    if skipped_presets:
        _set_warning(f"Skipped {skipped_presets} invalid preset entry/entries.")

    return sanitized


def _backup_corrupt_file(path: str) -> str | None:
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = f"{path}.corrupt.{timestamp}.bak"
    try:
        shutil.copy2(path, backup_path)
        return backup_path
    except OSError:
        return None


def _load_presets_file(path: str) -> tuple[dict[str, list[dict[str, Any]]] | None, bool]:
    """Load and sanitize a presets JSON file. Returns (presets_or_none, had_fatal_error)."""
    try:
        with open(path, "r", encoding="utf-8") as file:
            raw_data = json.load(file)
    except (OSError, json.JSONDecodeError) as exc:
        backup_path = _backup_corrupt_file(path)
        backup_note = f" Backed up to '{backup_path}'." if backup_path else ""
        _set_warning(f"Failed to read presets file '{path}': {exc}.{backup_note}")
        return None, True

    if not isinstance(raw_data, dict):
        backup_path = _backup_corrupt_file(path)
        backup_note = f" Backed up to '{backup_path}'." if backup_path else ""
        _set_warning(
            f"Invalid presets structure in '{path}' (expected JSON object).{backup_note}"
        )
        return None, True

    return _sanitize_presets_dict(raw_data), False


def _migrate_from_cwd(target_path: str) -> dict[str, list[dict[str, Any]]] | None:
    local_presets = "presets.json"
    if os.path.exists(local_presets) and os.path.abspath(local_presets) != os.path.abspath(target_path):
        migrated, had_error = _load_presets_file(local_presets)
        if had_error:
            return {"default": []}
        result = migrated if migrated else {"default": []}
        try:
            save_presets(result, presets_file=target_path)
        except OSError as exc:
            _set_warning(f"Migrated presets from '{local_presets}' in memory, but failed to save to '{target_path}': {exc}")
        return result

    local_positions = "positions.json"
    if os.path.exists(local_positions) and os.path.abspath(local_positions) != os.path.abspath(target_path):
        try:
            with open(local_positions, "r", encoding="utf-8") as file:
                old_positions = json.load(file)
        except (OSError, json.JSONDecodeError) as exc:
            backup_path = _backup_corrupt_file(local_positions)
            backup_note = f" Backed up to '{backup_path}'." if backup_path else ""
            _set_warning(f"Failed to migrate '{local_positions}': {exc}.{backup_note}")
            return {"default": []}

        if not isinstance(old_positions, list):
            backup_path = _backup_corrupt_file(local_positions)
            backup_note = f" Backed up to '{backup_path}'." if backup_path else ""
            _set_warning(
                f"Invalid legacy positions structure in '{local_positions}' (expected JSON array).{backup_note}"
            )
            return {"default": []}

        valid_actions, _ = _sanitize_action_list(old_positions, f"'{local_positions}'")
        presets = {"default": valid_actions}
        save_presets(presets, presets_file=target_path)
        try:
            os.remove(local_positions)
        except OSError as exc:
            _set_warning(f"Migrated '{local_positions}' to '{target_path}', but could not remove old file: {exc}")
        return presets

    return None


def load_presets(presets_file: str | os.PathLike[str] | None = None) -> dict[str, list[dict[str, Any]]]:
    """Load all presets from JSON, handling migration, corruption backups, and validation."""
    global _last_load_warning
    _last_load_warning = None

    target_path = PRESETS_FILE if presets_file is None else os.fspath(presets_file)

    if os.path.exists(target_path):
        loaded, had_error = _load_presets_file(target_path)
        if had_error or not loaded:
            return {"default": []}
        return loaded

    if presets_file is None:
        migrated = _migrate_from_cwd(target_path)
        if migrated is not None:
            return migrated if migrated else {"default": []}

    return {"default": []}


def save_presets(
    presets_data: dict[str, list[dict[str, Any]]],
    presets_file: str | os.PathLike[str] | None = None,
) -> None:
    """Validate and atomically save the presets dictionary to disk as UTF-8 JSON."""
    validated = _validate_presets_for_save(presets_data)
    target_path = PRESETS_FILE if presets_file is None else os.fspath(presets_file)
    parent_dir = os.path.dirname(os.path.abspath(target_path))
    os.makedirs(parent_dir, exist_ok=True)

    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=parent_dir,
            prefix=".presets_",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = tmp_file.name
            json.dump(validated, tmp_file, indent=4, ensure_ascii=False)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.replace(tmp_path, target_path)
    except BaseException:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise
