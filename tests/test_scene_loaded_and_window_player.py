"""#806 E28: a real room load emits ``scene_loaded`` (payload ``scene``: the room file, also after a Continue) once
the room is built and its player placed, and ``window.player`` is that room's player sprite (None in a room without
one)."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Iterator

import pytest

from engine import optional_arcade
from tests._b01_arena import PIC, Arena, close_window, make_window

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")]

HERO = {"id": "hero", "name": "Hero", "tag": "player", "x": 50, "y": 50, "sprite": PIC}
ROCK = {"id": "rock", "name": "Rock", "x": 90, "y": 50, "sprite": PIC}


@pytest.fixture()
def arena(tmp_path: Path) -> Iterator[Arena]:
    window = make_window()
    try:
        yield Arena(window, tmp_path)
    finally:
        close_window(window)


def test_a_room_load_says_so_with_its_player_in_place(arena: Arena) -> None:
    heard: list[tuple[Any, Any]] = []
    arena.window.event_bus.subscribe(
        "scene_loaded", lambda event: heard.append((event.payload.get("scene"), arena.window.player)))
    arena.write_room(HERO, ROCK)
    arena.enter()
    hero = arena.by_id("hero")
    assert heard == [(str(arena.room).replace("\\", "/"), hero)]  # (once, after the player is in the room)
    assert arena.window.player is hero


def test_after_continue_the_event_names_the_room_not_the_save(arena: Arena) -> None:
    arena.write_room(HERO, ROCK)
    arena.enter()
    arena.save("slot1")
    heard: list[Any] = []
    arena.window.event_bus.subscribe("scene_loaded", lambda event: heard.append(event.payload.get("scene")))
    arena.load("slot1")
    assert heard == [str(arena.room).replace("\\", "/")]


def test_after_continue_current_scene_path_is_the_room_not_the_save(arena: Arena) -> None:
    """#745 / #806 E23: after a load, ``current_scene_path`` is the room's path, as a fresh entry gives it (game
    scripts, D1/D2 snapshots and reloads read it); loading again and saving again still work from there."""
    room = str(arena.room).replace("\\", "/")
    arena.write_room(HERO, ROCK)
    arena.enter()
    assert arena.controller.current_scene_path.replace("\\", "/") == room  # (what a fresh entry gives)
    arena.save("slot1")
    for _ in range(2):  # (a second Continue of the same slot: the slot is loaded, never taken for a reload)
        assert arena.load("slot1")
        assert arena.controller.current_scene_path == room
        assert arena.controller.room_path == room
        assert [s.mesh_id for s in arena.sprites()].count("hero") == 1
    assert arena.save("slot2")["meta"]["scene_path"] == room  # (the next save still records the room)
    arena.controller.request_scene_reload()
    assert arena.controller._pending_scene_path == room  # (a reload rebuilds the room, not the save as it was)


def test_a_room_without_a_player_has_none(arena: Arena) -> None:
    arena.write_room(ROCK, name="Empty")
    arena.enter()
    assert arena.window.player is None
