import copy
import math
import random
import time
import threading
import pyautogui
import pydirectinput


class ClickerThread(threading.Thread):
    def __init__(
        self,
        actions,
        interval,
        on_error=None,
        on_finish=None,
        move_duration=0.0,
        max_loops=None,
        start_delay=0.0,
        jitter=0.0,
        on_action=None,
    ):
        super().__init__(daemon=True)
        if actions is None:
            raise ValueError("actions must not be empty.")
        self.actions = copy.deepcopy(list(actions))
        if not self.actions:
            raise ValueError("actions must not be empty.")
        if (
            not isinstance(interval, (int, float))
            or isinstance(interval, bool)
            or not math.isfinite(interval)
            or interval <= 0
        ):
            raise ValueError("interval must be a finite positive number.")

        if max_loops is not None:
            if not isinstance(max_loops, int) or isinstance(max_loops, bool) or max_loops < 0:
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

        self.interval = float(interval)
        self._on_error = on_error
        self._on_finish = on_finish
        self.move_duration = move_duration
        self.max_loops = max_loops
        self.start_delay = float(start_delay)
        self.jitter = float(jitter)
        self._on_action = on_action
        self.completed_loops = 0
        self._stop_event = threading.Event()

    def move_slightly(self, x, y):
        """Moves to (x, y) via virtual desktop coords and wiggles without leaving an offset."""
        pyautogui.moveTo(x, y, duration=self.move_duration)
        dx = 1
        try:
            screen_width, _ = pyautogui.size()
            if x >= screen_width - 1:
                dx = -1
        except Exception:
            dx = 1
        pydirectinput.moveRel(dx, 0)
        pydirectinput.moveRel(-dx, 0)

    def _mouse_down(self, button):
        if button == "left":
            pydirectinput.mouseDown()
        else:
            pydirectinput.mouseDown(button=button)

    def _mouse_up(self, button):
        if button == "left":
            pydirectinput.mouseUp()
        else:
            pydirectinput.mouseUp(button=button)

    def run(self):
        """The main click loop. Runs until the stop_event is set or max_loops reached."""
        mouse_down = False
        active_button = "left"
        try:
            if not self.actions:
                return

            pyautogui.PAUSE = 0
            pydirectinput.PAUSE = 0

            if self.start_delay > 0:
                self._stop_event.wait(self.start_delay)

            next_time = time.perf_counter()
            while (
                not self._stop_event.is_set()
                and (self.max_loops is None or self.completed_loops < self.max_loops)
            ):
                for idx, action in enumerate(self.actions):
                    # Check if we've been told to stop *during* the action list
                    if self._stop_event.is_set():
                        break

                    if self._on_action is not None:
                        try:
                            self._on_action(idx)
                        except Exception:
                            pass

                    action_type = action["type"]
                    if action_type == "click":
                        if action.get("move_before_click", False):
                            self.move_slightly(action["x"], action["y"])
                        else:
                            pyautogui.moveTo(
                                action["x"], action["y"], duration=self.move_duration
                            )

                        clicks = action.get("clicks", 1)
                        button = action.get("button", "left")
                        hold_duration = float(action.get("hold_duration", 0.0))

                        for _ in range(clicks):
                            if self._stop_event.is_set():
                                break
                            self._mouse_down(button)
                            mouse_down = True
                            active_button = button
                            if hold_duration > 0:
                                self._stop_event.wait(hold_duration)
                            self._mouse_up(button)
                            mouse_down = False

                        if self._stop_event.is_set():
                            break

                    elif action_type == "keypress":
                        if self._stop_event.is_set():
                            break
                        key_spec = action["key"]
                        parts = [p.strip() for p in key_spec.split("+") if p.strip()]
                        if len(parts) > 1:
                            pyautogui.hotkey(*parts)
                        else:
                            pyautogui.press(key_spec)

                    elif action_type == "delay":
                        delay_duration = float(action["duration"])
                        if delay_duration > 0:
                            self._stop_event.wait(delay_duration)
                        next_time = time.perf_counter()
                        continue

                    # Calculate sleep time and clamp next_time to prevent burst catch-up
                    step_delay = (
                        float(action["delay_after"])
                        if action.get("delay_after") is not None
                        else self.interval
                    )
                    if self.jitter > 0:
                        step_delay = max(
                            0.0, step_delay + random.uniform(-self.jitter, self.jitter)
                        )

                    next_time += step_delay
                    now = time.perf_counter()
                    if next_time < now:
                        next_time = now
                    sleep_time = next_time - now

                    if sleep_time > 0:
                        self._stop_event.wait(sleep_time)

                if not self._stop_event.is_set():
                    self.completed_loops += 1
        except Exception as exc:
            if self._on_error is not None:
                try:
                    self._on_error(exc)
                except Exception:
                    pass
        finally:
            if mouse_down:
                try:
                    self._mouse_up(active_button)
                except Exception:
                    pass
            if self._on_finish is not None:
                try:
                    self._on_finish()
                except Exception:
                    pass

    def stop(self):
        self._stop_event.set()

