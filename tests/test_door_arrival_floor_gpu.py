"""G1 (review r1, P2-4) in a real hidden window: a door added on a terrace or on a bridge deck, the way Studio's "Add door
to ..." makes it (the floor's height on the door, and the arrival spot the floor's own: ``Hd2dView.floor_arrival``), brings
the player back onto that floor, standing, and the door doesn't send them away again. The HD-2D room is the floors demo's
crossing (tooling/hd2d_floors_demo.py). The player is moved only by the door. Hidden window only. GL-gated: MESH_GL_SMOKE=1."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from engine import optional_arcade
from engine.hd2d.placement import PIXELS_PER_METRE as M

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
    pytest.mark.filterwarnings("ignore:draw_text is an extremely slow function"),
]

REPO = Path(__file__).resolve().parents[1]
# (a name, the door's spot in metres, the floor it stands on)
VILLAGE_DOORS = [("strip", (20.0, 23.5), None), ("plateau", (12.5, 24.0), None)]  # the template village: the bridge's south strip, a plateau
DOORS = [("terrace", (11.0, 14.5), "crossing/col_platform_west"), ("deck", (16.0, 12.0), "crossing/col_bridge_deck")]
UP = 2.0 * M


def _visits(base: Path, build: Any, doors: list[tuple[str, tuple[float, float], str | None]]) -> dict[str, Any]:
    from engine import authoring
    from engine.studio_hd2d import Hd2dView
    from engine.studio_project import Project
    from tests._real_game import real_game

    root = base / "game"
    build(root)
    config = json.loads((root / "config.json").read_text(encoding="utf-8"))
    config.update(width=320, height=200, vsync=False, master_volume=0.0, tour_completed=True)
    (root / "config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    project = Project(root, config["world_file"])
    cottages = {name: project.add_room(f"Cottage {name}") for name, _door, _floor in doors}
    project.save()
    (base / "elsewhere").mkdir()
    report: dict[str, Any] = {}
    with real_game(project, base / "elsewhere") as game:
        start = project.start_key()
        view: Any = SimpleNamespace(studio=SimpleNamespace(window=game.window, project=project))
        view._feet_below_centre = lambda entity=None: Hd2dView._feet_below_centre(view, entity)
        for name, door, _floor in doors:
            at = (door[0] * M, door[1] * M)
            arrival = Hd2dView.floor_arrival(view, at, UP)
            authoring.apply(project, [{"op": "link_rooms", "key_a": start, "at_a": list(at), "key_b": cottages[name],
                                       "at_b": [320.0, 224.0], "elevation_a": UP, "arrival_a": list(arrival)}])
            project.save()
            game.enter(cottages[name])
            back = next(s for s in game.sc.all_sprites if getattr(s, "mesh_tag", "") == "door")
            hero = game.player()
            hero.center_x, hero.center_y = back.center_x, back.center_y
            for _ in range(120):
                if str(game.sc.current_scene_path).replace("\\", "/").endswith(game.path(start).replace("\\", "/")):
                    break
                game.frames(1)
            hero = game.player()
            arrived = {"elevation": float(hero.mesh_entity_data.get("elevation", 0.0)),
                       "floor": getattr(hero, "mesh_hd2d_floor", None)}  # (at once: not put on a floor a moment later)
            game.frames(40)  # (the door must not send them away again)
            hero = game.player()
            report[name] = {"room": str(game.sc.current_scene_path).replace("\\", "/").endswith(game.path(start).replace("\\", "/")),
                            "elevation": float(hero.mesh_entity_data.get("elevation", 0.0)),
                            "floor": getattr(hero, "mesh_hd2d_floor", None), "arrival": arrival, "door": at, "at_once": arrived}
    return report


def _crossing(root: Path) -> None:
    sys.path.insert(0, str(REPO / "tooling"))
    try:
        import hd2d_floors_demo
    finally:
        sys.path.remove(str(REPO / "tooling"))
    hd2d_floors_demo.build(root)


def _village(root: Path) -> None:
    from engine.project_scaffold import create_project

    create_project(root, "Village", template_id="hd2d_rpg")


@pytest.fixture(scope="module")
def run(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    return _visits(tmp_path_factory.mktemp("g1door"), _crossing, DOORS)


@pytest.fixture(scope="module")
def village(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    return _visits(tmp_path_factory.mktemp("g1village"), _village, VILLAGE_DOORS)


@pytest.mark.parametrize(("name", "_door", "floor"), DOORS)
def test_coming_back_through_a_door_on_a_floor_arrives_on_that_floor(run: dict[str, Any], name: str, _door: Any, floor: str) -> None:
    got = run[name]
    assert got["room"], "back in the room and still there: the door did not fire again"
    assert got["elevation"] == UP and got["floor"] == floor, got
    assert got["at_once"]["elevation"] == UP, got["at_once"]
    assert got["arrival"] != got["door"], "an arrival spot of its own was found on the floor"


@pytest.mark.parametrize(("name", "_door", "_floor"), VILLAGE_DOORS)
def test_a_door_on_a_narrow_floor_brings_the_player_back_onto_it(village: dict[str, Any], name: str, _door: Any,
                                                                _floor: Any) -> None:
    """The bridge's south strip has no free side: the player's feet must land on the door's spot, not half a metre past it."""
    got = village[name]
    assert got["room"] and got["elevation"] == UP and got["floor"] not in (None, "ground"), got
    assert got["at_once"]["elevation"] == UP, got["at_once"]
