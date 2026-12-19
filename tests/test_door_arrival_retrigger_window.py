"""A touch door the player arrives in doesn't take them straight back: in a real hidden GameWindow, real room files, the
production SceneTransition, the window's own on_update and room loads. Two rooms whose arrival spots lie in each other's
doors (north of the spot, its picture reaching into the door's area) used to send the player back and forth every frame;
a save loaded and a respawn there did the same. The doors: tests/test_door_arrival_retrigger.py."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterator

import pytest

from engine import optional_arcade
from tests._b01_arena import PIC, Arena, close_window, hero, make_window

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")]

DT = 1 / 60
SPOT = (200.0, 200.0)  # each room's arrival spot; its door's area is just north of it (the 64 px picture reaches in)


@pytest.fixture()
def arena(tmp_path: Path) -> Iterator[Arena]:
    window = make_window()
    try:
        yield Arena(window, tmp_path)
    finally:
        close_window(window)


def _door(target: Path, spawn: str) -> dict[str, Any]:
    config = {"target_scene": str(target), "spawn_id": spawn, "trigger_on_touch": True, "allow_interact": False,
              "area_width": 76.8, "area_height": 19.2}
    return {"id": "door", "name": "Door", "x": SPOT[0], "y": SPOT[1] + 30.0, "sprite": PIC,
            "behaviours": ["SceneTransition"], "behaviour_config": {"SceneTransition": config}}


def _spot(spawn: str) -> dict[str, Any]:
    return {"id": f"spot_{spawn}", "name": "Arrival", "tag": "spawn_point", "spawn_id": spawn, "x": SPOT[0],
            "y": SPOT[1], "sprite": PIC}


def _rooms(arena: Arena) -> tuple[Path, Path]:
    """The arena room and a second one, each door leading to the other's arrival spot, in front of its door back."""
    other = arena.root / "other.json"
    arena.write_room(hero(), _door(other, "from_arena"), _spot("from_other"))
    other.write_text(json.dumps({"name": "Other", "schema_version": 1, "version": 1, "layers": [],
                                 "entities": [hero(), _door(arena.room, "from_other"), _spot("from_arena")]}),
                     encoding="utf-8")
    return arena.room, other


def _heard(arena: Arena, event_type: str) -> list[Any]:
    heard: list[Any] = []
    arena.window.event_bus.subscribe(event_type, heard.append)
    return heard


def _room(arena: Arena) -> str:
    return Path(str(arena.controller.current_scene_path)).name


def _run(arena: Arena, frames: int) -> list[str]:
    rooms = []
    for _ in range(frames):
        arena.window.on_update(DT)
        rooms.append(_room(arena))
    return rooms


def _in_the_doorway(arena: Arena) -> bool:
    door = next(b for b in arena.by_id("door").mesh_behaviours_runtime if type(b).__name__ == "SceneTransition")
    return door._touching_actor() is arena.by_id("hero")


def _walk_through(arena: Arena) -> None:
    """The hero, out of the arena room's doorway for a frame, walks into it."""
    arena.enter()
    _run(arena, 1)  # (at 50, 50: away from the door)
    arena.place(arena.by_id("hero"), *SPOT)


def test_arriving_in_the_door_back_does_not_send_the_player_back(arena: Arena) -> None:
    _rooms(arena)
    _walk_through(arena)
    crossings = _heard(arena, "scene_transition")
    rooms = _run(arena, 60)
    assert rooms == ["arena.json"] + ["other.json"] * 59  # through once (the next frame loads), and there it stays
    assert len(crossings) == 1
    hero_sprite = arena.by_id("hero")
    assert (hero_sprite.center_x, hero_sprite.center_y) == SPOT and _in_the_doorway(arena)  # (arrived in the door)
    hero_sprite.center_y -= 100  # out of the doorway, then back in: a crossing
    _run(arena, 1)
    hero_sprite.center_y += 100
    assert _run(arena, 3)[-1] == "arena.json" and len(crossings) == 2


def test_a_save_loaded_in_a_doorway_does_not_take_the_door(arena: Arena) -> None:
    _here, other = _rooms(arena)
    _walk_through(arena)
    _run(arena, 5)
    assert _room(arena) == other.name and _in_the_doorway(arena)
    arena.save()
    arena.enter()  # (elsewhere, then Continue)
    assert arena.load()
    assert _room(arena) == other.name and _in_the_doorway(arena)  # restored in the doorway
    crossings = _heard(arena, "scene_transition")
    assert _run(arena, 30) == ["other.json"] * 30 and crossings == []


def test_a_respawn_in_a_doorway_does_not_take_the_door(arena: Arena) -> None:
    cfg = arena.window.engine_config
    cfg.defeat_mode, cfg.respawn_spawn = "respawn", "from_other"
    _rooms(arena)
    arena.enter()
    _run(arena, 1)
    respawned, crossings = _heard(arena, "player_respawned"), _heard(arena, "scene_transition")
    health = next(b for b in arena.by_id("hero").mesh_behaviours_runtime if type(b).__name__ == "Health")
    health.apply_damage(100, source_entity="test")
    rooms = _run(arena, 30)
    assert len(respawned) == 1 and _in_the_doorway(arena)  # back at the spot, in the doorway
    assert rooms == ["arena.json"] * 30 and crossings == []
