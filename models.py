from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Union

VALID_MOUSE_BUTTONS: tuple[str, ...] = ("left", "right", "middle")
VALID_SETTINGS_KEYS: tuple[str, ...] = (
    "hours",
    "mins",
    "secs",
    "milliseconds",
    "max_loops",
    "start_delay",
    "jitter",
)


def is_strict_int(value: Any) -> bool:
    """Return True iff value is an int and not a bool."""
    return isinstance(value, int) and not isinstance(value, bool)


def is_finite_number(value: Any) -> bool:
    """Return True iff value is a finite int/float and not a bool."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _validate_optional_delay_after(value: Any) -> float | None:
    if value is None:
        return None
    if not is_finite_number(value) or value < 0:
        raise ValueError(
            "Action 'delay_after' must be None or a finite non-negative number."
        )
    return float(value)


def _normalize_keypress_key(key: Any) -> str:
    if not isinstance(key, str) or not key.strip():
        raise ValueError("Keypress action 'key' must be a non-empty string.")
    if "+" in key:
        parts = [part.strip() for part in key.split("+")]
        if any(not part for part in parts):
            raise ValueError("Keypress combo must have non-empty key names around '+'.")
        return "+".join(parts)
    return key


@dataclass
class ClickAction:
    """Mouse click action at virtual desktop coordinates (x, y)."""

    x: int
    y: int
    move_before_click: bool = False
    button: str = "left"
    clicks: int = 1
    hold_duration: float = 0.0
    delay_after: float | None = None

    def __post_init__(self) -> None:
        if not is_strict_int(self.x) or not is_strict_int(self.y):
            raise ValueError("Click action 'x' and 'y' must be integers (not bool).")
        if not isinstance(self.move_before_click, bool):
            raise ValueError("Click action 'move_before_click' must be a bool.")
        if not isinstance(self.button, str) or self.button not in VALID_MOUSE_BUTTONS:
            raise ValueError(f"Click action 'button' must be one of {VALID_MOUSE_BUTTONS}.")
        if not is_strict_int(self.clicks) or not (1 <= self.clicks <= 10):
            raise ValueError("Click action 'clicks' must be an integer between 1 and 10.")
        if not is_finite_number(self.hold_duration) or self.hold_duration < 0:
            raise ValueError(
                "Click action 'hold_duration' must be a finite non-negative number."
            )
        self.hold_duration = float(self.hold_duration)
        self.delay_after = _validate_optional_delay_after(self.delay_after)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "type": "click",
            "x": self.x,
            "y": self.y,
            "move_before_click": self.move_before_click,
        }
        if self.button != "left":
            payload["button"] = self.button
        if self.clicks != 1:
            payload["clicks"] = self.clicks
        if self.hold_duration > 0:
            payload["hold_duration"] = self.hold_duration
        if self.delay_after is not None:
            payload["delay_after"] = self.delay_after
        return payload

    def format_label(self) -> str:
        move_text = " (MC)" if self.move_before_click else ""
        parts = [f"Click: {self.x}, {self.y}{move_text}"]
        if self.button != "left":
            parts.append(f"[{self.button}]")
        if self.clicks != 1:
            parts.append(f"x{self.clicks}")
        if self.hold_duration > 0:
            parts.append(f"hold={self.hold_duration:g}s")
        if self.delay_after is not None:
            parts.append(f"wait={self.delay_after:g}s")
        return " ".join(parts)


@dataclass
class KeyPressAction:
    """Single key press or '+'-separated hotkey combo action."""

    key: str
    delay_after: float | None = None

    def __post_init__(self) -> None:
        self.key = _normalize_keypress_key(self.key)
        self.delay_after = _validate_optional_delay_after(self.delay_after)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"type": "keypress", "key": self.key}
        if self.delay_after is not None:
            payload["delay_after"] = self.delay_after
        return payload

    def format_label(self) -> str:
        text = f"Key Press: {self.key}"
        if self.delay_after is not None:
            text += f" wait={self.delay_after:g}s"
        return text


@dataclass
class DelayAction:
    """Explicit wait action for a positive duration in seconds."""

    duration: float

    def __post_init__(self) -> None:
        if not is_finite_number(self.duration) or self.duration <= 0:
            raise ValueError("Delay action 'duration' must be a finite positive number.")
        self.duration = float(self.duration)

    def to_dict(self) -> dict[str, Any]:
        return {"type": "delay", "duration": self.duration}

    def format_label(self) -> str:
        return f"Delay: {self.duration:g}s"


Action = Union[ClickAction, KeyPressAction, DelayAction]


@dataclass
class PresetSettings:
    """Per-preset interval and playback options."""

    hours: str = "0"
    mins: str = "0"
    secs: str = "0"
    milliseconds: str = "300"
    max_loops: int = 0
    start_delay: float = 0.0
    jitter: float = 0.0

    def __post_init__(self) -> None:
        self.hours = _validate_interval_field("hours", self.hours)
        self.mins = _validate_interval_field("mins", self.mins)
        self.secs = _validate_interval_field("secs", self.secs)
        self.milliseconds = _validate_interval_field("milliseconds", self.milliseconds)
        if not is_strict_int(self.max_loops) or self.max_loops < 0:
            raise ValueError("Setting 'max_loops' must be a non-negative integer.")
        if not is_finite_number(self.start_delay) or self.start_delay < 0:
            raise ValueError("Setting 'start_delay' must be a finite non-negative number.")
        if not is_finite_number(self.jitter) or self.jitter < 0:
            raise ValueError("Setting 'jitter' must be a finite non-negative number.")
        self.start_delay = float(self.start_delay)
        self.jitter = float(self.jitter)

    def to_dict(self) -> dict[str, Any]:
        return {
            "hours": self.hours,
            "mins": self.mins,
            "secs": self.secs,
            "milliseconds": self.milliseconds,
            "max_loops": self.max_loops,
            "start_delay": self.start_delay,
            "jitter": self.jitter,
        }


def _validate_interval_field(name: str, value: Any) -> str:
    if not isinstance(value, bool):
        if isinstance(value, (int, float)):
            if math.isfinite(value) and value >= 0:
                return str(value)
        elif isinstance(value, str):
            stripped = value.strip()
            if stripped:
                try:
                    parsed = float(stripped)
                except ValueError:
                    parsed = math.nan
                if math.isfinite(parsed) and parsed >= 0:
                    return value
    raise ValueError(
        f"Setting '{name}' must be a finite non-negative number or numeric string."
    )


def action_from_dict(data: Any) -> Action:
    """Validate a raw action dictionary and construct the typed Action model."""
    if not isinstance(data, dict):
        raise ValueError("Action must be a dict.")

    action_type = data.get("type")
    if action_type == "click":
        move_before_click = data.get("move_before_click", False)
        return ClickAction(
            x=data.get("x"),  # type: ignore[arg-type]
            y=data.get("y"),  # type: ignore[arg-type]
            move_before_click=move_before_click,  # type: ignore[arg-type]
            button=data.get("button", "left"),  # type: ignore[arg-type]
            clicks=data.get("clicks", 1),  # type: ignore[arg-type]
            hold_duration=data.get("hold_duration", 0.0),  # type: ignore[arg-type]
            delay_after=data.get("delay_after"),
        )

    if action_type == "keypress":
        return KeyPressAction(
            key=data.get("key"),  # type: ignore[arg-type]
            delay_after=data.get("delay_after"),
        )

    if action_type == "delay":
        return DelayAction(duration=data.get("duration"))  # type: ignore[arg-type]

    raise ValueError(f"Unsupported action type: {action_type!r}")


def action_to_dict(action: Action | dict[str, Any]) -> dict[str, Any]:
    """Convert an Action dataclass or dict into a canonical normalized dictionary."""
    if isinstance(action, (ClickAction, KeyPressAction, DelayAction)):
        return action.to_dict()
    return action_from_dict(action).to_dict()


def format_action_label(action: Action | dict[str, Any]) -> str:
    """Format an Action model or dict for display, with safe fallback for unknown dicts."""
    if isinstance(action, (ClickAction, KeyPressAction, DelayAction)):
        return action.format_label()
    if isinstance(action, dict):
        try:
            return action_from_dict(action).format_label()
        except ValueError:
            return f"Unknown action: {action.get('type', 'unknown')}"
    return "Unknown action: unknown"


def validate_settings_dict(raw_settings: Any, *, strict: bool = True) -> dict[str, Any]:
    """Validate/sanitize a partial or full settings dictionary."""
    if not isinstance(raw_settings, dict):
        raise ValueError("Preset settings must be a dictionary.")

    cleaned: dict[str, Any] = {}
    for key, value in raw_settings.items():
        if key in ("hours", "mins", "secs", "milliseconds"):
            try:
                _validate_interval_field(key, value)
                cleaned[key] = value
            except ValueError:
                if strict:
                    raise
        elif key == "max_loops":
            if is_strict_int(value) and value >= 0:
                cleaned[key] = value
            elif strict:
                raise ValueError("Setting 'max_loops' must be a non-negative integer.")
        elif key in ("start_delay", "jitter"):
            if is_finite_number(value) and value >= 0:
                cleaned[key] = float(value)
            elif strict:
                raise ValueError(
                    f"Setting '{key}' must be a finite non-negative number."
                )
        elif strict:
            raise ValueError(f"Unsupported setting key: {key!r}")

    return cleaned


def settings_from_dict(data: Any) -> PresetSettings:
    """Validate a settings dictionary and construct a PresetSettings dataclass."""
    validated = validate_settings_dict(data, strict=True)
    return PresetSettings(
        hours=str(validated.get("hours", "0")),
        mins=str(validated.get("mins", "0")),
        secs=str(validated.get("secs", "0")),
        milliseconds=str(validated.get("milliseconds", "300")),
        max_loops=validated.get("max_loops", 0),
        start_delay=validated.get("start_delay", 0.0),
        jitter=validated.get("jitter", 0.0),
    )
