"""engine.combat_phases (fixed-tick attack phases, areas, cooldowns) and Guard in engine.combat_model."""

from __future__ import annotations

import math
from typing import Any

import pytest

from engine.combat_model import AttackSpec, TargetState, resolve_attack
from engine.combat_phases import (
    GUARD_MAX,
    TICK_HZ,
    Area,
    AttackPattern,
    AttackRun,
    Cooldown,
    approach_step,
    cardinal,
    in_front,
    in_reach,
    ticks,
)

pytestmark = pytest.mark.fast  # (pure rules: no window, no files)


def _slam(**over) -> AttackPattern:
    base = dict(name="slam", windup=40, recovery=24, damage=25.0, lock=8, start_range=1.6,
                area=Area("box", 2.0, 0.8), telegraph=True)
    base.update(over)
    return AttackPattern(**base)


def _run(pattern: AttackPattern, aims) -> list[tuple[int, tuple[str, ...], tuple[float, float]]]:
    run = AttackRun(pattern, origin=(0.0, 0.0), facing=(0.0, -1.0))
    out = []
    for aim in aims:
        events = run.step((0.0, 0.0), aim)
        out.append((run.tick, events, run.facing))
        if run.done:
            break
    return out


def test_tick_rate_is_the_servers() -> None:
    from mesh_net.protocol import HZ

    assert TICK_HZ == HZ == 20
    assert ticks(2.0) == 40 and ticks(0.0) == 0 and ticks(-1) == 0 and ticks(0.05) == 1


def test_phases_by_tick_and_events_in_order() -> None:
    p = _slam()
    assert [p.phase(t) for t in (0, 39, 40, 41, 64, 65)] == ["windup", "windup", "active", "recovery", "recovery",
                                                              "done"]
    steps = _run(p, [(0.0, -1.0)] * 200)
    events = [(t, e) for t, e, _f in steps if e]
    assert events == [(0, ("windup",)), (32, ("commit",)), (40, ("impact",)), (41, ("recovery",)), (65, ("done",))]
    assert len(steps) == p.length == 65


def test_impact_exactly_once_and_never_before_the_windup_ends() -> None:
    p = _slam()
    run = AttackRun(p, origin=(0.0, 0.0), facing=(0.0, -1.0))
    impacts = []
    for _ in range(500):
        if "impact" in run.step((0.0, 0.0), (0.0, -1.0)):
            impacts.append(run.tick)
    assert impacts == [p.windup]
    assert run.done and run.phase == "done" and run.step((0.0, 0.0), (1.0, 0.0)) == ()


def test_deterministic_for_the_same_inputs() -> None:
    aims = [(math.cos(i / 7), math.sin(i / 5)) for i in range(80)]
    assert _run(_slam(), aims) == _run(_slam(), aims)


def test_aim_follows_until_the_lock_then_stays_committed() -> None:
    p = _slam()
    aims = [(0.0, -1.0)] * 31 + [(1.0, 0.0)] + [(-1.0, 0.0)] * 50  # tick 31 aims right, then left after the lock
    steps = _run(p, aims)
    assert steps[31][2] == (1.0, 0.0)  # still tracking at tick 31
    assert steps[32][1] == ("commit",) and steps[32][2] == (-1.0, 0.0)  # the commit tick takes that tick's aim
    assert all(f == (-1.0, 0.0) for _t, _e, f in steps[33:])
    run = AttackRun(p, origin=(0.0, 0.0), facing=(0.0, -1.0))
    for i in range(p.windup):
        run.step((0.0, 0.0) if i <= 32 else (5.0, 5.0), (0.0, -1.0))  # shoved after committing (tick 32)
    assert run.origin == (0.0, 0.0)


def test_moving_out_of_the_area_avoids_the_hit() -> None:
    run = AttackRun(_slam(), origin=(0.0, 0.0), facing=(0.0, -1.0))
    while "impact" not in run.step((0.0, 0.0), (0.0, -1.0)):
        pass
    assert run.hits((0.0, -1.0), pad=0.3)  # stayed in front
    assert not run.hits((1.5, -1.0), pad=0.3)  # stepped aside
    assert not run.hits((0.0, -2.6), pad=0.3)  # backed off past its reach
    assert not run.hits((0.0, 0.6), pad=0.3)  # behind it


def test_areas() -> None:
    circle = Area("circle", 1.0, 0.5)
    assert circle.contains((0, 0), (1, 0), (1.0, 0.0)) and circle.contains((0, 0), (1, 0), (1.4, 0.3))
    assert not circle.contains((0, 0), (1, 0), (1.6, 0.0)) and circle.contains((0, 0), (1, 0), (1.6, 0.0), pad=0.11)
    box = Area("box", 2.0, 0.5)
    assert box.contains((0, 0), (0, 1), (0.4, 1.9)) and not box.contains((0, 0), (0, 1), (0.6, 1.0))
    assert box.centre((0, 0), (0, 1)) == (0.0, 1.0) and circle.centre((0, 0), (0, 1)) == (0.0, 1.0)
    with pytest.raises(ValueError):
        Area("cone", 1, 1)
    with pytest.raises(ValueError):
        Area("circle", 1, 0)


def test_pattern_validation_and_config() -> None:
    with pytest.raises(ValueError):
        _slam(lock=41)
    with pytest.raises(ValueError):
        _slam(active=0)
    with pytest.raises(ValueError):
        _slam(windup=1.5)
    with pytest.raises(ValueError):
        _slam(damage=-1)
    p = AttackPattern.from_config({"name": "pinch", "windup_s": 0.6, "recovery_s": 0.5, "lock_s": 0.2, "damage": 4,
                                   "cooldown_s": 1.0, "area": {"shape": "circle", "reach": 0.6, "radius": 0.5},
                                   "clips": {"windup": "pinch", "active": "pinch"}, "start_range": 0.9})
    assert (p.windup, p.recovery, p.lock, p.cooldown, p.active) == (12, 10, 4, 20, 1)
    assert p.clip("windup") == "pinch" and p.clip("recovery") is None
    with pytest.raises(ValueError):
        AttackPattern.from_config({"area": "big"})


def test_cooldown() -> None:
    cd = Cooldown()
    assert cd.ready
    cd.start(3)
    states = []
    for _ in range(4):
        states.append(cd.ready)
        cd.tick()
    assert states == [False, False, False, True]


def test_reach_front_and_approach() -> None:
    assert in_reach((0, 0), (1.5, 0), 1.5) and not in_reach((0, 0), (1.6, 0), 1.5) and in_reach((0, 0), (1.6, 0), 1.5, 0.2)
    assert in_front((0, 0), (0, 1), (0.5, 1.0), 60) and not in_front((0, 0), (0, 1), (0.0, -1.0), 60)
    assert cardinal(1, 0.5) == "right" and cardinal(-0.2, -1) == "down" and cardinal(1, 1) == "right"
    step = approach_step((0, 0), (2.0, 0), reach=1.5, pad=0.0, max_step=1.0)
    assert step[1] == 0 and 0.5 < step[0] < 0.6  # just within reach
    assert approach_step((0, 0), (1.0, 0), 1.5, 0.0, 1.0) == (0.0, 0.0)  # already in reach
    assert approach_step((0, 0), (5.0, 0), 1.5, 0.0, 1.0) == (0.0, 0.0)  # too far: no chase


def _spec(damage: float) -> AttackSpec:
    return AttackSpec(source_id="crab", target_id="player", base_damage=damage, crit_chance=0.0, rng_stream="t")


def test_guard_reduces_but_never_prevents_damage() -> None:
    state, result = resolve_attack(_spec(25.0), TargetState(hp=100.0, max_hp=100.0, guard=0.65))
    assert result.applied_damage == pytest.approx(8.75) and result.guarded and state.hp == pytest.approx(91.25)
    assert state.guard == 0.65
    _state, full = resolve_attack(_spec(25.0), TargetState(hp=100.0, max_hp=100.0, guard=5.0))  # clamped
    assert full.applied_damage == pytest.approx(25.0 * (1 - GUARD_MAX)) and full.applied_damage > 0
    for junk in (float("nan"), float("inf"), -1.0):
        _s, r = resolve_attack(_spec(10.0), TargetState(hp=100.0, max_hp=100.0, guard=junk))
        assert r.applied_damage == 10.0 and not r.guarded


def test_no_guard_is_unchanged() -> None:
    state, result = resolve_attack(_spec(3.5), TargetState(hp=12.0, max_hp=12.0))
    assert (state.hp, result.applied_damage, result.guarded) == (8.5, 3.5, False)


def test_segment_hits_box() -> None:
    from engine.combat_phases import segment_hits_box

    box = ((1.0, 1.0), (2.0, 1.03))  # a thin box
    assert segment_hits_box((0.0, 0.5), (3.0, 0.5), *box) is False  # passes beside it
    assert segment_hits_box((1.5, 0.0), (1.5, 3.0), *box)  # straight through its thin side
    assert segment_hits_box((0.0, 1.01), (0.5, 1.01), *box) is False  # stops short
    assert segment_hits_box((1.2, 1.01), (1.3, 1.01), *box)  # inside it


def test_lock_defaults_to_a_quarter_of_the_windup() -> None:
    p = AttackPattern.from_config({"name": "slam", "windup_s": 2.0, "recovery_s": 1.0})
    assert (p.windup, p.lock) == (40, 10)
    assert AttackPattern.from_config({"windup_s": 2.0, "lock_s": 0.0}).lock == 0  # (said outright: tracks to the end)


def test_a_guard_that_is_not_a_number_is_no_guard() -> None:
    from unittest.mock import MagicMock

    junks: list[Any] = [MagicMock(), "0.5", True, None]
    for junk in junks:
        _s, r = resolve_attack(_spec(10.0), TargetState(hp=100.0, max_hp=100.0, guard=junk))
        assert r.applied_damage == 10.0 and not r.guarded
