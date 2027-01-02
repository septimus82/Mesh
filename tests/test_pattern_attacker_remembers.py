"""An enemy that loses only the SIGHT of its target (a pillar's corner) goes on after them for REMEMBER_S, beginning no blow, and
lets go after that as before: it no longer turns back at every corner (in rooms with pillars it went back and forth for a
whole fight). Their leash, a death or its own hiding are let go at once, as ever. Held against the pillar it reports no speed.
Headless on stand-in sprites, stepped by their own update."""

from __future__ import annotations

from typing import Any

import pytest

from engine.behaviours.pattern_attacker import REMEMBER_S, PatternAttacker
from tests.test_pattern_attacker_pack import DT, Room, _sprite

pytestmark = pytest.mark.fast

BITE = {"name": "bite", "windup_s": 0.3, "recovery_s": 0.4, "damage": 1.0, "start_range": 1.0,
        "area": {"shape": "circle", "reach": 1.0, "radius": 0.75}}
TICKS = round(REMEMBER_S / DT)


def _scene(**config: Any) -> tuple[Room, PatternAttacker]:
    room = Room()
    room.hero.center_x = 0.0
    e = room.enemy("E", 200.0, aggro_range=2000.0, leash_range=2000.0, patterns=[], **config)
    room.update(3)
    assert room.bus.engaged() == ["E"]
    return room, e


def _pillar(room: Room, x: float = 100.0) -> Any:
    pillar = _sprite("Pillar", x, tag="wall")  # (on the line between them: no sight)
    pillar.height = 400.0
    room.window.scene_controller.solid_sprites.append(pillar)
    return pillar


def _types(room: Room) -> list[str]:
    return [e.type for e in room.bus.events]


def test_it_goes_on_after_a_target_it_cannot_see_for_a_second_and_then_lets_go() -> None:
    room, e = _scene()
    room.bus.events.clear()
    pillar = _pillar(room)
    room.update(TICKS)
    assert e.target is not None and "enemy_disengaged" not in _types(room), "a second: still after them"
    room.update(1)
    assert e.target is None and "enemy_disengaged" in _types(room), "then let go, as on trunk"
    assert pillar in room.window.scene_controller.solid_sprites


def test_seen_again_within_the_second_nothing_happened() -> None:
    room, e = _scene()
    room.bus.events.clear()
    pillar = _pillar(room)
    room.update(TICKS - 2)
    room.window.scene_controller.solid_sprites.remove(pillar)
    room.update(TICKS * 3)  # (and it has its whole second again the next time)
    assert e.target is not None and _types(room) == []
    room.window.scene_controller.solid_sprites.append(pillar)
    room.update(TICKS)
    assert e.target is not None


def test_it_begins_no_blow_while_it_cannot_see_them() -> None:
    room = Room()
    room.hero.center_x = 0.0
    e = room.enemy("E", 20.0, aggro_range=2000.0, leash_range=2000.0, patterns=[BITE])
    room.update(1)
    room.bus.events.clear()
    e.run, e.resting = None, type(e.resting)()  # (nothing under way: a bite is due the moment it may)
    _pillar(room, 10.0)
    room.update(TICKS)
    assert "enemy_attack_windup" not in _types(room) and e.target is not None


def test_a_leash_a_death_or_being_hidden_is_let_go_at_once() -> None:
    room, e = _scene()
    e.leash_range = 3.0  # (m: the player, 6.25 m from home, is beyond it)
    room.update(1)
    assert e.target is None, "the leash: no second"
    room, e = _scene()
    room.hero.mesh_behaviours_runtime[0].hp = 0.0
    room.hero.sprite_lists.clear()  # (dead and gone from the room)
    room.update(1)
    assert e.target is None, "a death: no second"


def test_a_packmates_alert_starts_its_memory_afresh() -> None:
    room, e = _scene()
    _pillar(room)
    room.update(TICKS)  # (nearly used up)
    assert e._unseen > 0
    room.window.scene_controller.solid_sprites.clear()
    e.target = None
    assert e.join(room.hero) and e._unseen == 0


def test_held_against_the_pillar_it_reports_no_speed_but_in_sight_it_does() -> None:
    room, e = _scene(speed=96.0)
    room.window.scene_controller.move_entity_with_collision = lambda entity, dx, dy: None  # (held: it goes nowhere)
    e.rest = 0
    room.update(2)
    assert e.body.mesh_velocity_x or e.body.mesh_velocity_y, "seeing them: as ever"
    _pillar(room)
    room.update(5)
    assert e._unseen > 0 and not (e.body.mesh_velocity_x or e.body.mesh_velocity_y), "held and looking: no walk on the spot"


def test_one_that_slides_along_the_pillar_keeps_its_speed() -> None:
    room, e = _scene(speed=96.0)

    def slide(entity: Any, dx: float, dy: float) -> None:
        entity.center_x += dx * 0.1  # (a tenth of its step: it slides along, it is not held)

    room.window.scene_controller.move_entity_with_collision = slide
    e.rest = 0
    _pillar(room)
    room.update(5)
    assert e._unseen > 0 and (e.body.mesh_velocity_x or e.body.mesh_velocity_y), "moving, even slowly: the walk picture shows"
