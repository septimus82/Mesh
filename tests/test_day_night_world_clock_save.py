"""DN1 (#806): the day/night hour round-trips a real save and load (hidden GameWindow, the production SaveManager and
the game's own frame: tests/_b01_arena.py). Before DN1 the saved ``time_of_day_hours`` was never read back: a load got
the room's ``time_of_day_hour`` (or whatever the clock said). Fast tests: tests/test_day_night_world_clock.py."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator

import pytest

from engine import optional_arcade
from tests._b01_arena import Arena, close_window, hero, make_window

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")]


@pytest.fixture()
def arena(tmp_path: Path) -> Iterator[Arena]:
    window = make_window()
    try:
        yield Arena(window, tmp_path)
    finally:
        close_window(window)


def _write_room(arena: Arena) -> None:
    arena.room.write_text(json.dumps({
        "name": "Square", "schema_version": 1, "version": 1, "layers": [], "entities": [hero()],
        "settings": {"day_night_enabled": True, "time_of_day_hour": 6, "day_night_cycle_length_seconds": 240},
    }), encoding="utf-8")


def _hours(arena: Arena, hours: float) -> None:
    """The game's own frames: 240 s a day, so 10 s an hour."""
    for _ in range(int(hours * 20)):
        arena.window.on_update(0.5)


@pytest.mark.parametrize("world_clock", [False, True])
def test_a_load_brings_the_saved_hour_back(arena: Arena, world_clock: bool) -> None:
    arena.window.engine_config.day_night_world_clock = world_clock
    _write_room(arena)
    arena.enter()
    clock = arena.window.day_night
    assert clock.hour == pytest.approx(6.0)
    _hours(arena, 3)
    assert clock.hour == pytest.approx(9.0)
    saved = arena.save()
    assert saved["game_state"]["variables"]["time_of_day_hours"] == pytest.approx(9.0)

    _hours(arena, 4)
    arena.enter()  # the room again: without a world clock its hour resets the clock, with one it doesn't
    assert clock.hour == pytest.approx(13.0 if world_clock else 6.0)
    clock.held = True  # a story hold when the player loads
    assert arena.load()  # Continue: the state, then the saved room a frame later
    assert clock.hour == pytest.approx(9.0)  # the save's hour, not the room's 06:00 (nor 13:00)
    assert clock.held is False
    _hours(arena, 1)
    assert clock.hour == pytest.approx(10.0)
    assert arena.window.game_state_controller.get_var("time_of_day_hours") == pytest.approx(10.0)


def test_a_save_made_during_a_hold_loads_at_the_held_hour_and_running(arena: Arena) -> None:
    arena.window.engine_config.day_night_world_clock = True
    _write_room(arena)
    arena.enter()
    clock = arena.window.day_night
    _hours(arena, 2)
    clock.held = True
    _hours(arena, 5)
    assert clock.hour == pytest.approx(8.0)  # held: no time passed
    arena.save()
    clock.held = False
    _hours(arena, 1)
    assert clock.hour == pytest.approx(9.0)  # released: no jump
    assert arena.load()
    assert clock.hour == pytest.approx(8.0) and clock.held is False


@pytest.mark.parametrize("world_clock", [False, True])
def test_an_older_save_without_an_hour_loads_the_clock_running(arena: Arena, world_clock: bool) -> None:
    """A save from before DN1 has no ``time_of_day_hours``: loading it while a story holds the clock lets the hold go
    (the load keeps the session, so the room entry alone wouldn't)."""
    arena.window.engine_config.day_night_world_clock = world_clock
    _write_room(arena)
    arena.enter()
    _hours(arena, 1)  # (the game's frames write time_of_day_hours: a save straight after entering has none yet)
    older = arena.save()
    assert older["game_state"]["variables"].pop("time_of_day_hours") == pytest.approx(7.0)  # then made an older save
    arena.slot().write_text(json.dumps(older), encoding="utf-8")
    clock = arena.window.day_night
    clock.held = True
    assert arena.load()
    assert clock.held is False
    before = clock.hour
    _hours(arena, 1)
    assert clock.hour == pytest.approx((before + 1.0) % 24.0)
