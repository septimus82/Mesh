"""Retry on the game-over screen when the room can't be reloaded (corrupt, missing, invalid file): the F7 check refuses
the reload and keeps the old, player-less room, so the game-over screen comes back (as a respawn that brings no player
back does) and SPACE retries again once the file is fixed. A normal retry still brings the player back. Real hidden
window; the same tick/lifecycle code runs for 2D and HD-2D rooms (no HD-2D branch in either)."""
from __future__ import annotations

from pathlib import Path
from typing import Iterator

import pytest

from engine import optional_arcade
from tests._b01_arena import Arena, close_window, hero, hp_of, make_window

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")]

DT = 1 / 60


@pytest.fixture()
def arena(tmp_path: Path) -> Iterator[Arena]:
    window = make_window()
    window._allow_dispatch_event = True  # (pyglet queues a hidden window's events outside its own loop otherwise)
    window.main_menu_overlay.close()  # (a started game: the menu would take the SPACE)
    try:
        yield Arena(window, tmp_path)
    finally:
        close_window(window)


def _frames(arena: Arena, n: int = 4) -> None:
    for _ in range(n):
        arena.window.on_update(DT)


def _die(arena: Arena) -> None:
    health = next(b for b in arena.by_id("hero").mesh_behaviours_runtime if type(b).__name__ == "Health")
    health.apply_damage(100, source_entity="Goblin")
    assert arena.window.game_over is True


def _press(arena: Arena, name: str) -> None:
    key = getattr(optional_arcade.arcade.key, name)
    arena.window.dispatch_event("on_key_press", key, 0)
    _frames(arena)
    arena.window.dispatch_event("on_key_release", key, 0)
    _frames(arena)


def _retry(arena: Arena) -> None:
    _press(arena, "SPACE")


def _game_over(arena: Arena) -> bool:
    w = arena.window
    return (w.game_over, w.game_over_screen.visible) == (True, True) and arena.controller._find_player_sprite() is None


def test_a_normal_retry_brings_the_player_back(arena: Arena) -> None:
    arena.write_room(hero())
    arena.enter()
    _die(arena)
    _retry(arena)
    player = arena.controller._find_player_sprite()
    assert player is not None and hp_of(player) == 10
    assert (arena.window.game_over, arena.window.game_over_screen.visible) == (False, False)


@pytest.mark.parametrize("breakage", ["corrupt", "missing"])
def test_a_refused_retry_shows_game_over_again_and_works_once_fixed(arena: Arena, breakage: str) -> None:
    good = arena.write_room(hero()).read_text(encoding="utf-8")
    arena.enter()
    _die(arena)
    if breakage == "corrupt":
        arena.room.write_text("{ not json", encoding="utf-8")
    else:
        arena.room.unlink()
    _retry(arena)
    assert _game_over(arena), "a refused retry left the room without a player and no way out"
    assert arena.window.hot_reload_error_visible  # (the refusal's message is up: Esc closes it, as ever)
    _press(arena, "ESCAPE")
    _retry(arena)  # (still broken: still the game-over screen)
    assert _game_over(arena)
    _press(arena, "ESCAPE")
    arena.room.write_text(good, encoding="utf-8")
    _retry(arena)
    player = arena.controller._find_player_sprite()
    assert player is not None and hp_of(player) == 10
    assert (arena.window.game_over, arena.window.game_over_screen.visible) == (False, False)
