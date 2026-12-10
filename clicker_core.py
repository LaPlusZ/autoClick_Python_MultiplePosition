import copy
import math
import time
import threading
import pyautogui
import pydirectinput


class ClickerThread(threading.Thread):
    def __init__(self, actions, interval, on_error=None, on_finish=None, move_duration=0.0):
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

        self.interval = float(interval)
        self._on_error = on_error
        self._on_finish = on_finish
        self.move_duration = move_duration
        self._stop_event = threading.Event()

    def move_slightly(self, x, y):
        """Moves to a position and wiggles slightly to register as a 'real' move."""
        pydirectinput.moveTo(x, y)
        pydirectinput.moveRel(1, 0)

    def run(self):
        """The main click loop. Runs until the stop_event is set."""
        mouse_down = False
        try:
            if not self.actions:
                return

            next_time = time.perf_counter()
            while not self._stop_event.is_set():
                for action in self.actions:
                    # Check if we've been told to stop *during* the action list
                    if self._stop_event.is_set():
                        break

                    if action["type"] == "click":
                        if action.get("move_before_click", False):
                            self.move_slightly(action["x"], action["y"])
                        else:
                            pyautogui.moveTo(
                                action["x"], action["y"], duration=self.move_duration
                            )

                        if self._stop_event.is_set():
                            break

                        pydirectinput.mouseDown()
                        mouse_down = True
                        pydirectinput.mouseUp()
                        mouse_down = False

                    elif action["type"] == "keypress":
                        if self._stop_event.is_set():
                            break
                        pyautogui.press(action["key"])

                    # Calculate sleep time
                    next_time += self.interval
                    sleep_time = next_time - time.perf_counter()

                    if sleep_time > 0:
                        self._stop_event.wait(sleep_time)
        except Exception as exc:
            if self._on_error is not None:
                try:
                    self._on_error(exc)
                except Exception:
                    pass
        finally:
            if mouse_down:
                try:
                    pydirectinput.mouseUp()
                except Exception:
                    pass
            if self._on_finish is not None:
                try:
                    self._on_finish()
                except Exception:
                    pass

    def stop(self):
        self._stop_event.set()
