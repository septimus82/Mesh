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

pytestmark = pytest.mark.fast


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


def test_a_guess_in_a_wall_moves_to_the_nearest_spot(tmp_path: Path) -> None:
    project = _room(tmp_path)
    scene = project.scene("cellar")
    player = ops.primary_player_payload(ops.entities(scene))
    guess = (float(player["x"]) + 128.0, float(player["y"]) + 96.0)
    wall = {"id": "wall", "name": "Wall", "x": guess[0], "y": guess[1], "solid": True, "sprite": "assets/sprites/starter_sign.png"}
    spot = ops._door_spot({**scene, "entities": [*scene["entities"], wall]}, "Cellar")
    assert spot != guess and abs(spot[0] - guess[0]) + abs(spot[1] - guess[1]) <= 96.0, spot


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


def test_the_ai_and_command_line_path_gets_the_same_guess(tmp_path: Path) -> None:
    project = _room(tmp_path)
    authoring.apply(project, [{"op": "link_rooms", "key_a": project.start_key(), "at_a": [200.0, 240.0], "key_b": "cellar"}])
    player = ops.primary_player_payload(ops.entities(project.scene("cellar")))
    assert _door_and_arrival(project, "cellar", project.start_key())[0] == (float(player["x"]) + 128.0, float(player["y"]) + 96.0)
