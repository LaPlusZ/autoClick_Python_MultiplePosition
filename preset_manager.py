from __future__ import annotations

from datetime import datetime
import json
import math
import os
from pathlib import Path
import shutil
import tempfile
from typing import Any

VALID_MOUSE_BUTTONS = ("left", "right", "middle")
VALID_SETTINGS_KEYS = (
    "hours",
    "mins",
    "secs",
    "milliseconds",
    "max_loops",
    "start_delay",
    "jitter",
)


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


def _is_finite_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _validate_optional_delay_after(action: dict[str, Any]) -> float | None:
    if "delay_after" not in action or action["delay_after"] is None:
        return None
    delay_after = action["delay_after"]
    if not _is_finite_number(delay_after) or delay_after < 0:
        raise ValueError("Action 'delay_after' must be None or a finite non-negative number.")
    return float(delay_after)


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

        button = action.get("button", "left")
        if not isinstance(button, str) or button not in VALID_MOUSE_BUTTONS:
            raise ValueError(f"Click action 'button' must be one of {VALID_MOUSE_BUTTONS}.")

        clicks = action.get("clicks", 1)
        if not _is_strict_int(clicks) or not (1 <= clicks <= 10):
            raise ValueError("Click action 'clicks' must be an integer between 1 and 10.")

        hold_duration_raw = action.get("hold_duration", 0.0)
        if not _is_finite_number(hold_duration_raw) or hold_duration_raw < 0:
            raise ValueError("Click action 'hold_duration' must be a finite non-negative number.")
        hold_duration = float(hold_duration_raw)

        delay_after = _validate_optional_delay_after(action)

        normalized: dict[str, Any] = {
            "type": "click",
            "x": x,
            "y": y,
            "move_before_click": move_before_click,
        }
        if button != "left":
            normalized["button"] = button
        if clicks != 1:
            normalized["clicks"] = clicks
        if hold_duration > 0:
            normalized["hold_duration"] = hold_duration
        if delay_after is not None:
            normalized["delay_after"] = delay_after
        return normalized

    if action_type == "keypress":
        key = action.get("key")
        if not isinstance(key, str) or not key.strip():
            raise ValueError("Keypress action 'key' must be a non-empty string.")
        if "+" in key:
            parts = [part.strip() for part in key.split("+")]
            if any(not part for part in parts):
                raise ValueError("Keypress combo must have non-empty key names around '+'.")
            normalized_key = "+".join(parts)
        else:
            normalized_key = key

        delay_after = _validate_optional_delay_after(action)
        normalized = {"type": "keypress", "key": normalized_key}
        if delay_after is not None:
            normalized["delay_after"] = delay_after
        return normalized

    if action_type == "delay":
        duration = action.get("duration")
        if not _is_finite_number(duration) or duration <= 0:
            raise ValueError("Delay action 'duration' must be a finite positive number.")
        return {"type": "delay", "duration": float(duration)}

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


def _atomic_write_json(target_path: str, payload: Any, prefix: str = ".presets_") -> None:
    parent_dir = os.path.dirname(os.path.abspath(target_path))
    os.makedirs(parent_dir, exist_ok=True)

    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=parent_dir,
            prefix=prefix,
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = tmp_file.name
            json.dump(payload, tmp_file, indent=4, ensure_ascii=False)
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


def save_presets(
    presets_data: dict[str, list[dict[str, Any]]],
    presets_file: str | os.PathLike[str] | None = None,
) -> None:
    """Validate and atomically save the presets dictionary to disk as UTF-8 JSON."""
    validated = _validate_presets_for_save(presets_data)
    target_path = PRESETS_FILE if presets_file is None else os.fspath(presets_file)
    _atomic_write_json(target_path, validated, prefix=".presets_")


def _validate_single_preset_settings(
    raw_settings: Any, *, strict: bool = True
) -> dict[str, Any]:
    if not isinstance(raw_settings, dict):
        raise ValueError("Preset settings must be a dictionary.")

    cleaned: dict[str, Any] = {}
    for key, value in raw_settings.items():
        if key in ("hours", "mins", "secs", "milliseconds"):
            valid_interval_field = False
            normalized_val: Any = value
            if not isinstance(value, bool):
                if isinstance(value, (int, float)):
                    if math.isfinite(value) and value >= 0:
                        valid_interval_field = True
                elif isinstance(value, str):
                    stripped = value.strip()
                    if stripped:
                        try:
                            parsed = float(stripped)
                        except ValueError:
                            parsed = math.nan
                        if math.isfinite(parsed) and parsed >= 0:
                            valid_interval_field = True
                            normalized_val = value
            if valid_interval_field:
                cleaned[key] = normalized_val
            elif strict:
                raise ValueError(f"Setting '{key}' must be a finite non-negative number or numeric string.")

        elif key == "max_loops":
            if _is_strict_int(value) and value >= 0:
                cleaned[key] = value
            elif strict:
                raise ValueError("Setting 'max_loops' must be a non-negative integer.")

        elif key in ("start_delay", "jitter"):
            if _is_finite_number(value) and value >= 0:
                cleaned[key] = float(value)
            elif strict:
                raise ValueError(f"Setting '{key}' must be a finite non-negative number.")

        elif strict:
            raise ValueError(f"Unsupported setting key: {key!r}")

    return cleaned


def get_settings_path(presets_file: str | os.PathLike[str] | None = None) -> str:
    """Return the path to the sibling preset_settings.json file."""
    target = PRESETS_FILE if presets_file is None else os.fspath(presets_file)
    return os.path.join(os.path.dirname(os.path.abspath(target)), "preset_settings.json")


def load_preset_settings(
    presets_file: str | os.PathLike[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Load and sanitize per-preset settings from the sibling preset_settings.json file."""
    settings_path = get_settings_path(presets_file)
    if not os.path.exists(settings_path):
        return {}
    try:
        with open(settings_path, "r", encoding="utf-8") as file:
            raw_data = json.load(file)
    except (OSError, json.JSONDecodeError):
        return {}

    if not isinstance(raw_data, dict):
        return {}

    sanitized: dict[str, dict[str, Any]] = {}
    for name, entry in raw_data.items():
        if not isinstance(name, str) or not name.strip() or not isinstance(entry, dict):
            continue
        sanitized[name] = _validate_single_preset_settings(entry, strict=False)
    return sanitized


def save_preset_settings(
    settings_data: dict[str, dict[str, Any]],
    presets_file: str | os.PathLike[str] | None = None,
) -> None:
    """Validate and atomically save per-preset settings to preset_settings.json."""
    if not isinstance(settings_data, dict):
        raise ValueError("Settings data must be a dictionary.")

    validated: dict[str, dict[str, Any]] = {}
    for name, entry in settings_data.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Preset name in settings must be a non-empty string.")
        validated[name] = _validate_single_preset_settings(entry, strict=True)

    settings_path = get_settings_path(presets_file)
    _atomic_write_json(settings_path, validated, prefix=".preset_settings_")


def export_preset(
    export_path: str | os.PathLike[str],
    name: str,
    actions: list[dict[str, Any]],
    settings: dict[str, Any] | None = None,
) -> None:
    """Validate and atomically export a single preset (with optional settings) to JSON."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Preset name must be a non-empty string.")
    if not isinstance(actions, list):
        raise ValueError("Actions must be a list.")

    validated_actions = [_validate_and_normalize_action(a) for a in actions]
    validated_settings = (
        None
        if settings is None
        else _validate_single_preset_settings(settings, strict=True)
    )
    payload = {
        "name": name,
        "actions": validated_actions,
        "settings": validated_settings,
    }
    _atomic_write_json(os.fspath(export_path), payload, prefix=".export_")


def import_preset(
    import_path: str | os.PathLike[str],
) -> tuple[str, list[dict[str, Any]], dict[str, Any] | None]:
    """Import and validate a single preset from an exported JSON file or plain action list."""
    target_path = os.fspath(import_path)
    with open(target_path, "r", encoding="utf-8") as file:
        try:
            raw = json.load(file)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON in '{target_path}': {exc}") from exc

    if isinstance(raw, list):
        stem = Path(target_path).stem.strip() or "imported"
        validated_actions = [_validate_and_normalize_action(a) for a in raw]
        return stem, validated_actions, None

    if isinstance(raw, dict):
        name = raw.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Imported preset 'name' must be a non-empty string.")
        actions = raw.get("actions")
        if not isinstance(actions, list):
            raise ValueError("Imported preset 'actions' must be a list.")
        validated_actions = [_validate_and_normalize_action(a) for a in actions]
        raw_settings = raw.get("settings")
        validated_settings = (
            None
            if raw_settings is None
            else _validate_single_preset_settings(raw_settings, strict=True)
        )
        return name, validated_actions, validated_settings

    raise ValueError("Imported preset must be a JSON object or a list of actions.")

