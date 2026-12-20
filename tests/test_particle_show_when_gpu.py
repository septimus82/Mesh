"""A room's rain with ``show_when`` in real hidden windows: an HD-2D room (its renderer's particles) and a 2D room (the
window's own layer) draw it only while the flag allows, follow a flag set in the room within a frame, and the rain's
weather sound stops and comes back with it; a loaded save (the production SaveManager) and a room entered again are
read from the flags. Silent: the project's master volume is 0. Hidden window only. Set MESH_GL_SMOKE=1."""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest

from engine import optional_arcade
from engine.environment import environment_of

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
    pytest.mark.filterwarnings("ignore:draw_text is an extremely slow function"),
]

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tooling"))
RAIN = "assets/ambience/rain_loop.wav"
WEATHER = {"particles": [{"preset": "rain", "count": 2000, "show_when": {"forbid_flags": ["storm_over"]}}],
           "weather_sounds": {"rain": RAIN, "rain_volume": 0.6}}


def _project(root: Path) -> Path:
    """The HD-2D test project (tooling/hd2d_demo.py) with gated rain in its start room and in ``plain.json``: the
    same room without ``settings.hd2d`` (a 2D room). Master volume 0."""
    import hd2d_demo

    project = hd2d_demo.build(root)
    (project / "assets/ambience").mkdir(parents=True, exist_ok=True)
    shutil.copy2(REPO / RAIN, project / RAIN)
    config = json.loads((project / "config.json").read_text(encoding="utf-8"))
    config["master_volume"] = 0.0
    (project / "config.json").write_text(json.dumps(config), encoding="utf-8")
    start = project / hd2d_demo.SCENES / "start.json"
    scene = json.loads(start.read_text(encoding="utf-8"))
    scene["settings"].update(WEATHER)
    start.write_text(json.dumps(scene), encoding="utf-8")
    plain = json.loads(json.dumps(scene))
    plain["name"] = "Plain"
    del plain["settings"]["hd2d"]
    (project / hd2d_demo.SCENES / "plain.json").write_text(json.dumps(plain), encoding="utf-8")
    return project


def _state(game: Any) -> dict[str, Any]:
    """The rain as drawn in a real frame (draw calls of the room's particle layer) and as heard."""
    window = game.window
    game.draw()
    renderer = window.hd2d_renderer
    layer = renderer.particles if renderer is not None else environment_of(window).room.particles
    return {"hd2d": renderer is not None, "shown": list(layer.enabled), "drawn": layer.draw_calls,
            "heard": "weather:rain" in window.audio.loops()}


def test_gated_rain_and_its_sound_follow_the_flag_live_on_load_and_on_entering_again(tmp_path: Path) -> None:
    import hd2d_demo

    project = _project(tmp_path / "Rain by flags")
    game = hd2d_demo.HiddenGame(project)
    window = game.window
    try:
        game.load(f"{hd2d_demo.SCENES}/start.json")
        game.step(120)
        assert getattr(window, "hd2d_error", None) is None and environment_of(window).room.particles_error is None
        raining = {"hd2d": True, "shown": [True], "drawn": 1, "heard": True}
        dry = {**raining, "shown": [False], "drawn": 0, "heard": False}
        assert _state(game) == raining
        released = window.audio.released_players
        window.set_flag("storm_over")  # set in the room: the rain stops there and then (heard: the next frame)
        game.step(2)
        assert _state(game) == dry
        game.step(60)
        assert window.audio.released_players == released + 1  # the rain's player stopped (stop_sound), not paused
        window.save_manager.save_game("storm")
        window.set_flag("storm_over", False)  # cleared: it rains again
        game.step(120)
        assert _state(game) == raining
        assert window.save_manager.load_game("storm")  # the save had the storm over
        game.step(2)
        assert window.get_flag("storm_over") and _state(game) == dry

        game.load(f"{hd2d_demo.SCENES}/plain.json")  # left, into a 2D room with the same rain: flag still set
        game.step(1)
        assert window.hd2d_renderer is None and _state(game) == {**dry, "hd2d": False}
        window.set_flag("storm_over", False)
        game.step(120)
        assert _state(game) == {**raining, "hd2d": False}
        window.set_flag("storm_over")
        game.step(2)
        assert _state(game) == {**dry, "hd2d": False}

        game.load(f"{hd2d_demo.SCENES}/start.json")  # entered again with the flag set: no rain from its first frame
        assert _state(game) == dry
        game.step(120)
        assert _state(game) == dry
    finally:
        game.close()
