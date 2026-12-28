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


def _own_behaviour(monkeypatch: pytest.MonkeyPatch, calls: list[Any]) -> None:
    """A game's own behaviour: a subclass of the engine's LightSource, defined outside the engine."""
    from engine.behaviours import registry
    from engine.behaviours.light_source import LightSource

    class OwnTorch(LightSource):
        def on_destroy(self) -> None:
            calls.append(self)
            super().on_destroy()

    monkeypatch.setitem(registry.BEHAVIOUR_REGISTRY, "OwnTorch", OwnTorch)
    monkeypatch.setitem(registry._NAME_ALIASES, "owntorch", "OwnTorch")
    monkeypatch.setitem(registry._BEHAVIOUR_INFO, "OwnTorch", registry._BEHAVIOUR_INFO["LightSource"])


def test_what_is_the_engines_own_is_decided_by_where_its_class_is_defined(monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.behaviours.light_source import LightSource
    from engine.scene_controller_parts.entity_factory import is_engines_own

    class Mine(LightSource):  # (a game's subclass of an engine behaviour is the game's own)
        pass

    assert is_engines_own(object.__new__(LightSource)) is True
    assert is_engines_own(object.__new__(Mine)) is False
    assert is_engines_own(object()) is False


def test_the_engines_own_first_set_ends_at_the_add_and_one_torch_takes_one_light(arena: Arena) -> None:
    controller = arena.controller
    sprite = controller._create_sprite(dict(TORCH))
    first = list(sprite.mesh_behaviours_runtime)
    assert _lights_of(arena, sprite) == 1
    controller.add_sprite_to_layer(sprite, "entities")
    assert all(b not in first for b in sprite.mesh_behaviours_runtime) and _lights_of(arena, sprite) == 1


def test_a_games_own_on_destroy_runs_when_the_object_goes_not_when_it_is_made(
        arena: Arena, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[Any] = []
    _own_behaviour(monkeypatch, calls)
    sprite = arena.spawn({**TORCH, "behaviours": ["OwnTorch"], "behaviour_config": {"OwnTorch": {"radius": 120.0}}})
    assert calls == []  # (as on the trunk: the first set of a game's own is not ended at the spawn)
    sprite.remove_from_sprite_lists()
    assert len(calls) == 1


def test_an_object_moved_before_it_is_added_has_its_behaviours_made_where_it_is(arena: Arena) -> None:
    controller = arena.controller
    sprite = controller._create_sprite({**TORCH, "behaviours": ["Wander"], "behaviour_config": {}})
    sprite.center_x, sprite.center_y = 400.0, 300.0
    controller.add_sprite_to_layer(sprite, "entities")
    assert sprite.mesh_behaviours_runtime[0]._origin == (400.0, 300.0)


def test_an_object_that_is_not_there_yet_is_built_when_it_is_added(arena: Arena) -> None:
    """A "Show when" that is false makes none; the room's own way (LiveConditions) adds it later: anew."""
    controller = arena.controller
    sprite = controller._create_sprite(dict(TORCH))
    sprite.mesh_behaviours = []  # (what a game changes before adding)
    controller.add_sprite_to_layer(sprite, "entities")
    assert not sprite.mesh_behaviours_runtime and _lights_of(arena, sprite) == 0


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


def test_an_object_whose_settings_hold_a_live_object_is_made_and_keeps_it(arena: Arena) -> None:
    """A game may hand a behaviour the very sprite it is about; the settings are never copied (a sprite can't be)."""
    hero = arena.by_id("hero")
    sprite = arena.spawn({**TORCH, "behaviour_config": {"LightSource": {"radius": 120.0, "target": hero}}})
    assert sprite is not None and sprite in arena.sprites()
    torch, = sprite.mesh_behaviours_runtime
    assert torch.config["target"] is hero and _lights_of(arena, sprite) == 1


def test_an_object_made_before_a_room_change_and_added_after_it_shines_and_listens(arena: Arena) -> None:
    sprite = arena.controller._create_sprite({
        **TORCH, "behaviours": ["LightSource", "SetGameStateOnEvent"],
        "behaviour_config": {**TORCH["behaviour_config"],
                             "SetGameStateOnEvent": {"event_type": "bell", "inc_counters": {"heard": 1}}}})
    arena.enter()  # (the room is left and built anew: what listened and shone in it has ended)

    def ring() -> float:
        arena.window.event_bus.emit("bell")
        return float(arena.window.game_state_controller.get_counter("heard", 0))

    arena.controller.add_sprite_to_layer(sprite, "entities")
    assert _lights_of(arena, sprite) == 1 and ring() == 1
    sprite.remove_from_sprite_lists()
    assert _lights_of(arena, sprite) == 0 and ring() == 1, "gone: neither"
