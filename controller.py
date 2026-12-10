from __future__ import annotations

import copy
import math
import os
from typing import Any, Iterable, Protocol

from models import (
    action_from_dict,
    validate_settings_dict,
)
from preset_manager import PresetStore


class PresetStoreProtocol(Protocol):
    """Storage interface used by AutoClickerController."""

    last_load_warning: str | None

    def load_presets(self) -> dict[str, list[dict[str, Any]]]: ...

    def save_presets(self, presets_data: dict[str, list[dict[str, Any]]]) -> None: ...

    def load_preset_settings(self) -> dict[str, dict[str, Any]]: ...

    def save_preset_settings(self, settings_data: dict[str, dict[str, Any]]) -> None: ...

    def export_preset(
        self,
        export_path: str | os.PathLike[str],
        name: str,
        actions: list[dict[str, Any]],
        settings: dict[str, Any] | None = None,
    ) -> None: ...

    def import_preset(
        self, import_path: str | os.PathLike[str]
    ) -> tuple[str, list[dict[str, Any]], dict[str, Any] | None]: ...


def parse_interval(hours: str, mins: str, secs: str, ms: str) -> float | None:
    """Parse interval strings into total seconds, or None if invalid/negative/non-finite."""
    try:
        values = [float(hours), float(mins), float(secs), float(ms)]
    except ValueError:
        return None

    if any((not math.isfinite(val) or val < 0) for val in values):
        return None

    h, m, s, milliseconds = values
    total = (h * 3600) + (m * 60) + s + (milliseconds / 1000)
    if not math.isfinite(total):
        return None
    return total


def parse_playback_options(
    max_loops: str, start_delay: str, jitter: str
) -> tuple[int, float, float] | None:
    """Parse playback option strings into (max_loops, start_delay, jitter), or None."""
    try:
        loops_val = int(max_loops.strip())
    except ValueError:
        return None

    if loops_val < 0:
        return None

    try:
        delay_val = float(start_delay.strip())
        jitter_val = float(jitter.strip())
    except ValueError:
        return None

    if (
        not math.isfinite(delay_val)
        or delay_val < 0
        or not math.isfinite(jitter_val)
        or jitter_val < 0
    ):
        return None

    return loops_val, delay_val, jitter_val


def validate_keypress_name(
    raw_key: str, valid_keys: Iterable[str] | None
) -> tuple[str | None, str | None]:
    """Validate and normalize a single key or '+'-separated hotkey combo."""
    stripped = raw_key.strip()
    if not stripped:
        return None, "Key cannot be empty."

    parts = [part.strip().lower() for part in stripped.split("+")]
    if any(not part for part in parts):
        return None, "Key combo cannot contain empty key segments."

    if valid_keys is not None:
        allowed = {str(k).lower() for k in valid_keys}
        for part in parts:
            if part not in allowed:
                return None, f"Unsupported key '{part}'."

    return "+".join(parts), None


def parse_optional_delay(raw: str) -> tuple[float | None, str | None]:
    """Parse an optional non-negative finite delay string, returning (value, error)."""
    stripped = raw.strip()
    if not stripped:
        return None, None
    try:
        delay = float(stripped)
    except ValueError:
        return None, "Delay after must be a valid number."
    if not math.isfinite(delay) or delay < 0:
        return None, "Delay after must be a finite non-negative number."
    return delay, None


def validate_hotkey_pair(
    toggle_raw: str, add_pos_raw: str
) -> tuple[tuple[str, str] | None, str | None]:
    """Validate a pair of distinct non-empty global hotkey strings."""
    toggle_key = toggle_raw.strip()
    add_pos_key = add_pos_raw.strip()
    if not toggle_key or not add_pos_key:
        return None, "Hotkeys cannot be empty."
    if toggle_key.lower() == add_pos_key.lower():
        return None, "Start/Stop and Add Position hotkeys must differ."
    return (toggle_key, add_pos_key), None


def move_action_up(actions: list[dict[str, Any]], index: int) -> int | None:
    """Move the action at index one slot up in place, returning the new index or None."""
    if not (1 <= index < len(actions)):
        return None
    actions[index - 1], actions[index] = actions[index], actions[index - 1]
    return index - 1


def move_action_down(actions: list[dict[str, Any]], index: int) -> int | None:
    """Move the action at index one slot down in place, returning the new index or None."""
    if not (0 <= index < len(actions) - 1):
        return None
    actions[index + 1], actions[index] = actions[index], actions[index + 1]
    return index + 1


def duplicate_action(actions: list[dict[str, Any]], index: int) -> int | None:
    """Deep-copy and insert a duplicate of the action at index+1, returning new index."""
    if not (0 <= index < len(actions)):
        return None
    actions.insert(index + 1, copy.deepcopy(actions[index]))
    return index + 1


def collect_settings_dict(
    hours: str,
    mins: str,
    secs: str,
    ms: str,
    max_loops: str,
    start_delay: str,
    jitter: str,
) -> dict[str, Any]:
    """Validate UI interval and playback fields and return a normalized settings dict."""
    interval_vars = {
        "hours": hours.strip(),
        "mins": mins.strip(),
        "secs": secs.strip(),
        "milliseconds": ms.strip(),
    }
    for key, raw in interval_vars.items():
        try:
            val = float(raw)
        except ValueError as exc:
            raise ValueError(f"Invalid {key} interval value.") from exc
        if not math.isfinite(val) or val < 0:
            raise ValueError(f"Invalid {key} interval value.")

    parsed_playback = parse_playback_options(max_loops, start_delay, jitter)
    if parsed_playback is None:
        raise ValueError("Invalid playback options.")

    loops_val, delay_val, jitter_val = parsed_playback
    return validate_settings_dict(
        {
            **interval_vars,
            "max_loops": loops_val,
            "start_delay": delay_val,
            "jitter": jitter_val,
        },
        strict=True,
    )


class AutoClickerController:
    """Headless state manager for presets, per-preset settings, and action lists."""

    def __init__(self, store: PresetStoreProtocol | None = None) -> None:
        self.store: PresetStoreProtocol = store if store is not None else PresetStore()
        self.presets: dict[str, list[dict[str, Any]]] = {}
        self.preset_settings: dict[str, dict[str, Any]] = {}
        self.actions: list[dict[str, Any]] = []
        self.current_preset: str = ""
        self.dirty: bool = False

    def load_all(self) -> tuple[str | None, str | None]:
        """Load presets and per-preset settings, selecting the first sorted preset."""
        self.presets = self.store.load_presets()
        warning = self.store.last_load_warning
        self.preset_settings = self.store.load_preset_settings()
        self.dirty = False

        if self.presets:
            first_name = sorted(self.presets.keys())[0]
            self.select_preset(first_name)
            return first_name, warning

        self.current_preset = ""
        self.actions = []
        return None, warning

    def select_preset(self, name: str) -> bool:
        """Load a deep copy of the named preset into the active action list."""
        if name not in self.presets:
            return False
        self.actions = copy.deepcopy(self.presets[name])
        self.current_preset = name
        self.dirty = False
        return True

    def save_current(self, settings: dict[str, Any] | None = None) -> None:
        """Persist the active actions (and optional settings) under current_preset."""
        if not self.current_preset:
            raise ValueError("No preset selected. Use 'Save As...' to create one.")

        updated_presets = copy.deepcopy(self.presets)
        updated_presets[self.current_preset] = copy.deepcopy(self.actions)

        updated_settings: dict[str, dict[str, Any]] | None = None
        if settings is not None:
            updated_settings = copy.deepcopy(self.preset_settings)
            updated_settings[self.current_preset] = validate_settings_dict(
                settings, strict=True
            )

        self.store.save_presets(updated_presets)
        if updated_settings is not None:
            self.store.save_preset_settings(updated_settings)
            self.preset_settings = updated_settings

        self.presets = updated_presets
        self.dirty = False

    def save_as(self, name: str, settings: dict[str, Any] | None = None) -> str:
        """Persist the active actions (and optional settings) under a new preset name."""
        cleaned = name.strip()
        if not cleaned:
            raise ValueError("Preset name cannot be empty.")

        updated_presets = copy.deepcopy(self.presets)
        updated_presets[cleaned] = copy.deepcopy(self.actions)

        updated_settings: dict[str, dict[str, Any]] | None = None
        if settings is not None:
            updated_settings = copy.deepcopy(self.preset_settings)
            updated_settings[cleaned] = validate_settings_dict(settings, strict=True)

        self.store.save_presets(updated_presets)
        if updated_settings is not None:
            self.store.save_preset_settings(updated_settings)
            self.preset_settings = updated_settings

        self.presets = updated_presets
        self.current_preset = cleaned
        self.dirty = False
        return cleaned

    def delete_current(self) -> str:
        """Delete the active preset, restoring 'default' if none remain."""
        if not self.current_preset or self.current_preset not in self.presets:
            raise ValueError("No preset selected to delete.")

        updated_presets = copy.deepcopy(self.presets)
        del updated_presets[self.current_preset]
        if not updated_presets:
            updated_presets["default"] = []

        updated_settings = copy.deepcopy(self.preset_settings)
        updated_settings.pop(self.current_preset, None)

        self.store.save_presets(updated_presets)
        self.store.save_preset_settings(updated_settings)

        self.presets = updated_presets
        self.preset_settings = updated_settings
        self.dirty = False

        next_preset = sorted(self.presets.keys())[0]
        self.select_preset(next_preset)
        return next_preset

    def import_preset(
        self, import_path: str | os.PathLike[str]
    ) -> tuple[str, list[dict[str, Any]], dict[str, Any] | None]:
        """Read and validate a single preset file via the underlying store."""
        return self.store.import_preset(import_path)

    def apply_imported_preset(
        self,
        name: str,
        actions: list[dict[str, Any]],
        settings: dict[str, Any] | None = None,
    ) -> None:
        """Commit an imported preset and optional settings to disk and state."""
        normalized_actions = [action_from_dict(a).to_dict() for a in actions]
        updated_presets = copy.deepcopy(self.presets)
        updated_presets[name] = normalized_actions

        updated_settings = copy.deepcopy(self.preset_settings)
        if settings is not None:
            updated_settings[name] = validate_settings_dict(settings, strict=True)
        else:
            updated_settings.pop(name, None)

        self.store.save_presets(updated_presets)
        self.store.save_preset_settings(updated_settings)

        self.presets = updated_presets
        self.preset_settings = updated_settings
        self.select_preset(name)

    def export_preset(
        self,
        export_path: str | os.PathLike[str],
        name: str,
        settings: dict[str, Any] | None = None,
    ) -> None:
        """Export the active actions and optional settings to a JSON file."""
        self.store.export_preset(
            export_path,
            name,
            copy.deepcopy(self.actions),
            settings=settings,
        )
