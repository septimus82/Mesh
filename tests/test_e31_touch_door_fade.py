"""E31: with scene_fade_enabled, a door walked into (trigger_on_touch) must finish its fade and change the room once.

Real hidden GameWindow, real scene files, the production SceneTransition behaviour, request_scene_change, the fade
overlay and the window's own on_update. Before the fix every touching frame restarted the fade-out (alpha climbed,
dropped, climbed) so the room never changed, and scene_transition was emitted every frame.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterator

import pytest

from engine import optional_arcade
from tests._b01_arena import Arena, close_window, goblin, hero, hp_of, make_window, set_hp

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")]

DT = 1 / 60


@pytest.fixture()
def arena(tmp_path: Path) -> Iterator[Arena]:
    window = make_window()
    try:
        yield Arena(window, tmp_path)
    finally:
        close_window(window)


def _door(target: Path, **extra: Any) -> dict[str, Any]:
    config = {"target_scene": str(target), "trigger_on_touch": True, "once": False, **extra}
    return {"id": "door", "name": "Door", "x": 50, "y": 50, "sprite": "assets/placeholder.png",
            "behaviours": ["SceneTransition"], "behaviour_config": {"SceneTransition": config}}


def _room(arena: Arena, name: str) -> Path:
    path = arena.root / f"{name}.json"
    path.write_text(json.dumps({"name": name, "schema_version": 1, "version": 1, "layers": [],
                                "entities": [hero(), goblin("gob", 200, 200)]}), encoding="utf-8")
    return path


def _fade(arena: Arena, out_s: float = 0.2, in_s: float = 0.2) -> None:
    cfg = arena.window.engine_config
    cfg.scene_fade_enabled, cfg.scene_fade_out_s, cfg.scene_fade_in_s = True, out_s, in_s


def _walk_into(arena: Arena, *doors: dict[str, Any]) -> list[Any]:
    """The arena room with ``doors`` the (standing) hero overlaps; returns the scene_transition events seen."""
    arena.write_room(hero(), *doors)
    arena.enter()
    seen: list[Any] = []
    arena.window.event_bus.subscribe("scene_transition", seen.append)
    return seen


def _run(arena: Arena, seconds: float) -> list[float]:
    alphas = []
    for _ in range(round(seconds / DT)):
        arena.window.on_update(DT)
        alphas.append(arena.window.transition_fade_overlay.alpha)
    return alphas


def test_a_touch_door_with_the_fade_on_changes_the_room_once_and_fades_in(arena: Arena) -> None:
    other = _room(arena, "hollow")
    seen = _walk_into(arena, _door(other))
    _fade(arena)
    overlay = arena.window.transition_fade_overlay
    alphas = _run(arena, 0.5)
    assert arena.controller.current_scene_path == str(other)
    assert len(seen) == 1  # one crossing, one scene_transition
    assert max(alphas) == 255.0
    peak = alphas.index(255.0)
    assert all(a <= b for a, b in zip(alphas[:peak], alphas[1: peak + 1]))  # climbs to black without a restart
    assert not overlay.is_active and alphas[-1] == 0.0  # and it faded in again
    assert overlay in arena.window.ui_controller.ui_elements  # (the rebuilt UI still holds the same overlay)
    assert not overlay.blocks_input  # (the fade held the player's input while it ran, and lets go)


def test_a_different_target_mid_fade_replaces_the_destination_without_restarting_the_fade(arena: Arena) -> None:
    first, second = _room(arena, "first"), _room(arena, "second")
    _walk_into(arena, _door(first))
    _fade(arena, out_s=0.4)
    alphas = _run(arena, 0.2)
    assert arena.controller.current_scene_path == str(arena.room)
    arena.window.request_scene_change(str(second))  # a menu / Continue style request
    alphas += _run(arena, 0.4)
    assert alphas.index(255.0) <= round(0.4 / DT) + 1  # the first fade went on: black at 0.4 s, not 0.6 s
    assert arena.controller.current_scene_path == str(second)


def test_a_door_does_not_override_a_menu_request_already_fading(arena: Arena) -> None:
    door_target, menu_target = _room(arena, "door_room"), _room(arena, "menu_room")
    arena.write_room(hero())
    arena.enter()
    _fade(arena, out_s=0.4)
    arena.window.request_scene_change(str(menu_target))
    arena.window.set_next_spawn_point(None)
    door = arena.spawn(_door(door_target))
    behaviour = next(b for b in door.mesh_behaviours_runtime if type(b).__name__ == "SceneTransition")
    behaviour._trigger_transition(reason="collision")
    _run(arena, 0.6)
    assert arena.controller.current_scene_path == str(menu_target)


def test_the_player_keeps_hp_through_a_door_that_fades(arena: Arena) -> None:
    other = _room(arena, "hollow")
    _walk_into(arena, _door(other))
    set_hp(arena.by_id("hero"), 7)
    _fade(arena)
    _run(arena, 0.5)
    assert arena.controller.current_scene_path == str(other)
    assert hp_of(arena.by_id("hero")) == 7


def test_a_menu_request_over_a_door_fade_does_not_carry_hp(arena: Arena) -> None:
    door_target, menu_target = _room(arena, "door_room"), _room(arena, "menu_room")
    _walk_into(arena, _door(door_target))
    set_hp(arena.by_id("hero"), 3)
    _fade(arena, out_s=0.4)
    _run(arena, 0.1)
    arena.window.request_scene_change(str(menu_target))
    _run(arena, 0.6)
    assert arena.controller.current_scene_path == str(menu_target)
    assert hp_of(arena.by_id("hero")) == 10  # a new game, not a door: full HP


def test_the_no_fade_door_is_unchanged(arena: Arena) -> None:
    other = _room(arena, "hollow")
    seen = _walk_into(arena, _door(other))
    _run(arena, 0.2)
    assert arena.controller.current_scene_path == str(other)
    assert len(seen) == 1


def test_the_same_request_again_mid_fade_does_not_restart_it(arena: Arena) -> None:
    other = _room(arena, "hollow")
    arena.write_room(hero())
    arena.enter()
    _fade(arena, out_s=0.4)
    arena.window.request_scene_change(str(other))
    alphas = _run(arena, 0.2)
    for _ in range(6):  # (any caller asking again: an event door, a second Continue click)
        arena.window.request_scene_change(str(other))
    alphas += _run(arena, 0.3)
    assert alphas.index(255.0) <= round(0.4 / DT) + 1
    assert arena.controller.current_scene_path == str(other)


def test_walking_back_into_the_same_door_is_a_new_crossing(arena: Arena) -> None:
    other = _room(arena, "hollow")
    seen = _walk_into(arena, _door(other))
    door = next(b for b in arena.by_id("door").mesh_behaviours_runtime if type(b).__name__ == "SceneTransition")
    hero_sprite = arena.by_id("hero")
    for _ in range(5):  # standing in the doorway: asked once
        door.update(DT)
    assert len(seen) == 1
    hero_sprite.center_x += 500  # out of it, then back in (the change was cancelled or superseded)
    door.update(DT)
    hero_sprite.center_x -= 500
    door.update(DT)
    assert len(seen) == 2
