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


def test_a_room_without_a_player_has_none(arena: Arena) -> None:
    arena.write_room(ROCK, name="Empty")
    arena.enter()
    assert arena.window.player is None
