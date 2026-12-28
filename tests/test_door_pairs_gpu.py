"""D1 in a hidden real game: two doors between the same two rooms, walked through both ways, in a 2D room and an HD-2D room.
The player who comes in by the second door stands beside the second door of the other room, and out by its twin stands
beside the first room's second door (they used to be put at the first pair's spots). Hidden window only. GL-gated: MESH_GL_SMOKE=1."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from engine import optional_arcade
from tests._real_game import new_project, real_game

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
    pytest.mark.filterwarnings("ignore:draw_text is an extremely slow function"),
]

FIRST = ((160.0, 320.0), (160.0, 320.0))  # (the door in the first room, the door in the other)
SECOND = ((480.0, 160.0), (480.0, 320.0))
NEAR = 130.0  # px: "beside" a door (its arrival spot is 96 px away)


def _walk_through(game: Any, door: tuple[float, float]) -> tuple[str, float, float]:
    """Put the player on the door at ``door`` of this room and let the game take them through: (room file, x, y) on arrival."""
    start = str(game.sc.current_scene_path)
    sprite = min((s for s in game.sc.all_sprites if getattr(s, "mesh_tag", "") == "door"),
                 key=lambda s: abs(s.center_x - door[0]) + abs(s.center_y - door[1]))
    hero = game.player()
    hero.center_x, hero.center_y = sprite.center_x, sprite.center_y
    for _ in range(120):
        game.frames(1)
        if str(game.sc.current_scene_path) != start:
            break
    game.frames(2)
    hero = game.player()
    return str(game.sc.current_scene_path).replace("\\", "/"), hero.center_x, hero.center_y


def _journey(base: Path, hd2d: bool) -> dict[str, tuple[str, float, float]]:
    from engine import authoring

    project = new_project(base / "game")
    if hd2d:  # (two HD-2D rooms, 24 m square, as Studio makes them)
        first, _kit = project.add_hd2d_room("Yard", 24, 24, outdoor=True)
        cellar, _kit = project.add_hd2d_room("Cellar", 24, 24, outdoor=False)
    else:
        first, cellar = project.start_key(), project.add_room("Cellar")
    changes = [{"op": "link_rooms", "key_a": first, "at_a": list(a), "key_b": cellar, "at_b": list(b)} for a, b in (FIRST, SECOND)]
    authoring.apply(project, [{"room": first, **c} for c in changes])
    project.save()
    (base / "elsewhere").mkdir()
    out: dict[str, tuple[str, float, float]] = {}
    with real_game(project, base / "elsewhere") as game:
        game.enter(first)
        out["in_first"] = _walk_through(game, FIRST[0])
        out["back_first"] = _walk_through(game, FIRST[1])
        out["in_second"] = _walk_through(game, SECOND[0])
        out["back_second"] = _walk_through(game, SECOND[1])
        out["cellar_path"] = (game.path(cellar).replace("\\", "/"), 0.0, 0.0)
        out["first_path"] = (game.path(first).replace("\\", "/"), 0.0, 0.0)
    return out


@pytest.fixture(scope="module", params=["2d", "hd2d"])
def journey(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> dict[str, tuple[str, float, float]]:
    return _journey(tmp_path_factory.mktemp(f"d1{request.param}"), request.param == "hd2d")


def _beside(got: tuple[str, float, float], room: str, door: tuple[float, float]) -> bool:
    return got[0].endswith(room) and abs(got[1] - door[0]) < NEAR and abs(got[2] - door[1]) < NEAR


def test_in_and_out_by_the_first_pair(journey: dict[str, tuple[str, float, float]]) -> None:
    assert _beside(journey["in_first"], journey["cellar_path"][0], FIRST[1]), journey["in_first"]
    assert _beside(journey["back_first"], journey["first_path"][0], FIRST[0]), journey["back_first"]


def test_in_and_out_by_the_second_pair(journey: dict[str, tuple[str, float, float]]) -> None:
    assert _beside(journey["in_second"], journey["cellar_path"][0], SECOND[1]), journey["in_second"]
    assert _beside(journey["back_second"], journey["first_path"][0], SECOND[0]), journey["back_second"]
