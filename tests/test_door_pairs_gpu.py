"""D1 in a hidden real game: two doors between the same two rooms, walked through both ways, in a 2D room and an HD-2D room.
The player who comes in by the second door stands beside the second door of the other room, and out by its twin stands
beside the first room's second door (they used to be put at the first pair's spots). Hidden window only. GL-gated: MESH_GL_SMOKE=1."""

from __future__ import annotations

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


def test_a_door_added_to_the_starter_cottage_can_be_used_both_ways(tmp_path: Path) -> None:
    """D2 in the hidden real game: Studio's "Add door to Cottage" (no place given for the far door) in the starter village. The
    player comes in by it and stands on the cottage's floor beside the new door, can walk, and goes back out by the far door
    to the village door. (The far door used to hang outside the house, in the void.)"""
    import json

    from engine import project_ops as ops
    from engine.project_scaffold import create_project
    from engine.studio_project import Project

    root = tmp_path / "game"
    create_project(root, "Village", template_id="hd2d_rpg")
    config = json.loads((root / "config.json").read_text(encoding="utf-8"))
    config.update(width=320, height=200, vsync=False, master_volume=0.0, tour_completed=True)
    (root / "config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    project = Project(root, config["world_file"])
    village_door = (480.0, 320.0)
    project.current = "start"
    with ops.in_project(root):
        project.link_rooms("start", village_door, "cottage")
    project.save()
    (tmp_path / "elsewhere").mkdir()
    with real_game(project, tmp_path / "elsewhere") as game:
        game.enter("start")
        room, x, y = _walk_through(game, village_door)
        assert room.endswith(game.path("cottage").replace("\\", "/")), room
        far = [e for e in ops.entities(project.scene("cottage")) if e.get("tag") == "door"][-1]
        assert abs(x - far["x"]) < NEAR and abs(y - far["y"]) < NEAR, (x, y, far["x"], far["y"])
        world = game.window.hd2d_world
        box = ops.player_box(ops.primary_player_payload(ops.entities(project.scene("cottage"))))
        for what, (px, py) in (("the new door", (far["x"], far["y"])), ("where the player stands", (x, y))):
            fx, fy = (px + box[2]) / 32.0, (py + box[3]) / 32.0
            assert any(world.stand(fx, fy, z, 0.3, 0.19) is not None for z, _s in world.heights_at(fx, fy)), f"no floor under {what}"
        hero = game.player()
        before = (hero.center_x, hero.center_y)
        game.frames(40)
        hero = game.player()
        assert abs(hero.center_x - before[0]) < 2 and abs(hero.center_y - before[1]) < 2, "standing, not sent away or falling"
        room, x, y = _walk_through(game, (far["x"], far["y"]))
        assert room.endswith(game.path("start").replace("\\", "/")) and abs(x - village_door[0]) < NEAR and abs(y - village_door[1]) < NEAR


def test_three_doors_made_without_a_place_into_one_room_each_lead_to_and_from_their_own_place(tmp_path: Path) -> None:
    """Studio never says where the far door goes. Three doors into one room (2D and HD-2D): in by each lands at its own
    arrival spot, and out by its far door leads back to its own spot in the first room."""
    from engine import project_ops as ops

    for hd2d in (False, True):
        base = tmp_path / ("hd2d" if hd2d else "2d")
        base.mkdir()
        project = new_project(base / "game")
        if hd2d:
            first, _kit = project.add_hd2d_room("Yard", 24, 24, outdoor=True)
            cellar, _kit = project.add_hd2d_room("Cellar", 24, 24, outdoor=False)
        else:
            first, cellar = project.start_key(), project.add_room("Cellar")
        near_doors = [(160.0, 320.0), (352.0, 320.0), (544.0, 320.0)]
        with ops.in_project(project.root):
            for at in near_doors:
                project.link_rooms(first, at, cellar)
        project.save()
        (base / "elsewhere").mkdir()

        def spots(room: str) -> list[tuple[float, float]]:
            return [(e["x"], e["y"]) for e in ops.entities(project.scene(room)) if e.get("tag") == "spawn_point"
                    and str(e.get("spawn_id", "")).startswith("from_")]

        def far_doors() -> list[tuple[float, float]]:
            return [(e["x"], e["y"]) for e in ops.entities(project.scene(cellar)) if e.get("tag") == "door"]

        here, there, doors = spots(first), spots(cellar), far_doors()
        assert len(here) == len(there) == len(doors) == 3
        with real_game(project, base / "elsewhere") as game:
            game.enter(first)
            for n, at in enumerate(near_doors):
                room, x, y = _walk_through(game, at)
                assert room.endswith(game.path(cellar).replace("\\", "/")), (hd2d, n, room)
                assert abs(x - there[n][0]) < 40 and abs(y - there[n][1]) < 40, (hd2d, n, "arrival", (x, y), there[n])
                room, x, y = _walk_through(game, doors[n])
                assert room.endswith(game.path(first).replace("\\", "/")), (hd2d, n, room)
                assert abs(x - here[n][0]) < 40 and abs(y - here[n][1]) < 40, (hd2d, n, "back", (x, y), here[n])


def test_the_cottages_front_door_still_works_after_a_new_door_is_added(tmp_path: Path) -> None:
    """In by the village's own door to the Cottage after "Add door to Cottage": the player stays in the Cottage (the new door
    used to stand where the front door's arrival spot is, and sent the player straight out again)."""
    import json

    from engine import project_ops as ops
    from engine.project_scaffold import create_project
    from engine.studio_project import Project

    root = tmp_path / "game"
    create_project(root, "Village", template_id="hd2d_rpg")
    config = json.loads((root / "config.json").read_text(encoding="utf-8"))
    config.update(width=320, height=200, vsync=False, master_volume=0.0, tour_completed=True)
    (root / "config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    project = Project(root, config["world_file"])
    front = next(e for e in ops.entities(project.scene("start")) if e.get("tag") == "door"
                 and e["behaviour_config"]["SceneTransition"]["target_scene"] == "cottage")
    project.current = "start"
    with ops.in_project(root):
        project.link_rooms("start", (900.0, 600.0), "cottage")
    project.save()
    (tmp_path / "elsewhere").mkdir()
    with real_game(project, tmp_path / "elsewhere") as game:
        game.enter("start")
        room, x, y = _walk_through(game, (front["x"], front["y"]))
        assert room.endswith(game.path("cottage").replace("\\", "/")), room
        game.frames(90)
        for dx, dy in ((32.0, 0.0), (0.0, 32.0)):  # (a step right and one down, and back: the front door is up and left)
            hero = game.player()
            home = (hero.center_x, hero.center_y)
            hero.center_x, hero.center_y = home[0] + dx, home[1] + dy
            game.frames(30)
            hero = game.player()
            hero.center_x, hero.center_y = home
            game.frames(30)
        assert str(game.sc.current_scene_path).replace("\\", "/").endswith(game.path("cottage").replace("\\", "/")), "sent out again"
