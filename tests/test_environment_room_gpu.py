"""TD3-T3b PR3b: a room load frees the last room's own environment layers before the next room's starts empty (hidden
windows; GL-gated: MESH_GL_SMOKE=1).

A 2D room's weather layer (real), water layer and footprint layer (stand-ins that note being freed) belong to the room
shown (``window.environment.room``); entering a room (here the same room again, as Studio's edit reload does) frees each
of them, then ``enter_room`` gives the room a fresh environment. The headless side is tests/test_environment_room.py."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine import optional_arcade, surface_fx
from engine.environment import environment_of

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
    pytest.mark.filterwarnings("ignore:draw_text is an extremely slow function"),
]

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tooling"))
START = "packs/core_regions/scenes/start.json"


def test_a_room_load_frees_the_last_room_s_layers_and_starts_its_environment_empty(tmp_path: Path) -> None:
    from hd2d_demo import HiddenGame

    from engine.project_scaffold import create_project

    project = tmp_path / "Plain"
    create_project(project, "Plain", template_id="blank")
    path = project / START
    scene = json.loads(path.read_text(encoding="utf-8"))
    scene.setdefault("settings", {})["particles"] = [{"preset": "snow", "count": 200}]
    path.write_text(json.dumps(scene, indent=2) + "\n", encoding="utf-8")
    game = HiddenGame(project, size=(640, 360))
    try:
        game.load(START)
        game.step(5)
        last = environment_of(game.window).room
        weather = last.particles
        assert weather is not None and weather.program is not None, "a 2D room's weather layer, on the GPU"
        freed: list[str] = []
        last.water = SimpleNamespace(release=lambda: freed.append("water"))
        surface_fx.add_print(game.window, ((0.0, 0.0, 0.0),) * 4, (0.1, 0.1, 0.1), 0.5, 60.0)
        last.marks.layer = SimpleNamespace(release=lambda: freed.append("marks"))

        game.load(START)  # (the room entered again: a fresh build)
        room = environment_of(game.window).room
        assert weather.program is None and sorted(freed) == ["marks", "water"], "the last room's layers freed"
        assert room is not last and room.water is None and room.marks is None
        assert room.particles is not None and room.particles is not weather, "the room's own weather, built anew"
    finally:
        game.close()
