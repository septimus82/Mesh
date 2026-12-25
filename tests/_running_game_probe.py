"""Child process of tests/test_running_game_loads_no_editor.py: start a game by its own entry point, in a hidden window
with no sound, run a few frames where its main loop would start, and print what is loaded.

argv: the checkout (for tooling.hidden_windows only), "main" (the current folder's main.py), "play" (``mesh play``), or ``mesh edit`` (Mesh Studio or
the legacy editor, whichever the project and the environment give): "studio" says Studio must open, anything else must not.
The engine is the one on PYTHONPATH, or the bundle's own, which main.py's folder puts first.
"""

import importlib.util
import json
import runpy
import sys
from pathlib import Path

checkout, how = Path(sys.argv[1]), sys.argv[2]
spec = importlib.util.spec_from_file_location("hidden_windows", checkout / "tooling" / "hidden_windows.py")
assert spec is not None and spec.loader is not None
hidden_windows = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hidden_windows)

if how == "main":  # (python main.py: its folder first, not this file's)
    sys.path[0] = str(Path.cwd())
from engine.dpi_bootstrap import set_game_dpi_mode  # noqa: E402  # before pyglet, as main.py does

set_game_dpi_mode()
hidden_windows.no_activate()

import pyglet  # noqa: E402

pyglet.options["audio"] = ("silent",)
import arcade  # noqa: E402

shown = arcade.Window.__init__


def _hidden(self, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
    shown(self, *args, **{**kwargs, "visible": False})


def _frames() -> None:
    import engine

    window = arcade.get_window()
    menu = window.main_menu_overlay  # (an editor launch has none)
    if menu is not None and menu.visible:
        menu.close()
    def frames() -> None:
        for _ in range(3):
            window.switch_to()
            window.on_update(1 / 60)
            window.on_draw()

    frames()
    if how == "studio":  # (Play and Stop too: a play-test is Studio's own use of the window)
        window.studio.play()
        frames()
        assert window.studio.mode == "play"
        window.studio.stop()
        frames()
    assert not window.visible and window.scene_controller.current_scene_path
    assert (getattr(window, "studio", None) is not None) == (how == "studio")
    print("LOADED " + json.dumps({"engine": engine.__file__, "editor": window.editor_controller is not None,
                                  "modules": sorted(m for m in sys.modules if m.startswith("engine"))}), flush=True)


arcade.Window.__init__ = _hidden
arcade.run = _frames
if how == "main":
    sys.argv = ["main.py"]
    runpy.run_path("main.py", run_name="__main__")
else:
    from mesh_cli.main import main

    raise SystemExit(main(["play" if how == "play" else "edit"]))
