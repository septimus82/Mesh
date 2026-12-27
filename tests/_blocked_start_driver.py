"""The player half of tests/test_start_without_arcade.py: starts a game in a child process with arcade or pyglet blocked.

    pythonw tests/_blocked_start_driver.py arcade|pyglet HIDDEN_WINDOWS_PY REPORT.json MAIN.py|play

Fail-safe: the start is expected to be refused, but nothing here counts on it. Before the game starts, pyglet is made
silent and its windows hidden and never activated, MessageBoxW is a fake, a timer ends the process, and all of that is
asserted, with the block itself; REPORT says ``ready`` only then. Self-contained (no ``tests``/``tooling`` imports): an
exported game must find only its own engine."""

import ctypes
import importlib.abc
import importlib.util
import json
import os
import runpy
import sys
import threading
from pathlib import Path
from typing import Any
from unittest.mock import patch

BLOCKED, HIDDEN, REPORT, START = sys.argv[1], sys.argv[2], Path(sys.argv[3]), sys.argv[4]
report: dict[str, Any] = {"ready": False, "boxes": [], "windows": 0}


def note(**facts: Any) -> None:
    report.update(facts)
    REPORT.write_text(json.dumps(report), encoding="utf-8")


timer = threading.Timer(90, lambda: (note(timed_out=True), os._exit(9)))
timer.daemon = True
timer.start()

import pyglet  # noqa: E402

pyglet.options["audio"] = ("silent",)
_spec = importlib.util.spec_from_file_location("hidden_windows", HIDDEN)
assert _spec is not None and _spec.loader is not None
_hidden = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_hidden)
_hidden.no_activate()
import pyglet.media  # noqa: E402
import pyglet.window  # noqa: E402

_made = pyglet.window.Window.__init__


def _never_shown(self: Any, *args: Any, **kwargs: Any) -> None:
    note(windows=report["windows"] + 1)
    kwargs["visible"] = False
    _made(self, *args, **kwargs)


pyglet.window.Window.__init__ = _never_shown  # type: ignore[method-assign]
assert pyglet.window.Window.__init__ is _never_shown
assert type(pyglet.media.get_audio_driver()).__name__ == "SilentDriver"

if sys.platform == "win32":
    def _box(_owner: Any, text: str, title: str, _flags: int) -> int:
        note(boxes=[*report["boxes"], [title, text]])
        return 1

    ctypes.windll.user32.MessageBoxW = _box
    assert ctypes.windll.user32.MessageBoxW is _box


class _Block(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname: str, path: Any = None, target: Any = None) -> None:
        if fullname.partition(".")[0] == BLOCKED:
            raise ModuleNotFoundError(f"No module named '{fullname}'", name=fullname)  # (as when it isn't installed)


sys.meta_path.insert(0, _Block())
for name in [m for m in sys.modules if m.partition(".")[0] in ("arcade", BLOCKED)]:
    del sys.modules[name]
for name in ("arcade", BLOCKED):  # (arcade is not to be had either way: it needs pyglet)
    try:
        __import__(name)
    except ImportError:
        pass
    else:
        raise AssertionError(f"{name} can still be loaded: the game is not started")
for name in [m for m in sys.modules if m.partition(".")[0] == "arcade"]:
    del sys.modules[name]

note(ready=True)
with patch.dict(os.environ):
    os.environ.pop("MESH_AUTOMATION", None)  # (no_activate marks the process: a person's start is what is tried here)
    try:
        if START == "play":
            sys.argv = ["mesh", "play"]
            runpy.run_module("mesh_cli", run_name="__main__")
        else:
            sys.path.insert(0, str(Path(START).parent))
            sys.argv = [START]
            runpy.run_path(START, run_name="__main__")
    finally:
        note(engine=getattr(sys.modules.get("engine"), "__file__", None))
