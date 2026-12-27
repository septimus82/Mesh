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


def test_one_set_is_built_and_lives_when_the_sprite_is_added(arena: Arena) -> None:
    controller = arena.controller
    sprite = controller._create_sprite(dict(TORCH))
    first = list(sprite.mesh_behaviours_runtime)
    sprite.alpha = 77
    controller.add_sprite_to_layer(sprite, "entities")
    assert sprite.mesh_behaviours_runtime == first and first  # (the very set create_sprite built, never ended)
    assert not sprite._mesh_behaviours_ended and sprite.alpha == 77


def test_an_own_on_destroy_runs_when_the_object_goes_not_when_it_is_made(arena: Arena, monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.behaviours.light_source import LightSource

    calls: list[Any] = []
    real = LightSource.on_destroy
    monkeypatch.setattr(LightSource, "on_destroy", lambda self: (calls.append(self), real(self))[1])
    sprite = arena.spawn(dict(TORCH))
    assert calls == []
    sprite.remove_from_sprite_lists()
    assert len(calls) == 1


def test_behaviours_changed_between_the_two_calls_are_built_again(arena: Arena) -> None:
    controller = arena.controller
    sprite = controller._create_sprite(dict(TORCH))
    assert _lights_of(arena, sprite) == 1
    sprite.mesh_behaviours = []  # (a game that takes the light off before adding the object)
    controller.add_sprite_to_layer(sprite, "entities")
    assert _lights_of(arena, sprite) == 0 and not sprite.mesh_behaviours_runtime
    other = controller._create_sprite(dict(TORCH))
    other.mesh_entity_data["behaviour_config"]["LightSource"]["radius"] = 40.0  # (or its settings)
    controller.add_sprite_to_layer(other, "entities")
    assert _lights_of(arena, other) == 1 and other.mesh_behaviours_runtime[0].config["radius"] == 40.0


def test_a_pond_and_a_fire_stay_when_an_online_window_keeps_the_object_without_them(arena: Arena) -> None:
    """mesh_net's SceneView._keep sets the behaviours to the few it keeps and builds them again (ending nothing)."""
    from engine.environment import environment_of

    arena.write_room(HERO, {"id": "fire", "name": "fire", "x": 90, "y": 50, "sprite": PIC, "behaviours": ["Campfire"]},
                     {"id": "pond", "name": "pond", "x": 120, "y": 50, "sprite": PIC, "behaviours": ["WaterSurface"]})
    arena.enter()
    room = environment_of(arena.window).room
    for mesh_id in ("fire", "pond"):
        sprite = arena.by_id(mesh_id)
        sprite.mesh_behaviours = [b for b in sprite.mesh_behaviours if b in ("Animator",)]
        arena.controller._rebuild_behaviours_for_sprite(sprite)
    assert len(room.campfires) == 1 and len(room.water_bodies) == 1


def test_an_object_taken_out_and_put_back_gets_its_behaviours_anew(arena: Arena) -> None:
    sprite = arena.spawn(dict(TORCH))
    first = list(sprite.mesh_behaviours_runtime)
    sprite.remove_from_sprite_lists()
    assert _lights_of(arena, sprite) == 0
    arena.controller.add_sprite_to_layer(sprite, "entities")
    assert sprite.mesh_behaviours_runtime and all(b not in first for b in sprite.mesh_behaviours_runtime)
    assert _lights_of(arena, sprite) == 1


def test_spawn_effect_leaves_its_effect_on_the_sprite(arena: Arena) -> None:
    from engine.behaviours.effect import effect_of, spawn_effect

    sprite = spawn_effect(arena.window, PIC, 120, 120, frames=1)
    assert sprite is not None
    effect = effect_of(sprite)
    assert effect is not None and effect in sprite.mesh_behaviours_runtime
    assert sum(type(b).__name__ == "Effect" for b in sprite.mesh_behaviours_runtime) == 1
