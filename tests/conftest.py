import importlib
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)


DEFAULT_KEYBOARD_KEYS = [
    "a",
    "b",
    "c",
    "enter",
    "return",
    "space",
    "tab",
    "esc",
    "escape",
    "f6",
    "f8",
    "ctrl",
    "shift",
    "alt",
    "up",
    "down",
    "left",
    "right",
]


def make_input_stubs():
    """Create fresh stub modules for keyboard, pyautogui, and pydirectinput."""
    calls = {
        "hotkeys": {},
        "removed_hotkeys": [],
        "unhook_count": 0,
        "moves": [],
        "presses": [],
        "hotkey_presses": [],
        "direct_moves": [],
        "rels": [],
        "mouse_downs": 0,
        "mouse_ups": 0,
        "mouse_down_calls": [],
        "mouse_up_calls": [],
    }

    def add_hotkey(key, callback):
        calls["hotkeys"][key] = callback
        return key

    def remove_hotkey(handle):
        calls["removed_hotkeys"].append(handle)
        calls["hotkeys"].pop(handle, None)

    def unhook_all_hotkeys():
        calls["unhook_count"] += 1
        calls["hotkeys"].clear()

    def move_to(x, y, duration=0.0):
        calls["moves"].append((x, y, duration))

    def press(key):
        calls["presses"].append(key)

    def hotkey(*keys):
        calls["hotkey_presses"].append(keys)

    def direct_move_to(x, y):
        calls["direct_moves"].append((x, y))

    def move_rel(dx, dy):
        calls["rels"].append((dx, dy))

    def mouse_down(*args, **kwargs):
        calls["mouse_downs"] += 1
        calls["mouse_down_calls"].append((args, kwargs))

    def mouse_up(*args, **kwargs):
        calls["mouse_ups"] += 1
        calls["mouse_up_calls"].append((args, kwargs))

    keyboard_stub = SimpleNamespace(
        add_hotkey=add_hotkey,
        remove_hotkey=remove_hotkey,
        unhook_all_hotkeys=unhook_all_hotkeys,
    )
    pyautogui_stub = SimpleNamespace(
        PAUSE=0.1,
        FAILSAFE=True,
        KEYBOARD_KEYS=list(DEFAULT_KEYBOARD_KEYS),
        position=lambda: (123, 456),
        size=lambda: (1920, 1080),
        moveTo=move_to,
        press=press,
        hotkey=hotkey,
    )
    pydirectinput_stub = SimpleNamespace(
        PAUSE=0.1,
        moveTo=direct_move_to,
        moveRel=move_rel,
        mouseDown=mouse_down,
        mouseUp=mouse_up,
    )
    return keyboard_stub, pyautogui_stub, pydirectinput_stub, calls


# Ensure collection-time imports succeed even when optional Windows packages aren't installed.
_init_kb, _init_pg, _init_pd, _ = make_input_stubs()
sys.modules.setdefault("keyboard", _init_kb)
sys.modules.setdefault("pyautogui", _init_pg)
sys.modules.setdefault("pydirectinput", _init_pd)


@pytest.fixture
def input_stubs():
    """Install isolated input library stubs and reload clicker_core/app for each test."""
    saved = {name: sys.modules.get(name) for name in ("keyboard", "pyautogui", "pydirectinput")}
    kb_stub, pg_stub, pd_stub, calls = make_input_stubs()
    sys.modules["keyboard"] = kb_stub
    sys.modules["pyautogui"] = pg_stub
    sys.modules["pydirectinput"] = pd_stub

    import clicker_core
    importlib.reload(clicker_core)

    app_mod = None
    if "app" in sys.modules:
        app_mod = importlib.reload(sys.modules["app"])

    try:
        yield SimpleNamespace(
            keyboard=kb_stub,
            pyautogui=pg_stub,
            pydirectinput=pd_stub,
            calls=calls,
            clicker_core=clicker_core,
            app=app_mod,
        )
    finally:
        for name, orig in saved.items():
            if orig is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = orig
