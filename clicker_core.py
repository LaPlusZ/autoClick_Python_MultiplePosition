from __future__ import annotations

import copy
import math
import random
import threading
import time
from typing import Any, Callable, Protocol, Sequence

import pyautogui
import pydirectinput

from models import (
    Action,
    ClickAction,
    DelayAction,
    KeyPressAction,
    action_to_dict,
)


class InputDriver(Protocol):
    """Abstraction over OS mouse/keyboard input backends for testability."""

    def configure_pauses(self) -> None: ...

    def move_to(self, x: int, y: int, duration: float = 0.0) -> None: ...

    def screen_size(self) -> tuple[int, int]: ...

    def move_rel(self, dx: int, dy: int) -> None: ...

    def mouse_down(self, button: str = "left") -> None: ...

    def mouse_up(self, button: str = "left") -> None: ...

    def press_key(self, key: str) -> None: ...

    def hotkey(self, *keys: str) -> None: ...


class SystemInputDriver:
    """Default Windows input driver backed by pyautogui and pydirectinput."""

    def configure_pauses(self) -> None:
        pyautogui.PAUSE = 0
        pydirectinput.PAUSE = 0

    def move_to(self, x: int, y: int, duration: float = 0.0) -> None:
        pyautogui.moveTo(x, y, duration=duration)

    def screen_size(self) -> tuple[int, int]:
        width, height = pyautogui.size()
        return int(width), int(height)

    def move_rel(self, dx: int, dy: int) -> None:
        pydirectinput.moveRel(dx, dy)

    def mouse_down(self, button: str = "left") -> None:
        if button == "left":
            pydirectinput.mouseDown()
        else:
            pydirectinput.mouseDown(button=button)

    def mouse_up(self, button: str = "left") -> None:
        if button == "left":
            pydirectinput.mouseUp()
        else:
            pydirectinput.mouseUp(button=button)

    def press_key(self, key: str) -> None:
        pyautogui.press(key)

    def hotkey(self, *keys: str) -> None:
        pyautogui.hotkey(*keys)


class ClickerThread(threading.Thread):
    """Background worker executing mouse clicks, key presses, and delays."""

    def __init__(
        self,
        actions: Sequence[Action | dict[str, Any]],
        interval: float,
        on_error: Callable[[Exception], Any] | None = None,
        on_finish: Callable[[], Any] | None = None,
        move_duration: float = 0.0,
        max_loops: int | None = None,
        start_delay: float = 0.0,
        jitter: float = 0.0,
        on_action: Callable[[int], Any] | None = None,
        input_driver: InputDriver | None = None,
        clock: Callable[[], float] | None = None,
        rand_uniform: Callable[[float, float], float] | None = None,
    ) -> None:
        super().__init__(daemon=True)
        if actions is None:
            raise ValueError("actions must not be empty.")
        raw_actions = list(actions)
        if not raw_actions:
            raise ValueError("actions must not be empty.")

        self.actions: list[dict[str, Any]] = [
            action_to_dict(a)
            if isinstance(a, (ClickAction, KeyPressAction, DelayAction))
            else copy.deepcopy(a)
            for a in raw_actions
        ]

        if (
            not isinstance(interval, (int, float))
            or isinstance(interval, bool)
            or not math.isfinite(interval)
            or interval <= 0
        ):
            raise ValueError("interval must be a finite positive number.")

        if max_loops is not None:
            if (
                not isinstance(max_loops, int)
                or isinstance(max_loops, bool)
                or max_loops < 0
            ):
                raise ValueError("max_loops must be None or a non-negative integer.")
            if max_loops == 0:
                max_loops = None

        if (
            not isinstance(start_delay, (int, float))
            or isinstance(start_delay, bool)
            or not math.isfinite(start_delay)
            or start_delay < 0
        ):
            raise ValueError("start_delay must be a finite non-negative number.")

        if (
            not isinstance(jitter, (int, float))
            or isinstance(jitter, bool)
            or not math.isfinite(jitter)
            or jitter < 0
        ):
            raise ValueError("jitter must be a finite non-negative number.")

        self.interval: float = float(interval)
        self._on_error = on_error
        self._on_finish = on_finish
        self.move_duration: float = move_duration
        self.max_loops: int | None = max_loops
        self.start_delay: float = float(start_delay)
        self.jitter: float = float(jitter)
        self._on_action = on_action
        self._driver: InputDriver = (
            input_driver if input_driver is not None else SystemInputDriver()
        )
        self._clock: Callable[[], float] = (
            clock if clock is not None else time.perf_counter
        )
        self._rand_uniform: Callable[[float, float], float] = (
            rand_uniform if rand_uniform is not None else random.uniform
        )
        self.completed_loops: int = 0
        self._stop_event = threading.Event()
        self._mouse_down: bool = False
        self._active_button: str = "left"
        self._handlers: dict[str, Callable[[dict[str, Any]], bool]] = {
            "click": self._execute_click,
            "keypress": self._execute_keypress,
            "delay": self._execute_delay,
        }

    def move_slightly(self, x: int, y: int) -> None:
        """Move to (x, y) via virtual desktop coords and wiggle without leaving an offset."""
        self._driver.move_to(x, y, duration=self.move_duration)
        dx = 1
        try:
            screen_width, _ = self._driver.screen_size()
            if x >= screen_width - 1:
                dx = -1
        except Exception:
            dx = 1
        self._driver.move_rel(dx, 0)
        self._driver.move_rel(-dx, 0)

    def _execute_click(self, action: dict[str, Any]) -> bool:
        if action.get("move_before_click", False):
            self.move_slightly(action["x"], action["y"])
        else:
            self._driver.move_to(action["x"], action["y"], duration=self.move_duration)

        clicks = action.get("clicks", 1)
        button = action.get("button", "left")
        hold_duration = float(action.get("hold_duration", 0.0))

        for _ in range(clicks):
            if self._stop_event.is_set():
                return False
            self._driver.mouse_down(button)
            self._mouse_down = True
            self._active_button = button
            if hold_duration > 0:
                self._stop_event.wait(hold_duration)
            self._driver.mouse_up(button)
            self._mouse_down = False

        return not self._stop_event.is_set()

    def _execute_keypress(self, action: dict[str, Any]) -> bool:
        if self._stop_event.is_set():
            return False
        key_spec = action["key"]
        parts = [p.strip() for p in key_spec.split("+") if p.strip()]
        if len(parts) > 1:
            self._driver.hotkey(*parts)
        else:
            self._driver.press_key(key_spec)
        return True

    def _execute_delay(self, action: dict[str, Any]) -> bool:
        delay_duration = float(action["duration"])
        if delay_duration > 0:
            self._stop_event.wait(delay_duration)
        return False

    def _wait_step_interval(self, action: dict[str, Any], next_time: float) -> float:
        step_delay = (
            float(action["delay_after"])
            if action.get("delay_after") is not None
            else self.interval
        )
        if self.jitter > 0:
            step_delay = max(
                0.0, step_delay + self._rand_uniform(-self.jitter, self.jitter)
            )

        next_time += step_delay
        now = self._clock()
        if next_time < now:
            next_time = now
        sleep_time = next_time - now
        if sleep_time > 0:
            self._stop_event.wait(sleep_time)
        return next_time

    def run(self) -> None:
        """Main action loop. Runs until stop_event is set or max_loops is reached."""
        self._mouse_down = False
        self._active_button = "left"
        try:
            if not self.actions:
                return

            self._driver.configure_pauses()

            if self.start_delay > 0:
                self._stop_event.wait(self.start_delay)

            next_time = self._clock()
            while (
                not self._stop_event.is_set()
                and (self.max_loops is None or self.completed_loops < self.max_loops)
            ):
                for idx, action in enumerate(self.actions):
                    if self._stop_event.is_set():
                        break

                    if self._on_action is not None:
                        try:
                            self._on_action(idx)
                        except Exception:
                            pass

                    handler = self._handlers.get(action["type"])
                    if handler is None:
                        continue

                    should_pace = handler(action)
                    if not should_pace:
                        if self._stop_event.is_set():
                            break
                        next_time = self._clock()
                        continue

                    next_time = self._wait_step_interval(action, next_time)

                if not self._stop_event.is_set():
                    self.completed_loops += 1
        except Exception as exc:
            if self._on_error is not None:
                try:
                    self._on_error(exc)
                except Exception:
                    pass
        finally:
            if self._mouse_down:
                try:
                    self._driver.mouse_up(self._active_button)
                except Exception:
                    pass
                self._mouse_down = False
            if self._on_finish is not None:
                try:
                    self._on_finish()
                except Exception:
                    pass

    def stop(self) -> None:
        """Signal the worker loop to stop."""
        self._stop_event.set()
