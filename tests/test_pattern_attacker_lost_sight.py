"""An enemy that loses sight of its target lets it go and walks home; it notices nobody for LOST_SIGHT_S then, so it doesn't come
back the moment it sees the player from a step nearer home (9 of 80 random rooms with pillars: it went back and forth at a
pillar's corner for the whole fight). A hit on it ends that at once; a target let go for its leash or its death isn't waited for.
Headless on stand-in sprites, stepped by their own update."""

from __future__ import annotations

from typing import Any

import pytest

from engine.behaviours.pattern_attacker import LOST_SIGHT_S, PatternAttacker
from tests.test_pattern_attacker_pack import DT, Room, _sprite

pytestmark = pytest.mark.fast


def _scene(**config: Any) -> tuple[Room, PatternAttacker]:
    room = Room()
    room.hero.center_x = 0.0
    e = room.enemy("E", 200.0, aggro_range=2000.0, leash_range=2000.0, patterns=[], **config)
    room.update(3)
    assert room.bus.engaged() == ["E"]
    return room, e


def _pillar(room: Room) -> Any:
    pillar = _sprite("Pillar", 100.0, tag="wall")  # (between them: the line of sight is blocked)
    pillar.height = 400.0
    room.window.scene_controller.solid_sprites.append(pillar)
    return pillar


def _kinds(room: Room) -> list[str]:
    return [e.type for e in room.bus.events if e.type in ("enemy_engaged", "enemy_disengaged")]


def test_it_notices_nobody_for_a_while_after_losing_sight_then_comes_back() -> None:
    room, e = _scene()
    pillar = _pillar(room)
    room.update(2)
    assert e.target is None and _kinds(room)[-1] == "enemy_disengaged"
    room.window.scene_controller.solid_sprites.remove(pillar)  # (a step nearer home, and the player is in sight again)
    room.update(int(LOST_SIGHT_S / DT) - 4)
    assert e.target is None, "not yet: it walks home"
    room.update(8)
    assert e.target is not None and _kinds(room)[-1] == "enemy_engaged", "and after a while it sees him again"


def test_a_hit_on_its_way_home_turns_it_at_once() -> None:
    room, e = _scene()
    pillar = _pillar(room)
    room.update(2)
    room.window.scene_controller.solid_sprites.remove(pillar)
    room.update(4)
    assert e.target is None
    health = e.entity.mesh_behaviours_runtime[0]
    health.hp -= 1.0  # (the player's blow)
    room.update(1)
    assert e.target is not None, "hit: it turns at once"


def test_a_target_let_go_for_its_leash_is_not_waited_for() -> None:
    room, e = _scene()
    e.leash_range = 3.0  # (m: the player at 6.25 m from home is beyond it)
    room.update(2)
    assert e.target is None
    e.leash_range = 2000.0
    room.update(2)
    assert e.target is not None, "back within the leash: it engages at once, as before"


def test_someone_close_and_in_sight_is_noticed_at_once_whatever_it_just_lost() -> None:
    room, e = _scene()
    pillar = _pillar(room)
    room.update(2)
    assert e.target is None
    room.window.scene_controller.solid_sprites.remove(pillar)
    room.hero.center_x = 150.0  # (1.6 m from it: well inside LOST_SIGHT_NEAR_M)
    room.update(1)
    assert e.target is not None, "standing beside it in plain sight, it doesn't wait"
