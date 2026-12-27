"""An object a game makes in play (create_sprite, then add_sprite_to_layer) has one set of behaviours, not two."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Iterator

import pytest

from engine import optional_arcade
from tests._b01_arena import PIC, Arena, close_window, make_window

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="real-window test is opt-in (set MESH_GL_SMOKE=1)")]

HERO = {"id": "hero", "name": "Hero", "tag": "player", "x": 50, "y": 50, "sprite": PIC,
        "behaviours": ["Health"], "behaviour_config": {"Health": {"max_hp": 10, "hp": 10}}}
TORCH = {"name": "Torch", "x": 200, "y": 200, "sprite": PIC, "layer": "entities", "behaviours": ["LightSource"],
         "behaviour_config": {"LightSource": {"radius": 120.0}}}


@pytest.fixture()
def arena(tmp_path: Path) -> Iterator[Arena]:
    window = make_window()
    try:
        arena = Arena(window, tmp_path)
        arena.write_room(HERO)
        arena.enter()
        yield arena
    finally:
        close_window(window)


def _lights_of(arena: Arena, sprite: Any) -> int:
    return sum(1 for handle in arena.window.lighting._dynamic_handles if handle.owner is sprite)


def test_a_torch_made_in_play_takes_one_light(arena: Arena) -> None:
    assert arena.window.lighting is not None
    sprite = arena.spawn(dict(TORCH))
    assert _lights_of(arena, sprite) == 1
    sprite.remove_from_sprite_lists()
    assert _lights_of(arena, sprite) == 0


def test_the_first_set_is_ended_when_the_sprite_is_added(arena: Arena) -> None:
    ended: list[Any] = []
    controller = arena.controller
    sprite = controller._create_sprite(dict(TORCH))
    first = list(sprite.mesh_behaviours_runtime)
    for behaviour in first:
        setattr(behaviour, "on_destroy", lambda b=behaviour: ended.append(b))
    sprite.alpha = 77
    controller.add_sprite_to_layer(sprite, "entities")
    assert ended == first
    assert sprite.mesh_behaviours_runtime and all(b not in first for b in sprite.mesh_behaviours_runtime)
    assert sprite.alpha == 77  # (what a caller sets on the sprite between the two calls stays)


def test_spawn_effect_leaves_its_effect_on_the_sprite(arena: Arena) -> None:
    from engine.behaviours.effect import effect_of, spawn_effect

    sprite = spawn_effect(arena.window, PIC, 120, 120, frames=1)
    assert sprite is not None
    effect = effect_of(sprite)
    assert effect is not None and effect in sprite.mesh_behaviours_runtime
    assert sum(type(b).__name__ == "Effect" for b in sprite.mesh_behaviours_runtime) == 1
