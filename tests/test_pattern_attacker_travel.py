"""E48: a PatternAttacker pattern with ``travel`` carries its attacker to the blow. Headless rules on stand-in sprites
(the real room, 2D and HD-2D, is tests/test_pattern_attacker_travel_window.py)."""

from __future__ import annotations

import math
from typing import Any

import pytest

from engine.behaviours.pattern_attacker import PatternAttacker
from engine.combat_phases import AttackPattern
from tests.test_pattern_attacker_pack import Room

pytestmark = pytest.mark.fast

PX = 32.0
POUNCE: dict[str, Any] = {"name": "pounce", "windup_s": 0.5, "lock_s": 0.25, "active_s": 0.05, "recovery_s": 0.2,
                          "damage": 3.0, "start_range": 3.0, "telegraph": True,
                          "area": {"shape": "circle", "reach": 2.0, "radius": 0.75}}
LEAP = {**POUNCE, "travel": {"distance": 2.0, "short": 0.2}}


def _wolf(pattern: dict[str, Any], *, x: float = 96.0, **config: Any) -> tuple[Room, PatternAttacker]:
    room = Room()
    return room, room.enemy("Wolf", x, patterns=[pattern], **config)  # (the hero stands at 0, the wolf 3 m east of it)


def _run(room: Room, seconds: float, dt: float = 1 / 60) -> list[float]:
    """Frames of ``dt`` for ``seconds``: the wolf's x (m) after each."""
    xs: list[float] = []
    wolf = next(b for s in room.sprites for b in s.mesh_behaviours_runtime if isinstance(b, PatternAttacker))
    for _ in range(round(seconds / dt)):
        wolf.update(dt)
        xs.append(wolf.entity.center_x / PX)
    return xs


def _impact_x(room: Room) -> float:
    (event,) = [e for e in room.bus.events if e.type == "enemy_attack_impact"]
    return float(event.payload["x"]) / PX


def test_the_body_is_where_the_blow_lands_as_it_lands_and_stops_short_of_the_target() -> None:
    room, wolf = _wolf(LEAP)
    xs = _run(room, 0.6)
    assert _impact_x(room) == pytest.approx(1.2, abs=0.01)  # 3.0 - (own half 0.5 + hero's 0.5 + short 0.2) = 1.8 m of the 2.0
    assert xs[0] == pytest.approx(3.0) and xs[-1] == pytest.approx(1.2, abs=0.01)
    assert all(a >= b - 1e-9 for a, b in zip(xs, xs[1:])), "it only goes forward"
    assert any(2.9 > x > 1.3 for x in xs), "and gradually, not in one jump"
    assert len(set(round(x, 4) for x in xs)) >= 12, "a step on every frame of its quarter second, not one per combat tick"
    assert room.hero.center_x == 0.0 and wolf.run is not None  # (the blow has landed: it recovers)


def test_it_does_not_move_before_the_aim_locks_nor_after_the_blow() -> None:
    room, _wolf_ = _wolf({**LEAP, "travel": {"distance": 1.0}})
    xs = _run(room, 1.5)
    assert xs[0] == xs[10] == pytest.approx(3.0), "the windup before the lock (5 of its 10 ticks): it stays"
    assert xs[-1] == pytest.approx(_impact_x(room)) and xs[-1] == pytest.approx(2.0, abs=0.01)  # (and stays after)


def test_a_pattern_without_travel_does_not_move_its_attacker() -> None:
    room, _wolf_ = _wolf(POUNCE)
    assert set(_run(room, 1.0)) == {3.0}
    assert AttackPattern.from_config(POUNCE).travel is None


def test_the_path_and_the_landing_are_the_same_at_any_frame_rate() -> None:
    landed = []
    for dt in (1 / 20, 1 / 30, 1 / 60, 1 / 144, 1 / 240):
        room, _wolf_ = _wolf(LEAP)
        _run(room, 0.7, dt)
        landed.append(_impact_x(room))
    assert max(landed) - min(landed) < 0.01, landed


def test_it_never_passes_through_the_player_even_with_nothing_short_and_a_long_travel() -> None:
    room, wolf = _wolf({**POUNCE, "travel": {"distance": 6.0}})
    xs = _run(room, 0.7)
    assert min(xs) >= 1.0 - 1e-6  # (both half widths: 0.5 + 0.5)


def test_a_wall_stops_it_and_what_is_drawn_is_where_the_blow_lands() -> None:
    room, wolf = _wolf(LEAP)
    wall_x = 2.4 * PX  # (its left edge, px: the wolf's centre may reach 2.4 m + 0.5)

    def move(entity: Any, dx: float, dy: float) -> None:
        entity.center_x = max(entity.center_x + dx, wall_x + 16) if dx < 0 else entity.center_x + dx

    room.window.scene_controller.move_entity_with_collision = move
    drawn: list[dict[str, Any]] = []
    for _ in range(40):
        wolf.update(1 / 60)
        if wolf.body.mesh_telegraph:
            drawn.append(dict(wolf.body.mesh_telegraph))
    assert _impact_x(room) == pytest.approx((wall_x + 16) / PX)
    assert drawn and {(d["x"], d["y"]) for d in drawn} == {(3.0, 100.0 / PX)}, "laid where it locked, blocked or not"
    (hit,) = [e for e in room.bus.events if e.type == "enemy_attack_impact"]
    assert hit.payload["hits"] == ["Hero"], "the blow lands where it was drawn: the area is the same one"


def test_the_leash_and_the_players_body_bound_the_room_ahead() -> None:
    room, wolf = _wolf(LEAP, leash_range=32.0)  # (1 m round home, where it stands)
    here = (wolf.home[0], wolf.home[1])
    assert wolf._room_ahead(here, (-1.0, 0.0), 0.0) == pytest.approx(1.0)  # (the leash: the hero is 3 m off)
    assert wolf._room_ahead(here, (1.0, 0.0), 0.0) == pytest.approx(1.0)  # (and the same away from it)
    wolf.leash_range = 10.0
    assert wolf._room_ahead(here, (-1.0, 0.0), 0.5) == pytest.approx(3.0 - 1.5)  # (own half + hero's half + short)
    assert wolf._room_ahead(here, (1.0, 0.0), 0.5) == pytest.approx(10.0)  # (hero is behind it: only the leash)


@pytest.mark.parametrize("hold", ["paused", "dialogue", "locked"])
def test_it_waits_with_the_attack_while_the_game_is_held(hold: str) -> None:
    room, wolf = _wolf(LEAP)
    xs = _run(room, 0.35)  # (past the lock: it is under way)
    here = xs[-1]
    assert here < 3.0
    if hold == "paused":
        room.window.paused = True
    elif hold == "dialogue":
        room.window.is_dialogue_active = lambda: True
    else:
        room.window.is_input_locked = lambda: True
    assert set(_run(room, 1.0)) == {here}
    room.window.paused, room.window.is_dialogue_active, room.window.is_input_locked = False, None, None
    _run(room, 0.5)
    assert _impact_x(room) == pytest.approx(1.2, abs=0.01)


def test_hiding_or_beating_it_drops_the_travel_with_the_attack() -> None:
    room, wolf = _wolf(LEAP)
    xs = _run(room, 0.35)
    wolf.entity.visible = False
    _run(room, 0.2)
    assert wolf._lunge is None and wolf.run is None
    assert wolf.entity.center_x / PX == pytest.approx(xs[-1])
    wolf.entity.visible = True
    assert _run(room, 0.1)[0] == pytest.approx(xs[-1], abs=0.2), "shown again it begins afresh, it doesn't finish the old one"


def test_its_target_leaving_stops_the_travel_and_the_attack_goes_on() -> None:
    room, wolf = _wolf(LEAP)
    xs = _run(room, 0.35)
    room.hero.visible = False  # (gone from the room: not alive)
    rest = _run(room, 0.5)
    assert rest[-1] == pytest.approx(xs[-1]) and wolf.cooldowns["pounce"].remaining >= 0
    assert [e.type for e in room.bus.events if e.type == "enemy_attack_impact"], "the blow still comes"


def test_the_games_own_calls_of_move_and_within_leash_still_work_as_they_are() -> None:
    room, wolf = _wolf(POUNCE)
    wolf._move(-32.0, 0.0)
    assert wolf.entity.center_x == pytest.approx(64.0)
    assert wolf._within_leash((wolf.home[0] + 1.0, wolf.home[1])) is True
    assert wolf._within_leash((wolf.home[0] + 100.0, wolf.home[1])) is False


@pytest.mark.parametrize("bad", [{"distance": 0}, {"distance": -1}, {"distance": math.inf}, {"distance": 1, "short": -0.1},
                                 "far", []])
def test_a_bad_travel_refuses_the_pattern(bad: Any) -> None:
    with pytest.raises((ValueError, TypeError)):
        AttackPattern.from_config({**POUNCE, "travel": bad})
