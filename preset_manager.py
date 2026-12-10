from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import tempfile
from typing import Any, Callable

from models import (
    VALID_MOUSE_BUTTONS,
    VALID_SETTINGS_KEYS,
    action_from_dict,
    validate_settings_dict,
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


def _validate_and_normalize_action(action: Any) -> dict[str, Any]:
    return action_from_dict(action).to_dict()


def _validate_presets_for_save(presets_data: Any) -> dict[str, list[dict[str, Any]]]:
    if not isinstance(presets_data, dict):
        raise ValueError("Presets data must be a dictionary.")

    validated: dict[str, list[dict[str, Any]]] = {}
    for name, actions in presets_data.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Preset name must be a non-empty string.")
        if not isinstance(actions, list):
            raise ValueError(f"Preset '{name}' must map to a list of actions.")
        validated[name] = [action_from_dict(a).to_dict() for a in actions]

    return validated


def _backup_corrupt_file(path: str) -> str | None:
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = f"{path}.corrupt.{timestamp}.bak"
    try:
        shutil.copy2(path, backup_path)
        return backup_path
    except OSError:
        return None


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


class PresetStore:
    """Injectable persistence manager for presets, settings, and import/export."""

    def __init__(self, presets_file: str | os.PathLike[str] | None = None) -> None:
        self._explicit_path: str | None = (
            None if presets_file is None else os.fspath(presets_file)
        )
        self.last_load_warning: str | None = None

    @property
    def presets_path(self) -> str:
        return PRESETS_FILE if self._explicit_path is None else self._explicit_path

    @property
    def settings_path(self) -> str:
        return os.path.join(
            os.path.dirname(os.path.abspath(self.presets_path)),
            "preset_settings.json",
        )

    def _append_warning(self, message: str) -> None:
        if self.last_load_warning:
            self.last_load_warning = f"{self.last_load_warning} {message}"
        else:
            self.last_load_warning = message

    def _sanitize_action_list(
        self, actions: list[Any], context: str
    ) -> tuple[list[dict[str, Any]], int]:
        valid_actions: list[dict[str, Any]] = []
        skipped = 0
        for item in actions:
            try:
                valid_actions.append(action_from_dict(item).to_dict())
            except ValueError:
                skipped += 1
        if skipped:
            self._append_warning(f"Skipped {skipped} invalid action(s) in {context}.")
        return valid_actions, skipped

    def _sanitize_presets_dict(
        self, raw_data: dict[Any, Any]
    ) -> dict[str, list[dict[str, Any]]]:
        sanitized: dict[str, list[dict[str, Any]]] = {}
        skipped_presets = 0

        for name, actions in raw_data.items():
            if (
                not isinstance(name, str)
                or not name.strip()
                or not isinstance(actions, list)
            ):
                skipped_presets += 1
                continue
            valid_actions, _ = self._sanitize_action_list(actions, f"preset '{name}'")
            sanitized[name] = valid_actions

        if skipped_presets:
            self._append_warning(
                f"Skipped {skipped_presets} invalid preset entry/entries."
            )

        return sanitized

    def _load_presets_file(
        self, path: str
    ) -> tuple[dict[str, list[dict[str, Any]]] | None, bool]:
        try:
            with open(path, "r", encoding="utf-8") as file:
                raw_data = json.load(file)
        except (OSError, json.JSONDecodeError) as exc:
            backup_path = _backup_corrupt_file(path)
            backup_note = f" Backed up to '{backup_path}'." if backup_path else ""
            self._append_warning(
                f"Failed to read presets file '{path}': {exc}.{backup_note}"
            )
            return None, True

        if not isinstance(raw_data, dict):
            backup_path = _backup_corrupt_file(path)
            backup_note = f" Backed up to '{backup_path}'." if backup_path else ""
            self._append_warning(
                f"Invalid presets structure in '{path}' (expected JSON object).{backup_note}"
            )
            return None, True

        return self._sanitize_presets_dict(raw_data), False

    def _migrate_from_cwd(
        self,
        target_path: str,
        save_fn: Callable[[dict[str, list[dict[str, Any]]], str], None] | None = None,
    ) -> dict[str, list[dict[str, Any]]] | None:
        save_target = save_fn or (
            lambda data, path: save_presets(data, presets_file=path)
            if self._explicit_path is None
            else self.save_presets(data)
        )

        local_presets = "presets.json"
        if (
            os.path.exists(local_presets)
            and os.path.abspath(local_presets) != os.path.abspath(target_path)
        ):
            migrated, had_error = self._load_presets_file(local_presets)
            if had_error:
                return {"default": []}
            result = migrated if migrated else {"default": []}
            try:
                save_target(result, target_path)
            except OSError as exc:
                self._append_warning(
                    f"Migrated presets from '{local_presets}' in memory, "
                    f"but failed to save to '{target_path}': {exc}"
                )
            return result

        local_positions = "positions.json"
        if (
            os.path.exists(local_positions)
            and os.path.abspath(local_positions) != os.path.abspath(target_path)
        ):
            try:
                with open(local_positions, "r", encoding="utf-8") as file:
                    old_positions = json.load(file)
            except (OSError, json.JSONDecodeError) as exc:
                backup_path = _backup_corrupt_file(local_positions)
                backup_note = f" Backed up to '{backup_path}'." if backup_path else ""
                self._append_warning(
                    f"Failed to migrate '{local_positions}': {exc}.{backup_note}"
                )
                return {"default": []}

            if not isinstance(old_positions, list):
                backup_path = _backup_corrupt_file(local_positions)
                backup_note = f" Backed up to '{backup_path}'." if backup_path else ""
                self._append_warning(
                    f"Invalid legacy positions structure in '{local_positions}' "
                    f"(expected JSON array).{backup_note}"
                )
                return {"default": []}

            valid_actions, _ = self._sanitize_action_list(
                old_positions, f"'{local_positions}'"
            )
            presets = {"default": valid_actions}
            save_target(presets, target_path)
            try:
                os.remove(local_positions)
            except OSError as exc:
                self._append_warning(
                    f"Migrated '{local_positions}' to '{target_path}', "
                    f"but could not remove old file: {exc}"
                )
            return presets

        return None

    def load_presets(self) -> dict[str, list[dict[str, Any]]]:
        """Load all presets from JSON, handling migration, backups, and validation."""
        self.last_load_warning = None
        target_path = self.presets_path

        if os.path.exists(target_path):
            loaded, had_error = self._load_presets_file(target_path)
            if had_error or not loaded:
                return {"default": []}
            return loaded

        if self._explicit_path is None:
            migrated = self._migrate_from_cwd(target_path)
            if migrated is not None:
                return migrated if migrated else {"default": []}

        return {"default": []}

    def save_presets(self, presets_data: dict[str, list[dict[str, Any]]]) -> None:
        """Validate and atomically save the presets dictionary to disk as UTF-8 JSON."""
        validated = _validate_presets_for_save(presets_data)
        _atomic_write_json(self.presets_path, validated, prefix=".presets_")

    def load_preset_settings(self) -> dict[str, dict[str, Any]]:
        """Load and sanitize per-preset settings from the sibling preset_settings.json."""
        settings_path = self.settings_path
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
            sanitized[name] = validate_settings_dict(entry, strict=False)
        return sanitized

    def save_preset_settings(self, settings_data: dict[str, dict[str, Any]]) -> None:
        """Validate and atomically save per-preset settings to preset_settings.json."""
        if not isinstance(settings_data, dict):
            raise ValueError("Settings data must be a dictionary.")

        validated: dict[str, dict[str, Any]] = {}
        for name, entry in settings_data.items():
            if not isinstance(name, str) or not name.strip():
                raise ValueError("Preset name in settings must be a non-empty string.")
            validated[name] = validate_settings_dict(entry, strict=True)

        _atomic_write_json(self.settings_path, validated, prefix=".preset_settings_")

    def export_preset(
        self,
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

        validated_actions = [action_from_dict(a).to_dict() for a in actions]
        validated_settings = (
            None if settings is None else validate_settings_dict(settings, strict=True)
        )
        payload = {
            "name": name,
            "actions": validated_actions,
            "settings": validated_settings,
        }
        _atomic_write_json(os.fspath(export_path), payload, prefix=".export_")

    def import_preset(
        self, import_path: str | os.PathLike[str]
    ) -> tuple[str, list[dict[str, Any]], dict[str, Any] | None]:
        """Import and validate a single preset from an exported JSON or plain action list."""
        target_path = os.fspath(import_path)
        with open(target_path, "r", encoding="utf-8") as file:
            try:
                raw = json.load(file)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSON in '{target_path}': {exc}") from exc

        if isinstance(raw, list):
            stem = Path(target_path).stem.strip() or "imported"
            validated_actions = [action_from_dict(a).to_dict() for a in raw]
            return stem, validated_actions, None

        if isinstance(raw, dict):
            name = raw.get("name")
            if not isinstance(name, str) or not name.strip():
                raise ValueError("Imported preset 'name' must be a non-empty string.")
            actions = raw.get("actions")
            if not isinstance(actions, list):
                raise ValueError("Imported preset 'actions' must be a list.")
            validated_actions = [action_from_dict(a).to_dict() for a in actions]
            raw_settings = raw.get("settings")
            validated_settings = (
                None
                if raw_settings is None
                else validate_settings_dict(raw_settings, strict=True)
            )
            return name, validated_actions, validated_settings

        raise ValueError("Imported preset must be a JSON object or a list of actions.")


def get_settings_path(presets_file: str | os.PathLike[str] | None = None) -> str:
    """Return the path to the sibling preset_settings.json file."""
    return PresetStore(presets_file).settings_path


def load_presets(
    presets_file: str | os.PathLike[str] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Load all presets from JSON, handling migration, corruption backups, and validation."""
    global _last_load_warning
    store = PresetStore(presets_file)
    try:
        return store.load_presets()
    finally:
        _last_load_warning = store.last_load_warning


def save_presets(
    presets_data: dict[str, list[dict[str, Any]]],
    presets_file: str | os.PathLike[str] | None = None,
) -> None:
    """Validate and atomically save the presets dictionary to disk as UTF-8 JSON."""
    PresetStore(presets_file).save_presets(presets_data)


def load_preset_settings(
    presets_file: str | os.PathLike[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Load and sanitize per-preset settings from the sibling preset_settings.json file."""
    return PresetStore(presets_file).load_preset_settings()


def save_preset_settings(
    settings_data: dict[str, dict[str, Any]],
    presets_file: str | os.PathLike[str] | None = None,
) -> None:
    """Validate and atomically save per-preset settings to preset_settings.json."""
    PresetStore(presets_file).save_preset_settings(settings_data)


def export_preset(
    export_path: str | os.PathLike[str],
    name: str,
    actions: list[dict[str, Any]],
    settings: dict[str, Any] | None = None,
) -> None:
    """Validate and atomically export a single preset (with optional settings) to JSON."""
    PresetStore().export_preset(export_path, name, actions, settings=settings)


def import_preset(
    import_path: str | os.PathLike[str],
) -> tuple[str, list[dict[str, Any]], dict[str, Any] | None]:
    """Import and validate a single preset from an exported JSON file or plain action list."""
    return PresetStore().import_preset(import_path)


__all__ = [
    "PRESETS_FILE",
    "PresetStore",
    "VALID_MOUSE_BUTTONS",
    "VALID_SETTINGS_KEYS",
    "export_preset",
    "get_default_presets_path",
    "get_last_load_warning",
    "get_settings_path",
    "import_preset",
    "load_preset_settings",
    "load_presets",
    "save_preset_settings",
    "save_presets",
]
