"""The player half of tests/test_f6_exported_game.py: run in a child process, as ``GameWindow.run``.

    python tests/_export_keys_driver.py GAME_FOLDER HIDDEN_WINDOWS_PY

Runs an exported bundle's own ``main.py`` with its bundled engine in a hidden, never-activated, silent window. A flag is
set and quick-saved with F5, cleared, then F6 and F9 are pressed. Prints one ``MESH-KEYS <json>`` line. Self-contained on
purpose (no ``tests``/``tooling`` imports): this must import only the bundle's engine, never this checkout's.
"""

import importlib.util
import json
import runpy
import sys
import traceback
from pathlib import Path
from typing import Any

GAME, HIDDEN = Path(sys.argv[1]), sys.argv[2]
sys.path.insert(0, str(GAME))  # (as ``python <game>/main.py`` does: the game's own folder, so its own engine)

import pyglet  # noqa: E402

pyglet.options["audio"] = ("silent",)
_spec = importlib.util.spec_from_file_location("hidden_windows", HIDDEN)
assert _spec is not None and _spec.loader is not None
_hidden = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_hidden)
_hidden.no_activate()
import pyglet.window  # noqa: E402

_shown = pyglet.window.Window.__init__


def _never_shown(self: Any, *args: Any, **kwargs: Any) -> None:
    kwargs["visible"] = False
    _shown(self, *args, **kwargs)


pyglet.window.Window.__init__ = _never_shown  # type: ignore[method-assign]

import engine  # noqa: E402
import engine.optional_arcade as optional_arcade  # noqa: E402
from engine.game import GameWindow  # noqa: E402

K = optional_arcade.arcade.key
facts: dict[str, Any] = {"engine": engine.__file__}


def drive(window: Any) -> None:
    window._allow_dispatch_event = True
    window.audio.set_master_volume(0.0)
    state = window.game_state_controller

    def press(symbol: int) -> None:
        window.dispatch_event("on_key_press", symbol, 0)
        window.dispatch_event("on_update", 1 / 60)
        window.dispatch_event("on_key_release", symbol, 0)
        window.dispatch_event("on_update", 1 / 60)

    try:
        for _ in range(5):
            window.dispatch_event("on_update", 1 / 60)
        menu = getattr(window, "main_menu_overlay", None)
        facts["main_menu_open"] = bool(menu is not None and getattr(menu, "visible", False))
        if facts["main_menu_open"]:
            menu.close()
        facts["launch_mode"] = getattr(window.engine_config, "_mesh_launch_mode", None)
        state.set_flag("f6_probe", True)
        press(K.F5)
        state.set_flag("f6_probe", False)
        press(K.F6)
        facts["after_f6"] = bool(state.get_flag("f6_probe"))
        press(K.F9)
        facts["after_f9"] = bool(state.get_flag("f6_probe"))
    except Exception:  # (reported, with the facts so far, to the test)
        facts["error"] = traceback.format_exc()
    finally:
        window.close()


GameWindow.run = drive  # type: ignore[method-assign]
try:
    runpy.run_path(str(GAME / "main.py"), run_name="__main__")
except SystemExit:
    pass
print("MESH-KEYS " + json.dumps(facts, default=str), flush=True)
