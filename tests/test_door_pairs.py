"""D1: a second door between the same two rooms led to the FIRST door's arrival spot (both ways), because every pair of rooms
named its spots ``from_<room>``, and the game takes the first spot of a name. A door made again after one was deleted led to the
deleted door's leftover spot the same way. Each door pair now gets a spot name of its own: the first pair keeps ``from_<room>``,
the next ``from_<room>_2``, and a name a creator typed (or a world's start spawn) is never reused."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from engine import authoring
from engine import project_ops as ops
from engine.project_scaffold import create_project
from engine.studio_project import Project

pytestmark = pytest.mark.fast


@pytest.fixture
def game(tmp_path: Path) -> Project:
    root = tmp_path / "game"
    create_project(root, "Game", template_id="blank")
    project = Project(root, json.loads((root / "config.json").read_text(encoding="utf-8"))["world_file"])
    project.add_room("Cellar")
    return project


def _doors(project: Project, room: str, to: str) -> list[dict[str, Any]]:
    return [e for e in ops.entities(project.scene(room)) if e.get("tag") == "door"
            and e["behaviour_config"]["SceneTransition"]["target_scene"] == to]


def _lands(project: Project, door: dict[str, Any]) -> tuple[float, float]:
    """Where the game puts the player who walks through ``door``: the first arrival spot of that name in the target room."""
    config = door["behaviour_config"]["SceneTransition"]
    spot = next(e for e in ops.entities(project.scene(config["target_scene"]))
                if e.get("tag") == "spawn_point" and e.get("spawn_id") == config["spawn_id"])
    return spot["x"], spot["y"]


def _link(project: Project, at_a: tuple[float, float], at_b: tuple[float, float]) -> None:
    project.link_rooms(project.start_key(), at_a, "cellar", at_b)


def test_a_second_door_between_two_rooms_leads_to_its_own_spot_both_ways(game: Project) -> None:
    start = game.start_key()
    _link(game, (200.0, 240.0), (120.0, 240.0))
    _link(game, (600.0, 420.0), (480.0, 240.0))
    first, second = _doors(game, start, "cellar")
    back_first, back_second = _doors(game, "cellar", start)
    assert abs(_lands(game, second)[0] - 480.0) < 100.0, "in by the second door: beside the cellar's second door"
    assert abs(_lands(game, back_second)[0] - 600.0) < 100.0, "out by the second door: beside the village's second door"
    assert abs(_lands(game, first)[0] - 120.0) < 100.0 and abs(_lands(game, back_first)[0] - 200.0) < 100.0
    assert first["behaviour_config"]["SceneTransition"]["spawn_id"] == f"from_{start}", "the first pair keeps its names"
    assert back_first["behaviour_config"]["SceneTransition"]["spawn_id"] == "from_cellar"


def test_a_door_made_again_after_one_was_deleted_does_not_lead_to_the_old_spot(game: Project) -> None:
    start = game.start_key()
    _link(game, (200.0, 240.0), (120.0, 240.0))
    authoring.apply(game, [{"op": "remove_entity", "room": start, "entity_id": _doors(game, start, "cellar")[0]["id"]},
                           {"op": "remove_entity", "room": "cellar", "entity_id": _doors(game, "cellar", start)[0]["id"]}])
    _link(game, (600.0, 420.0), (480.0, 240.0))
    (door,), (back,) = _doors(game, start, "cellar"), _doors(game, "cellar", start)
    assert abs(_lands(game, door)[0] - 480.0) < 100.0 and abs(_lands(game, back)[0] - 600.0) < 100.0


def test_a_spot_a_creator_named_or_a_start_spawn_is_never_reused(game: Project) -> None:
    start = game.start_key()

    def typed(scene: dict[str, Any]) -> dict[str, Any]:
        scene = json.loads(json.dumps(scene))
        scene["entities"].append({"id": "mine", "name": "Mine", "tag": "spawn_point", "spawn_id": "from_cellar", "x": 40.0, "y": 40.0})
        scene["spawns"] = {"from_start": {"x": 1.0, "y": 1.0}, f"from_{start}": {"x": 2.0, "y": 2.0}}
        return scene

    game.edit_scene(typed, start)
    game.edit_scene(typed, "cellar")
    _link(game, (200.0, 240.0), (120.0, 240.0))
    (door,), (back,) = _doors(game, start, "cellar"), _doors(game, "cellar", start)
    assert door["behaviour_config"]["SceneTransition"]["spawn_id"] == f"from_{start}_2"
    assert back["behaviour_config"]["SceneTransition"]["spawn_id"] == "from_cellar_2"
    assert abs(_lands(game, door)[0] - 120.0) < 100.0 and abs(_lands(game, back)[0] - 200.0) < 100.0


def test_undo_and_redo_over_both_rooms_keep_every_pair_apart(game: Project) -> None:
    start = game.start_key()
    _link(game, (200.0, 240.0), (120.0, 240.0))
    _link(game, (600.0, 420.0), (480.0, 240.0))
    game.undo()
    assert len(_doors(game, start, "cellar")) == 1
    game.redo()
    second = _doors(game, start, "cellar")[1]
    assert second["behaviour_config"]["SceneTransition"]["spawn_id"] == f"from_{start}_2"
    game.undo()
    game.undo()
    _link(game, (600.0, 420.0), (480.0, 240.0))
    (door,) = _doors(game, start, "cellar")
    assert door["behaviour_config"]["SceneTransition"]["spawn_id"] == f"from_{start}", "nothing was left behind by the undo"


def test_two_doors_made_by_one_plan_and_by_the_ai_tool_are_apart(game: Project) -> None:
    start = game.start_key()
    authoring.apply(game, [
        {"op": "link_rooms", "key_a": start, "at_a": [200.0, 240.0], "key_b": "cellar", "at_b": [120.0, 240.0]},
        {"op": "link_rooms", "key_a": start, "at_a": [600.0, 420.0], "key_b": "cellar", "at_b": [480.0, 240.0]},
    ])
    second = _doors(game, start, "cellar")[1]
    assert abs(_lands(game, second)[0] - 480.0) < 100.0
