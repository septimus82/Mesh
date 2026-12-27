"""An object that leaves the room in the middle of play (killed, collected, despawned, deleted) takes what it brought with
it: its light, its campfire, its water and the conversation it was having. They used to stay: a torch went on shining,
and a speaker's box stayed open with nobody left to close it.

Real hidden GameWindow and scene controller (tests/_b01_arena.py), through every way an object is removed.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, Iterator

import pytest

from engine import optional_arcade
from engine.environment import environment_of
from tests._b01_arena import PIC, Arena, close_window, hero, make_window
from tests.test_behaviour_teardown_on_delete_paths import IDS, PATHS

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens real hidden windows: the gpu lane runs this on MESH_GL_SMOKE=1")]


def _kill(_arena: Arena, sprite: Any) -> None:
    sprite.remove_from_sprite_lists()


every_way = pytest.mark.parametrize("remove", [_kill, *PATHS], ids=["killed", *IDS])


@pytest.fixture()
def arena(tmp_path: Path) -> Iterator[Arena]:
    window = make_window()
    try:
        yield Arena(window, tmp_path)
    finally:
        close_window(window)


def _thing(eid: str, behaviour: str, **config: Any) -> dict[str, Any]:
    return {"id": eid, "name": eid, "x": 90, "y": 50, "sprite": PIC, "layer": "entities", "behaviours": [behaviour],
            "behaviour_config": {behaviour: config}}


def _behaviour(arena: Arena, eid: str) -> Any:
    return arena.by_id(eid).mesh_behaviours_runtime[0]


@every_way
def test_its_light_goes_out_and_the_others_stay(arena: Arena, remove: Callable[[Arena, Any], None]) -> None:
    arena.write_room(hero(), _thing("torch", "LightSource", radius=80, flicker_enabled=True, flicker_amount=0.2),
                     _thing("lamp", "LightSource", radius=90, flicker_enabled=True, flicker_amount=0.2))
    arena.enter()
    lighting, lamp = arena.window.lighting, arena.by_id("lamp")
    (out,) = [h.light for h in lighting._dynamic_handles if h.owner is arena.by_id("torch")]
    assert out in lighting._layer._lights and len(lighting._flicker_lights) == 2
    remove(arena, arena.by_id("torch"))
    assert [h.owner for h in lighting._dynamic_handles] == [lamp]
    assert out not in lighting._layer._lights and lighting._dynamic_handles[0].light in lighting._layer._lights
    assert [state.light for state in lighting._flicker_lights] == [lighting._dynamic_handles[0].light]
    lighting.update(0.1, 0.1)


def test_a_light_whose_layer_was_made_anew_goes_out_too(arena: Arena) -> None:
    arena.write_room(hero(), _thing("torch", "LightSource", radius=80))
    arena.enter()
    lighting = arena.window.lighting
    lighting.resize(lighting._width + 10, lighting._height)
    _kill(arena, arena.by_id("torch"))
    assert not lighting._dynamic_handles and not lighting._layer._lights


@every_way
def test_its_campfire_and_its_water_go(arena: Arena, remove: Callable[[Arena, Any], None]) -> None:
    arena.write_room(hero(), _thing("fire", "Campfire"), _thing("fire2", "Campfire"),
                     _thing("puddle", "WaterSurface"), _thing("puddle2", "WaterSurface"))
    arena.enter()
    room = environment_of(arena.window).room
    remove(arena, arena.by_id("fire"))
    remove(arena, arena.by_id("puddle"))
    assert [h.entity.mesh_id for h in room.campfires] == ["fire2"]
    assert [b.entity.mesh_id for b in room.water_bodies] == ["puddle2"]


@every_way
def test_the_talk_it_was_having_is_over(arena: Arena, remove: Callable[[Arena, Any], None]) -> None:
    arena.write_room(hero(), _thing("npc", "Dialogue", dialogue_lines=["Hello.", "Listen."]))
    arena.enter()
    window, ended = arena.window, []
    window.event_bus.subscribe("dialogue_finished", lambda event: ended.append(event.payload["reason"]))
    talk = _behaviour(arena, "npc")
    talk.on_interact(window, arena.by_id("hero"))
    assert window.is_dialogue_active()
    remove(arena, arena.by_id("npc"))
    window.on_update(0.1)
    assert not window.is_dialogue_active()
    assert ended == ["closed"] and not talk._has_played  # (not had to its end)


def test_a_silent_one_leaves_another_speakers_box_open_and_ends_nothing(arena: Arena) -> None:
    arena.write_room(hero(), _thing("npc", "Dialogue", dialogue_lines=["Hello."]), _thing("cat", "Dialogue", dialogue_lines=["Mew."]))
    arena.enter()
    window, ended = arena.window, []
    window.event_bus.subscribe("dialogue_finished", ended.append)
    _behaviour(arena, "npc").on_interact(window, arena.by_id("hero"))
    _kill(arena, arena.by_id("cat"))
    window.on_update(0.1)
    assert window.is_dialogue_active(owner="dialogue::npc") and ended == []


@pytest.mark.parametrize("next_line", ["b", None], ids=["with a next line", "without"])
def test_one_the_players_answer_sends_away_has_been_answered(arena: Arena, next_line: str | None) -> None:
    """A game's own code removes the guard on his answer's event, while the answer is being applied."""
    answer = {"text": "Go", "event": "guard_goes", "set_flags": {"sent": True}, **({"next": next_line} if next_line else {})}
    arena.write_room(hero(), _thing("guard", "Dialogue", dialogue={"start": "a", "nodes": {
        "a": {"text": "Shall I leave?", "choices": [answer]}, "b": {"text": "Bye."}}}))
    arena.enter()
    window, ended = arena.window, []
    guard, talk = arena.by_id("guard"), _behaviour(arena, "guard")
    window.event_bus.subscribe("dialogue_finished", lambda event: ended.append(event.payload["reason"]))
    window.event_bus.subscribe("guard_goes", lambda _event: _kill(arena, guard))
    talk.on_interact(window, arena.by_id("hero"))
    talk._handle_submitted_choice(window.ui_controller.dialogue_box.submit_choice())
    window.on_update(0.1)
    assert not window.is_dialogue_active() and window.get_flag("sent")
    assert ended == ["choice_complete"] and talk._has_played


def test_one_of_a_room_left_before_closes_no_talk_of_the_room_now(arena: Arena) -> None:
    arena.write_room(hero(), _thing("npc", "Dialogue", dialogue_lines=["Hello."]))
    arena.enter()
    old = arena.by_id("npc")
    old.mesh_behaviours_runtime[0].on_interact(arena.window, arena.by_id("hero"))
    arena.enter()
    _behaviour(arena, "npc").on_interact(arena.window, arena.by_id("hero"))
    _kill(arena, old)
    assert arena.window.is_dialogue_active(owner="dialogue::npc")


def test_a_light_that_took_the_last_free_place_goes_out_too(arena: Arena) -> None:
    """One made in play takes the last free place (it no longer builds its behaviours twice, so it has the place itself)."""
    arena.write_room(hero(), _thing("lamp", "LightSource", radius=90))
    arena.enter()
    lighting = arena.window.lighting
    lighting.set_max_dynamic_lights(2)
    torch = arena.spawn(_thing("torch", "LightSource", radius=80))
    assert len(lighting._dynamic_handles) == 2 and torch.mesh_behaviours_runtime[0]._light_handle is not None
    _kill(arena, torch)
    assert [h.owner for h in lighting._dynamic_handles] == [arena.by_id("lamp")]


def test_the_perks_it_was_offering_are_put_away(arena: Arena) -> None:
    arena.write_room(hero(), _thing("shrine", "OfferPerkChoice"))
    arena.enter()
    _behaviour(arena, "shrine").on_interact(arena.window, arena.by_id("hero"))
    assert arena.window.is_dialogue_active()
    _kill(arena, arena.by_id("shrine"))
    assert not arena.window.is_dialogue_active()
