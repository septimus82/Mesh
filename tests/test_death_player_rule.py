"""The player's death is recognised by the engine's one player rule (tag in any case, or a PlayerController), not by
the exact tag "player": a "Player"-tagged or controller-only player that dies reaches the game-over screen (or
respawns under defeat_mode "respawn"), and a non-player's death never does. Real hidden window, real Health death."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Iterator

import pytest

from engine import optional_arcade
from tests._b01_arena import PIC, Arena, close_window, goblin, make_window

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")]


def _hero(tag: str | None, controller: bool) -> dict[str, Any]:
    out: dict[str, Any] = {"id": "hero", "name": "Hero", "x": 50, "y": 50, "sprite": PIC,
                           "behaviours": ["PlayerController", "Health"] if controller else ["Health"],
                           "behaviour_config": {"Health": {"max_hp": 10, "hp": 10}}}
    if tag is not None:
        out["tag"] = tag
    return out


@pytest.fixture()
def arena(tmp_path: Path) -> Iterator[Arena]:
    window = make_window()
    try:
        yield Arena(window, tmp_path)
    finally:
        close_window(window)


def _kill(arena: Arena, mesh_id: str) -> None:
    health = next(b for b in arena.by_id(mesh_id).mesh_behaviours_runtime if type(b).__name__ == "Health")
    health.apply_damage(100, source_entity="Goblin")


PLAYERS = [("Player", False), ("PLAYER ", False), (None, True), ("hero", True)]


@pytest.mark.parametrize(("tag", "controller"), PLAYERS)
def test_a_player_by_the_engines_rule_reaches_game_over(arena: Arena, tag: str | None, controller: bool) -> None:
    arena.write_room(_hero(tag, controller))
    arena.enter()
    _kill(arena, "hero")
    window = arena.window
    assert (window.game_over, window.paused, window.game_over_screen.visible) == (True, True, True)


@pytest.mark.parametrize(("tag", "controller"), PLAYERS)
def test_a_player_by_the_engines_rule_respawns(arena: Arena, tag: str | None, controller: bool) -> None:
    arena.window.engine_config.defeat_mode = "respawn"
    arena.write_room(_hero(tag, controller))
    arena.enter()
    _kill(arena, "hero")
    for _ in range(30):
        arena.window.on_update(1 / 60)
    assert arena.window.game_over is False
    assert arena.controller._find_player_sprite() is not None


def test_a_non_player_death_is_not_game_over(arena: Arena) -> None:
    arena.write_room(_hero("player", True), goblin("gob", 90, 50))
    arena.enter()
    _kill(arena, "gob")
    assert (arena.window.game_over, arena.window.game_over_screen.visible) == (False, False)


def test_a_second_player_controller_sprite_dying_is_not_game_over(arena: Arena) -> None:
    twin = {**_hero("escort", True), "id": "twin", "name": "Twin", "x": 90}
    arena.write_room(_hero("player", True), twin)
    arena.enter()
    _kill(arena, "twin")
    assert (arena.window.game_over, arena.window.game_over_screen.visible) == (False, False)
    _kill(arena, "hero")
    assert arena.window.game_over is True


@pytest.mark.parametrize("respawn", [False, True])
def test_a_second_sprite_tagged_player_dying_is_not_game_over(arena: Arena, respawn: bool) -> None:
    # (the primary is the real finder's pick: the first sprite tagged "player" in the room's order, here "hero")
    arena.window.engine_config.defeat_mode = "respawn" if respawn else "game_over"
    arena.write_room(_hero("player", True), {**_hero("player", False), "id": "twin", "name": "Twin", "x": 90})
    arena.enter()
    assert arena.controller._find_player_sprite() is arena.by_id("hero")
    _kill(arena, "twin")
    assert (arena.window.game_over, arena.window.game_over_screen.visible) == (False, False)
    assert arena.controller._pending_scene_path is None
    _kill(arena, "hero")
    for _ in range(30):
        arena.window.on_update(1 / 60)
    assert (arena.window.game_over is True) == (not respawn)
