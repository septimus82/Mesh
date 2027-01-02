"""D2: Studio's "Add door to <room>" put the far room's door where its player starts plus 128 / 96 px without asking whether
anyone can stand there: in the starter village's Cottage that is outside the house, in the void, out of reach, and its arrival
spot too. The guess is now made in ``project_ops`` (``link_rooms`` with no ``at_b``; Studio, the AI and the command line all
get it): the nearest spot where the player can stand and walk to, for the door and its arrival spot. Where today's guess is
good the door stays exactly there; with no good spot the creator is told."""

from __future__ import annotations

import json
from pathlib import Path
from types import MethodType, SimpleNamespace
from typing import Any

import pytest

from engine import authoring
from engine import project_ops as ops
from engine.hd2d.world import NAV_HALF
from engine.project_scaffold import create_project
from engine.studio import Studio
from engine.studio_project import Project


def _project(root: Path, template: str) -> Project:
    create_project(root, "Game", template_id=template)
    return Project(root, json.loads((root / "config.json").read_text(encoding="utf-8"))["world_file"])


def _door_and_arrival(project: Project, room: str, to: str) -> tuple[tuple[float, float], tuple[float, float]]:
    scene = project.scene(room)
    door = [e for e in ops.entities(scene) if e.get("tag") == "door"
            and e["behaviour_config"]["SceneTransition"]["target_scene"] == to][-1]  # (the newest)
    spot = [e for e in ops.entities(scene) if e.get("tag") == "spawn_point" and e["spawn_id"].startswith("from_" + to)][-1]
    return (door["x"], door["y"]), (spot["x"], spot["y"])


def _player_can_stand(project: Project, room: str, at: tuple[float, float]) -> bool:
    """Independent of the code under test: the room's own collision world, asked where the player's feet would be."""
    scene = project.scene(room)
    box = ops.player_box(ops.primary_player_payload(ops.entities(scene)))
    world = ops._hd2d_world(scene)
    fx, fy = (at[0] + box[2]) / 32.0, (at[1] + box[3]) / 32.0
    return any(world.stand(fx, fy, z, *NAV_HALF) is not None for z, _s in world.heights_at(fx, fy))


@pytest.mark.integration  # (a project scaffolded on disk)
def test_add_door_to_the_cottage_puts_the_door_and_its_arrival_spot_on_the_floor(tmp_path: Path) -> None:
    project = _project(tmp_path / "game", "hd2d_rpg")
    studio: Any = SimpleNamespace(project=project, hd2d=SimpleNamespace(floor_arrival=lambda at, up: at), _say=lambda *a, **k: None,
                                  _after_change=lambda *a: None)
    studio.add_door_to = MethodType(Studio.add_door_to, studio)
    project.edit_scene(lambda s: s, "start")
    project.current = "start"
    with ops.in_project(project.root):
        studio.add_door_to("cottage", (900.0, 600.0))
        door, arrival = _door_and_arrival(project, "cottage", "start")
        assert _player_can_stand(project, "cottage", door), door
        assert _player_can_stand(project, "cottage", arrival), arrival


def _room(tmp_path: Path, wall_at: tuple[int, int] | None = None) -> Project:
    project = _project(tmp_path / "game", "blank")
    project.add_room("Cellar")
    return project


@pytest.mark.integration  # (a project scaffolded on disk)
def test_a_guess_that_is_good_stays_exactly_where_it_was(tmp_path: Path) -> None:
    project = _room(tmp_path)
    scene = project.scene("cellar")
    player = ops.primary_player_payload(ops.entities(scene))
    guess = (float(player["x"]) + 128.0, float(player["y"]) + 96.0)
    assert ops._door_spot(scene, "Cellar") == guess
    project.link_rooms(project.start_key(), (200.0, 240.0), "cellar")
    assert _door_and_arrival(project, "cellar", project.start_key())[0] == guess


def _walled(scene: dict[str, Any], around: tuple[float, float], ring: int) -> dict[str, Any]:
    wall = {"name": "Wall", "solid": True, "sprite": "assets/sprites/starter_sign.png"}
    cells = [(a, b) for a in range(-ring, ring + 1) for b in range(-ring, ring + 1) if max(abs(a), abs(b)) == ring]
    return {**scene, "entities": [*scene["entities"], *({**wall, "id": f"w{i}", "x": around[0] + a * 32, "y": around[1] + b * 32}
                                                        for i, (a, b) in enumerate(cells))]}


@pytest.mark.integration  # (a project scaffolded on disk)
def test_a_guess_in_a_wall_moves_to_the_nearest_spot(tmp_path: Path) -> None:
    project = _room(tmp_path)
    scene = project.scene("cellar")
    player = ops.primary_player_payload(ops.entities(scene))
    guess = (float(player["x"]) + 128.0, float(player["y"]) + 96.0)
    wall = {"id": "wall", "name": "Wall", "x": guess[0], "y": guess[1], "solid": True, "sprite": "assets/sprites/starter_sign.png"}
    spot = ops._door_spot({**scene, "entities": [*scene["entities"], wall]}, "Cellar")
    assert spot != guess and abs(spot[0] - guess[0]) + abs(spot[1] - guess[1]) <= 96.0, spot


@pytest.mark.integration  # (a project scaffolded on disk)
def test_a_player_who_starts_shut_in_on_purpose_still_gets_the_usual_guess_and_nothing_good_is_refused_for_being_out_of_reach(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A cell, a boat or a lever: the player starts walled in, yet the usual guess (on good ground outside) stays; when the guess
    is bad the nearest good spot is taken even though the player can't walk there now; and when the walk is too long to
    be told, a good spot is not refused for that."""
    project = _room(tmp_path)
    scene = project.scene("cellar")
    player = ops.primary_player_payload(ops.entities(scene))
    start = (float(player["x"]), float(player["y"]))
    guess = (start[0] + 128.0, start[1] + 96.0)
    shut_in = _walled(scene, start, 1)
    assert ops._door_spot(shut_in, "Cellar") == guess
    wall = {"id": "wall", "name": "Wall", "x": guess[0], "y": guess[1], "solid": True, "sprite": "assets/sprites/starter_sign.png"}
    both = {**shut_in, "entities": [*shut_in["entities"], wall]}
    assert ops._door_spot(both, "Cellar") != guess
    monkeypatch.setattr(ops._Walk, "LIMIT", 3)  # (the walk can't be followed far enough to tell)
    open_room = {**scene, "entities": [*scene["entities"], wall]}
    assert ops._door_spot(open_room, "Cellar") != guess


@pytest.mark.integration  # (a project scaffolded on disk)
def test_a_room_with_no_spot_that_holds_the_player_is_refused(tmp_path: Path) -> None:
    project = _room(tmp_path)
    scene = project.scene("cellar")
    player = ops.primary_player_payload(ops.entities(scene))
    guess = (float(player["x"]) + 128.0, float(player["y"]) + 96.0)
    full = scene
    for ring in range(0, 11):
        full = _walled(full, guess, ring) if ring else {**full, "entities": [*full["entities"], {
            "id": "w_mid", "name": "Wall", "x": guess[0], "y": guess[1], "solid": True, "sprite": "assets/sprites/starter_sign.png"}]}
    with pytest.raises(ops.OpError, match="no clear spot"):
        ops._door_spot(full, "Cellar")


@pytest.mark.integration  # (a project scaffolded on disk)
def test_the_ai_and_command_line_path_gets_the_same_guess(tmp_path: Path) -> None:
    project = _room(tmp_path)
    authoring.apply(project, [{"op": "link_rooms", "key_a": project.start_key(), "at_a": [200.0, 240.0], "key_b": "cellar"}])
    player = ops.primary_player_payload(ops.entities(project.scene("cellar")))
    assert _door_and_arrival(project, "cellar", project.start_key())[0] == (float(player["x"]) + 128.0, float(player["y"]) + 96.0)


def _apart(points: list[tuple[float, float]], what: str) -> None:
    for n, a in enumerate(points):
        for b in points[n + 1:]:
            assert abs(a[0] - b[0]) >= 64.0 or abs(a[1] - b[1]) >= 64.0, (what, a, b)


@pytest.mark.integration  # (a project scaffolded on disk)
def test_doors_made_without_a_place_into_one_room_stand_and_arrive_apart_and_off_the_players_start(tmp_path: Path) -> None:
    """Studio never says where the far door goes: three doors into one room must not stack on one spot, nor on the player's start."""
    project = _room(tmp_path)
    start = project.start_key()
    for at in ((200.0, 240.0), (400.0, 240.0), (600.0, 240.0)):
        with ops.in_project(project.root):
            project.link_rooms(start, at, "cellar")
    scene = project.scene("cellar")
    player = ops.primary_player_payload(ops.entities(scene))
    doors = [(e["x"], e["y"]) for e in ops.entities(scene) if e.get("tag") == "door"]
    arrivals = [(e["x"], e["y"]) for e in ops.entities(scene) if e.get("tag") == "spawn_point" and e["spawn_id"].startswith("from_")]
    assert len(doors) == len(arrivals) == 3
    _apart([*doors, (player["x"], player["y"])], "door or start")
    _apart(arrivals, "arrival spots")
    for door in doors:
        _apart([door, *arrivals], "a door and an arrival spot")


@pytest.mark.integration  # (a project scaffolded on disk)
def test_the_cottages_new_door_leaves_the_front_doors_arrival_spot_alone(tmp_path: Path) -> None:
    project = _project(tmp_path / "game", "hd2d_rpg")
    project.current = "start"
    with ops.in_project(project.root):
        project.link_rooms("start", (900.0, 600.0), "cottage")
    scene = project.scene("cottage")
    front = [(e["x"], e["y"]) for e in ops.entities(scene) if e.get("tag") == "spawn_point" and e["spawn_id"] == "from_start"]
    new_door, new_arrival = _door_and_arrival(project, "cottage", "start")
    player = ops.primary_player_payload(ops.entities(scene))
    assert front and new_door not in front
    for other in (*front, (player["x"], player["y"])):
        _apart([other, new_door], "front arrival or start, new door")
    for door in (e for e in ops.entities(scene) if e.get("tag") == "door" and (e["x"], e["y"]) != new_door):
        _apart([(door["x"], door["y"]), new_arrival], "the front door, the new arrival spot")


def _wall(i: int, x: float, y: float) -> dict[str, Any]:
    return {"id": f"x{i}", "name": "Wall", "x": x, "y": y, "solid": True, "sprite": "assets/sprites/starter_sign.png"}


@pytest.mark.integration  # (a project scaffolded on disk)
def test_a_spot_the_player_cannot_walk_to_is_passed_over_for_the_door_and_for_its_arrival_spot(tmp_path: Path) -> None:
    """(Each fails if the walk always says 'reachable', or if the door's arrival spot is left out of it.) The guess itself is
    walled, so the nearest good ground is, first, a pocket of floor shut in by walls round it, and then, second, ground
    whose arrival spot lies beyond a wall right across the room."""
    project = _room(tmp_path)
    scene = project.scene("cellar")
    player = ops.primary_player_payload(ops.entities(scene))
    start = (float(player["x"]), float(player["y"]))
    guess = (start[0] + 128.0, start[1] + 96.0)
    box = ops.player_box(player)

    def reached(room: dict[str, Any], spot: tuple[float, float]) -> bool | None:
        return ops._Walk(room, box, ops.build_nav_grid_from_scene_payload(room), None, start).reaches(*spot)

    pocket = _walled(scene, guess, 2)
    pocket["entities"].append(_wall(99, *guess))
    door = ops._door_spot(pocket, "Cellar")
    assert door != guess and reached(pocket, door) is True, f"a pocket the player can't walk into: {door}"

    line = {**scene, "entities": [*scene["entities"], _wall(98, *guess),
                                  *(_wall(n, 16.0 + 32.0 * n, guess[1] + 64.0) for n in range(20))]}
    door = ops._door_spot(line, "Cellar")
    arrival = ops._arrival_spot(line, *door)
    assert reached(line, door) is True and reached(line, arrival) is True, f"door {door}, its arrival {arrival}"
