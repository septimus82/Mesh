"""E48: a PatternAttacker pattern with ``travel`` carries its attacker to the blow. Headless rules on stand-in sprites
(the real room, 2D and HD-2D, is tests/test_pattern_attacker_travel_window.py)."""

from __future__ import annotations

import math
from types import SimpleNamespace
from typing import Any

import pytest

from engine.behaviours.pattern_attacker import PatternAttacker
from engine.combat_phases import AttackPattern
from engine.physics_model import entity_aabb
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
    assert wolf._room_ahead(here, (-1.0, 0.0), 0.0)[0] == pytest.approx(1.0)  # (the leash: the hero is 3 m off)
    assert wolf._room_ahead(here, (1.0, 0.0), 0.0)[0] == pytest.approx(1.0)  # (and the same away from it)
    wolf.leash_range = 10.0
    assert wolf._room_ahead(here, (-1.0, 0.0), 0.5)[0] == pytest.approx(3.0 - 1.5)  # (own half + hero's half + short)
    assert wolf._room_ahead(here, (1.0, 0.0), 0.5)[0] == pytest.approx(10.0)  # (hero is behind it: only the leash)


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


@pytest.mark.parametrize("bad", [{"distance": 0}, {"distance": -1}, {"distance": math.inf}, {"distance": 1, "short": math.nan},
                                 {"distance": 1, "over_s": math.inf}, {"distance": 1, "over_s": -1}, {"distance": 1, "over_s": 0},
                                 {"distance": 1, "over_s": 999}, {"distance": 1, "when": "during"}, "far", []])
def test_a_bad_travel_refuses_the_pattern(bad: Any) -> None:
    with pytest.raises((ValueError, TypeError)):
        AttackPattern.from_config({**POUNCE, "travel": bad})


# ---------------------------------------------------------------------------------------------- round 2
def _pair(facing: str, hero_wh: tuple[float, float], wolf_wh: tuple[float, float], **travel: Any) -> tuple[Room, PatternAttacker]:
    """The hero and a wolf 3 m apart (centres) along ``facing`` (the way the wolf attacks), bodies of the given sizes (px)."""
    dx, dy = {"left": (1, 0), "right": (-1, 0), "down": (0, 1), "up": (0, -1)}[facing]
    room = Room()
    room.hero.center_x, room.hero.center_y, room.hero.width, room.hero.height = 200.0, 200.0, *hero_wh
    wolf = room.enemy("Wolf", 0.0, patterns=[{**POUNCE, "travel": {"distance": 6.0, **travel}}])
    wolf.entity.center_x, wolf.entity.center_y = 200.0 + dx * 3 * PX, 200.0 + dy * 3 * PX
    wolf.entity.width, wolf.entity.height = wolf_wh
    wolf.home = (wolf.entity.center_x / PX, wolf.entity.center_y / PX)
    return room, wolf


def _edge_gap(room: Room, wolf: PatternAttacker, facing: str) -> float:
    """Clear metres between the two boxes' facing edges at the end."""
    along = {"left": (0, "w"), "right": (0, "w"), "up": (1, "h"), "down": (1, "h")}[facing]
    me, them = wolf.entity, room.hero
    centre = abs(me.center_x - them.center_x) if along[0] == 0 else abs(me.center_y - them.center_y)
    size = (me.width + them.width) / 2 if along[1] == "w" else (me.height + them.height) / 2
    return (centre - size) / PX


@pytest.mark.parametrize("facing", ["left", "right", "up", "down"])
@pytest.mark.parametrize("short", [0.0, 0.3, -0.4])
def test_the_gap_is_between_the_two_boxes_in_every_direction_for_bodies_that_are_not_square(facing: str, short: float) -> None:
    room, wolf = _pair(facing, (24.0, 60.0), (80.0, 24.0), short=short)  # (a tall player, a wide wolf)
    _run(room, 0.8)
    assert wolf.entity.center_x != 0  # (it did attack:)
    assert room.bus.events and [e for e in room.bus.events if e.type == "enemy_attack_impact"]
    assert _edge_gap(room, wolf, facing) == pytest.approx(short, abs=0.02)


def test_a_body_beside_its_path_is_passed_and_one_on_another_floor_does_not_stop_it() -> None:
    room, wolf = _pair("left", (32.0, 32.0), (32.0, 32.0), distance=2.0)
    aside = room.add(__import__("tests.test_pattern_attacker_pack", fromlist=["_sprite"])._sprite("Aside", 200.0 + 2 * PX, 200.0 + 3 * PX,
                                                                                                tag="player", eid="p2"))
    _run(room, 0.8)
    assert _impact_x(room) == pytest.approx(wolf.home[0] - 2.0, abs=0.01), "it went its whole way past the body beside it"
    room, wolf = _pair("left", (32.0, 32.0), (32.0, 32.0), distance=2.0)
    under = room.add(__import__("tests.test_pattern_attacker_pack", fromlist=["_sprite"])._sprite("Under", 200.0 + 2 * PX, 200.0,
                                                                                                 tag="player", eid="p3"))
    wolf._same_level = lambda target: target is room.hero  # (the other body is on another floor)
    _run(room, 0.8)
    assert _impact_x(room) == pytest.approx(wolf.home[0] - 2.0, abs=0.01) and aside is not under


def test_short_below_zero_lets_the_bodies_overlap_by_that_much() -> None:
    room, wolf = _pair("left", (32.0, 32.0), (32.0, 32.0), short=-0.5)
    _run(room, 0.8)
    assert _edge_gap(room, wolf, "left") == pytest.approx(-0.5, abs=0.02)


def _over_start(**travel: Any) -> float:
    """When (s after the attack began) the body first moves, for a one second windup locked for its last half."""
    pattern = {**POUNCE, "windup_s": 1.0, "lock_s": 0.5, "travel": {"distance": 2.0, **travel}}
    room, _wolf_ = _wolf(pattern)
    xs = _run(room, 1.1)
    return next(i for i, x in enumerate(xs) if x < 3.0 - 1e-6) / 60


def test_over_s_spreads_the_travel_over_the_last_part_and_never_before_the_lock() -> None:
    assert _over_start() == pytest.approx(0.5, abs=0.07), "by default over all the locked part"
    assert _over_start(over_s=0.2) == pytest.approx(0.8, abs=0.07), "over the last 0.2 s before the blow"
    assert _over_start(over_s=5.0) == pytest.approx(0.5, abs=0.07), "longer than the lock: from the lock, no earlier"
    assert _over_start(over_s=0.02) == pytest.approx(0.95, abs=0.07), "a short time is one tick at least: the quickest"


def test_over_longer_than_the_lock_is_cut_to_the_lock_in_speed_too() -> None:
    xs = {}
    for over in (None, 5.0):
        travel = {"distance": 1.5} | ({} if over is None else {"over_s": over})
        room, _wolf_ = _wolf({**POUNCE, "windup_s": 1.0, "lock_s": 0.5, "travel": travel})
        xs[over] = _run(room, 0.76)[-1]  # (about half way through the locked half)
    assert xs[None] == pytest.approx(xs[5.0]) and xs[None] == pytest.approx(3.0 - 0.75, abs=0.2)


def test_a_lock_of_nothing_or_a_windup_too_short_to_lock_refuses_travel_before_but_not_after() -> None:
    short_windup = {k: v for k, v in POUNCE.items() if k != "lock_s"} | {"windup_s": 0.1}  # (rounds to no lock)
    for bad in ({**POUNCE, "lock_s": 0}, short_windup):
        with pytest.raises(ValueError, match="lock"):
            AttackPattern.from_config({**bad, "travel": {"distance": 1.0}})
        assert AttackPattern.from_config({**bad, "travel": {"distance": 1.0, "when": "after"}}).travel is not None
    with pytest.raises(ValueError, match="recovery"):
        AttackPattern.from_config({**POUNCE, "recovery_s": 0, "active_s": 0.05, "travel": {"distance": 1.0, "when": "after"}})


def test_an_infinite_windup_or_over_takes_out_that_pattern_only() -> None:
    room = Room()
    wolf = room.enemy("Wolf", 96.0, patterns=[{**POUNCE, "name": "bad", "windup_s": math.inf}, {**POUNCE, "name": "ok"},
                                              {**POUNCE, "name": "worse", "travel": {"distance": 1, "over_s": math.inf}}])
    assert [p.name for p in wolf.patterns] == ["ok"]


CHARGE = {**POUNCE, "name": "charge", "windup_s": 0.6, "lock_s": 0.3, "active_s": 0.35, "recovery_s": 0.8, "start_range": 4.0,
          "area": {"shape": "box", "reach": 4.0, "radius": 0.8}, "travel": {"distance": 4.0, "when": "after", "over_s": 0.35}}


def test_travel_after_the_blow_starts_at_the_blow_over_over_s_and_ends_with_the_attack() -> None:
    room, wolf = _wolf(CHARGE, x=128.0)  # (4 m from the hero)
    xs = _run(room, 1.9)
    impact_at = next(i for i, e in enumerate(xs) if any(ev.type == "enemy_attack_impact" for ev in room.bus.events))
    assert xs[0] == xs[28] == pytest.approx(4.0), "it stays through the windup"
    moved_from = next(i for i, x in enumerate(xs) if x < 4.0 - 1e-6)
    assert 0.6 <= moved_from / 60 <= 0.7 and impact_at >= 0
    assert xs[-1] == pytest.approx(xs[int(1.2 * 60)], abs=1e-6), "and is where it ends over its 0.35 s"
    assert xs[-1] == pytest.approx(1.0, abs=0.01), "up to the hero's box, not into it"
    hit = [e for e in room.bus.events if e.type == "enemy_attack_impact"][0]
    assert float(hit.payload["x"]) / PX == pytest.approx(4.0), "the blow lands from where it stood"


def _walled(pattern: dict[str, Any]) -> tuple[Room, PatternAttacker, dict[str, float | None]]:
    room, wolf = _wolf(pattern, x=128.0 if pattern is CHARGE else 96.0)
    wall: dict[str, float | None] = {"x": 2.4 * PX}

    def move(entity: Any, dx: float, dy: float) -> None:
        x = entity.center_x + dx
        entity.center_x = x if wall["x"] is None or dx >= 0 else max(x, float(wall["x"]) + 16)

    room.window.scene_controller.move_entity_with_collision = move
    return room, wolf, wall


def test_a_wall_in_the_way_is_told_once_with_how_far_it_got_and_it_stays_stopped_when_the_wall_goes() -> None:
    room, wolf, wall = _walled(LEAP)
    _run(room, 0.45)
    wall["x"] = None  # (the wall is gone: a body that stopped stays stopped)
    xs = _run(room, 0.4)
    (blocked,) = [e for e in room.bus.events if e.type == "enemy_attack_blocked"]
    assert blocked.payload["attacker"] == "Wolf" and blocked.payload["pattern"] == "pounce"
    assert blocked.payload["distance"] == 2.0 and 0 < blocked.payload["travelled"] < 2.0
    assert len(set(xs)) == 1, "stopped for good"
    room, wolf, wall = _walled({**CHARGE, "travel": {**CHARGE["travel"], "distance": 6.0}})
    _run(room, 1.9)
    assert len([e for e in room.bus.events if e.type == "enemy_attack_blocked"]) == 1


def test_the_target_its_leash_and_an_already_stopped_body_do_not_tell_of_a_wall() -> None:
    room, wolf = _wolf({**POUNCE, "travel": {"distance": 6.0}})
    _run(room, 0.8)  # (stops at the hero's body)
    room2, wolf2 = _wolf(LEAP, leash_range=64.0)
    wolf2.home = (wolf2.home[0] + 0.3, wolf2.home[1])  # (home is where the leash is: the travel is held there)
    _run(room2, 0.8)
    assert not [e for e in room.bus.events + room2.bus.events if e.type == "enemy_attack_blocked"]


def test_travel_stops_for_good_when_the_target_leaves_its_leash_or_its_floor_or_the_body_is_out_of_leash() -> None:
    room, wolf = _wolf(LEAP)
    _run(room, 0.35)
    wolf._same_level = lambda target: False
    here = wolf.entity.center_x / PX
    assert set(_run(room, 0.1)) == {here}
    wolf._same_level = lambda target: True  # (back on its floor: it was stopped for good)
    assert set(_run(room, 0.3)) == {here}
    room, wolf = _wolf(LEAP)
    _run(room, 0.35)
    room.hero.center_x = 1000.0  # (out of its leash)
    here = wolf.entity.center_x / PX
    assert set(_run(room, 0.4)) == {here}
    room, wolf = _wolf(LEAP)
    wolf.home = (50.0, 50.0)  # (already outside its leash when the lunge begins)
    assert wolf._room_ahead((3.0, 3.0), (-1.0, 0.0), 0.0)[0] == 0.0


def test_a_body_stopped_by_the_players_box_stays_stopped_when_the_player_steps_away() -> None:
    room, wolf = _wolf({**CHARGE, "travel": {**CHARGE["travel"], "distance": 6.0}}, x=128.0)
    xs = _run(room, 1.0)
    assert xs[-1] == pytest.approx(1.0, abs=0.01)
    room.hero.center_y += 100.0  # (out of its way, still within its leash)
    assert set(round(x, 4) for x in _run(room, 0.9)) == {round(xs[-1], 4)}


class _Animator:
    """A stand-in Animator (the behaviour is found by its class name) that records the clips asked for."""

    def __init__(self) -> None:
        self.animations = {f"{stem}_{f}": 1 for stem in ("wind", "leap", "charge", "recover") for f in ("left", "right", "up", "down")}
        self.asked: list[tuple[str, float]] = []
        self.ticks: list[tuple[str, int]] = []  # (the clip, the combat tick of the attacker it was asked on)
        self.owner: Any = SimpleNamespace(tick_count=0)

    def request_state_override(self, clip: str, _again: str, seconds: float) -> None:
        self.asked.append((clip, round(seconds, 2)))
        self.ticks.append((clip, self.owner.tick_count))

    def set_facing(self, _facing: str) -> None:
        return


_Animator.__name__ = "SpriteAnimatorBehaviour"


def test_the_travel_clip_plays_for_the_time_it_travels_and_without_one_the_windups_stays() -> None:
    for travel, expect in (({"distance": 2.0, "clip": "leap"}, ("leap_left", 0.25)), ({"distance": 2.0}, None)):
        room, wolf = _wolf({**POUNCE, "clips": {"windup": "wind"}, "travel": travel})
        animator = _Animator()
        wolf.entity.mesh_behaviours_runtime.append(animator)
        _run(room, 0.7)
        if expect:
            assert expect in animator.asked and animator.asked[0][0] == "wind_left"
        else:
            assert [c for c, _s in animator.asked] == ["wind_left"] * len(animator.asked)
    room, wolf = _wolf({**CHARGE, "travel": {**CHARGE["travel"], "clip": "charge"}}, x=128.0)
    animator = _Animator()
    wolf.entity.mesh_behaviours_runtime.append(animator)
    _run(room, 1.0)
    assert ("charge_left", 0.35) in animator.asked


@pytest.mark.parametrize("dt", [1 / 20, 1 / 60, 1 / 144])
def test_a_charge_after_the_blow_ends_exactly_with_the_attack_at_any_frame_rate(dt: float) -> None:
    travel = {**CHARGE["travel"], "over_s": 5.0, "distance": 3.2, "short": -2.0}  # (over the rest of the attack, through the player)
    room, _wolf_ = _wolf({**CHARGE, "travel": travel}, x=4.0 * PX)
    assert _run(room, 1.9, dt)[-1] == pytest.approx(4.0 - 3.2, abs=0.001)


def _with_animator(pattern: dict[str, Any], **where: Any) -> tuple[Room, PatternAttacker, _Animator]:
    room, wolf = _wolf(pattern, **where)
    animator = _Animator()
    animator.owner = wolf
    wolf.entity.mesh_behaviours_runtime.append(animator)
    return room, wolf, animator


def test_the_clip_before_the_blow_starts_with_the_first_moved_frame_not_at_the_lock() -> None:
    pattern = {**POUNCE, "windup_s": 1.0, "lock_s": 0.5, "clips": {"windup": "wind"}, "travel": {"distance": 1.5, "over_s": 0.2, "clip": "leap"}}
    room, wolf, animator = _with_animator(pattern)
    _run(room, 1.1)
    assert animator.ticks[0][0] == "wind_left"
    assert ("leap_left", 17) in animator.ticks and ("leap_left", 0.2) in animator.asked, "the last 0.2 s of a 1 s windup: tick 17"
    assert [c for c, _t in animator.ticks].count("leap_left") == 1


def test_the_clip_after_the_blow_is_not_cut_off_by_the_recovery_clip_which_comes_when_the_travel_is_over() -> None:
    pattern = {**CHARGE, "active_s": 0.15, "clips": {"windup": "wind", "recovery": "recover"}, "travel": {**CHARGE["travel"], "clip": "charge"}}
    room, wolf, animator = _with_animator(pattern, x=128.0)
    _run(room, 1.9)
    names = [c for c, _t in animator.ticks]
    assert names == ["wind_left", "charge_left", "recover_left"], names
    assert dict(animator.ticks)["charge_left"] == 13 and dict(animator.ticks)["recover_left"] == 20  # (impact; 0.35 s later)


def test_over_s_after_the_blow_is_cut_to_what_is_left_of_the_attack_in_speed_too() -> None:
    mid = {}
    for over in (None, 5.0):
        travel = {**CHARGE["travel"], "distance": 3.2, "short": -2.0}
        travel.pop("over_s") if over is None else travel.update(over_s=over)
        room, _wolf_ = _wolf({**CHARGE, "travel": travel}, x=4.0 * PX)
        mid[over] = _run(room, 1.5)[-1]  # (about half way through what is left of the attack)
    assert mid[None] == pytest.approx(mid[5.0]) and 0.8 < mid[None] < 4.0


def test_a_solid_attacker_never_overlaps_the_player_whatever_short_says_and_a_log_line_says_so(caplog: pytest.LogCaptureFixture) -> None:
    room, wolf = _wolf({**POUNCE, "travel": {"distance": 6.0, "short": -0.5}})
    room.window.scene_controller.solid_sprites.append(wolf.entity)
    with caplog.at_level("WARNING"):
        _run(room, 0.8)
    assert _edge_gap(room, wolf, "left") == pytest.approx(0.0, abs=0.02)
    assert len([r for r in caplog.records if "solid attacker" in r.getMessage()]) == 1


def _blocked(room: Room) -> list[Any]:
    return [e for e in room.bus.events if e.type == "enemy_attack_blocked"]


def _clamped(room: Room, x_min: float) -> None:
    """What the room's mover does against something solid ahead: the body can't go below ``x_min`` (px)."""
    def move(entity: Any, dx: float, dy: float) -> None:
        entity.center_x = max(entity.center_x + dx, x_min) if dx < 0 else entity.center_x + dx
        entity.center_y += dy

    room.window.scene_controller.move_entity_with_collision = move


def _along(room: Room, wolf: PatternAttacker) -> float:
    return (entity_aabb(wolf.entity).w + entity_aabb(room.hero).w) / PX / 2


def test_a_solid_players_body_never_sends_blocked() -> None:
    for fps in (20, 60, 144):
        for short in (0.0, -0.3):
            room, wolf = _wolf({**POUNCE, "travel": {"distance": 6.0, "short": short}}, leash_range=1600.0, aggro_range=1600.0)
            room.window.scene_controller.solid_sprites.append(room.hero)  # (really solid: what the mover answers to)
            _clamped(room, room.hero.center_x + (_along(room, wolf) + 0.002) * PX)  # (stops a hair after the solid hero's edge)
            _run(room, 0.8, 1 / fps)
            assert not _blocked(room), (fps, short)


def test_a_post_in_front_of_the_player_always_sends_blocked_once_at_any_distance_or_frame_rate() -> None:
    for fps in (20, 60, 144):
        for gap in (1.0, 0.2):
            room, wolf = _wolf({**POUNCE, "travel": {"distance": 6.0}}, leash_range=1600.0, aggro_range=1600.0)
            _clamped(room, room.hero.center_x + (_along(room, wolf) + gap) * PX)  # (the post, the player just behind it)
            _run(room, 0.8, 1 / fps)
            assert len(_blocked(room)) == 1, (fps, gap)


def test_a_solid_attacker_ends_one_millimetre_from_the_players_edge_with_short_0() -> None:
    room, east = _wolf({**POUNCE, "travel": {"distance": 6.0, "short": 0.0}}, leash_range=1600.0, aggro_range=1600.0)
    room.window.scene_controller.solid_sprites.append(east.entity)
    _run(room, 0.8)
    assert _edge_gap(room, east, "left") == pytest.approx(0.001, abs=0.0005)


def test_the_recovery_event_is_sent_at_its_moment_even_when_a_travel_clip_holds_the_recovery_clip_back() -> None:
    pattern = {**CHARGE, "active_s": 0.15, "clips": {"recovery": "recover"}, "travel": {**CHARGE["travel"], "clip": "charge"}}
    room, wolf, animator = _with_animator(pattern, x=128.0)
    _run(room, 2.6)
    kinds = [e.type for e in room.bus.events if e.type in ("enemy_attack_impact", "enemy_attack_recovery", "enemy_attack_done")]
    assert kinds == ["enemy_attack_impact", "enemy_attack_recovery", "enemy_attack_done"], kinds
    plain = {k: v for k, v in pattern.items() if k != "clips"}
    plain["travel"] = {**CHARGE["travel"]}
    room2, _w = _wolf(plain, x=128.0)

    def frame_of_recovery(r: Room) -> int:  # (the event carries no tick: the frame it first shows on)
        wolf_ = next(b for sp in r.sprites for b in sp.mesh_behaviours_runtime if isinstance(b, PatternAttacker))
        for frame in range(1, 200):
            wolf_.update(1 / 60)
            if any(e.type == "enemy_attack_recovery" for e in r.bus.events):
                return frame
        return -1

    fresh, _wolf2, _animator2 = _with_animator(pattern, x=128.0)
    first, second = frame_of_recovery(fresh), frame_of_recovery(room2)
    assert first == second and first > 0, (first, second)


def test_two_solid_attackers_from_two_sides_both_stop_short_of_the_players_edges() -> None:
    room, east = _wolf({**POUNCE, "travel": {"distance": 6.0, "short": -0.5}}, leash_range=1600.0, aggro_range=1600.0)
    north = room.enemy("Wolf2", 0.0, patterns=[{**POUNCE, "travel": {"distance": 6.0, "short": 0.0}}], speed=0.0,
                       leash_range=1600.0, aggro_range=1600.0)
    north.entity.center_y = east.entity.center_y + 96.0
    north.home = (north.entity.center_x / PX, north.entity.center_y / PX)
    for wolf in (east, north):
        room.window.scene_controller.solid_sprites.append(wolf.entity)
    for _ in range(60):
        east.update(1 / 60)
        north.update(1 / 60)
    assert _edge_gap(room, east, "left") >= 0.001 - 1e-9
    assert _edge_gap(room, north, "down") >= 0.001 - 1e-9
    assert [e.type for e in room.bus.events].count("enemy_attack_impact") == 2


def test_a_travel_clip_after_the_blow_that_names_no_clip_does_not_hold_the_recovery_clip_back() -> None:
    pattern = {**CHARGE, "active_s": 0.15, "clips": {"recovery": "recover"}, "travel": {**CHARGE["travel"], "clip": "nosuchclip"}}
    room, wolf, animator = _with_animator(pattern, x=128.0)
    _run(room, 1.9)
    assert animator.ticks == [("recover_left", 16)], animator.ticks  # (the blow at tick 13 + 3 active ticks)
