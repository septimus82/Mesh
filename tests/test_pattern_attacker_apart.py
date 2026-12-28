"""Chasers keep apart: between attacks, an enemy covered by a settled mate with a lower id steps round its target (always the same
way, only where its own attack still hits). Nobody waits, nobody is cut: hits, and who attacks, stay as without it.
Headless on stand-in sprites; the "as without it" side is the same run with ``_apart`` switched off."""

from __future__ import annotations

import math
import random
from typing import Any

import pytest

from engine.behaviours.pattern_attacker import PatternAttacker
from tests.test_pattern_attacker_pack import Room

pytestmark = pytest.mark.fast

PX = 32.0
BITE = {"name": "bite", "windup_s": 0.3, "recovery_s": 0.4, "damage": 1.0, "start_range": 1.0,
        "area": {"shape": "circle", "reach": 1.0, "radius": 0.75}}
Wall = tuple[float, float, float, float]


class Run:
    """What happened in one simulated run of chasers against a hero standing still at the origin."""

    def __init__(self) -> None:
        self.hits: dict[str, int] = {}
        self.attacks: dict[str, int] = {}
        self.covered = 0  # (frames x pairs with one body over half covered by the other)
        self.reversals = 0
        self.on_the_spot = 0  # (frames reporting a speed while moving under a quarter of it)
        self.impacts: dict[str, tuple[float, float]] = {}  # (first blow's place, px)
        self.engaged: list[str] = []
        self.worst_leash = 0.0  # (px: how far past its leash radius any enemy got; <= 0 none did)
        self.in_wall = 0


def _simulate(starts: list[tuple[float, float]], *, fps: int = 60, seconds: float = 10.0, walls: tuple[Wall, ...] = (),
              size: float = 32.0, apart: bool = True, patterns: Any = (BITE,), pack: str = "", leash: float = 2000.0,
              monkeypatch: pytest.MonkeyPatch) -> Run:
    if not apart:
        monkeypatch.setattr(PatternAttacker, "_apart", lambda self, dt: (0.0, 0.0))
    room = Room()
    room.hero.center_x = room.hero.center_y = 0.0
    health = room.hero.mesh_behaviours_runtime[0]
    health.hp = health.max_hp = 1e9

    def hits_wall(e: Any, x: float, y: float) -> bool:
        return any(x + e.width / 2 > x0 and x - e.width / 2 < x1 and y + e.height / 2 > y0 and y - e.height / 2 < y1
                   for x0, y0, x1, y1 in walls)

    def move(e: Any, dx: float, dy: float) -> None:
        if not hits_wall(e, e.center_x + dx, e.center_y):
            e.center_x += dx
        if not hits_wall(e, e.center_x, e.center_y + dy):
            e.center_y += dy

    room.window.scene_controller.move_entity_with_collision = move
    enemies = []
    for i, (x, y) in enumerate(starts):
        e = room.enemy(f"E{i:02d}", x, patterns=list(patterns), speed=96.0, aggro_range=2000.0, leash_range=leash, pack=pack)
        e.entity.center_y = y
        e.entity.width = e.entity.height = size
        e.home = (x / PX, y / PX)
        enemies.append(e)
    run = Run()
    dt = 1.0 / fps
    prev = [(e.entity.center_x, e.entity.center_y) for e in enemies]
    last = [(0.0, 0.0)] * len(enemies)
    for _ in range(int(seconds * fps)):
        for e in enemies:
            e.update(dt)
        room.deliver()
        for ev in room.bus.events:
            who = ev.payload.get("attacker", "")
            if ev.type == "enemy_attack_windup":
                run.attacks[who] = run.attacks.get(who, 0) + 1
            elif ev.type == "enemy_engaged":
                run.engaged.append(who)
            elif ev.type == "enemy_attack_impact":
                run.impacts.setdefault(who, (ev.payload["x"], ev.payload["y"]))
                if "Hero" in ev.payload.get("hits", ()):
                    run.hits[who] = run.hits.get(who, 0) + 1
        room.bus.events.clear()
        for i, e in enumerate(enemies):
            s = e.entity
            step = (s.center_x - prev[i][0], s.center_y - prev[i][1])
            moved = math.hypot(*step)
            if moved > 1e-9:
                if math.hypot(*last[i]) > 1e-9 and step[0] * last[i][0] + step[1] * last[i][1] < 0:
                    run.reversals += 1
                last[i] = step
            v = math.hypot(s.mesh_velocity_x, s.mesh_velocity_y)
            if v > 0 and moved < 0.25 * v * dt:
                run.on_the_spot += 1
            prev[i] = (s.center_x, s.center_y)
            run.in_wall += hits_wall(s, s.center_x, s.center_y)
            run.worst_leash = max(run.worst_leash, math.dist((s.center_x, s.center_y), (e.home[0] * PX, e.home[1] * PX)) - leash)
        for a in range(len(enemies)):
            for b in range(a + 1, len(enemies)):
                p, q = enemies[a].entity, enemies[b].entity
                wx = max(0.0, (p.width + q.width) / 2 - abs(p.center_x - q.center_x))
                wy = max(0.0, (p.height + q.height) / 2 - abs(p.center_y - q.center_y))
                run.covered += wx * wy > 0.5 * min(p.width * p.height, q.width * q.height)
    return run


def _bunch(n: int, seed: int) -> list[tuple[float, float]]:
    rnd = random.Random(seed)
    return [(rnd.uniform(4.0, 5.0) * PX, rnd.uniform(-0.5, 0.5) * PX) for _ in range(n)]


def _open(n: int, seed: int) -> list[tuple[float, float]]:
    rnd = random.Random(seed)
    return [(rnd.uniform(3.0, 6.0) * PX, rnd.uniform(-2.0, 2.0) * PX) for _ in range(n)]


_CORRIDOR: tuple[Wall, ...] = ((-640.0, 20.0, 640.0, 96.0), (-640.0, -96.0, 640.0, -20.0))  # (1.25 m wide, the hero in it)


def _line(n: int, seed: int) -> list[tuple[float, float]]:
    rnd = random.Random(seed)
    return [((3.0 + 0.9 * i) * PX + rnd.uniform(0, 9), rnd.uniform(-3, 3)) for i in range(n)]


def _hits(run: Run) -> int:
    return sum(run.hits.values())


@pytest.mark.parametrize(("name", "n", "walls"), [("bunch", 5, ()), ("open", 12, ()), ("corridor", 5, _CORRIDOR)])
def test_nobody_is_cut_and_the_hits_stay_as_without_it(name: str, n: int, walls: tuple[Wall, ...], monkeypatch: pytest.MonkeyPatch) -> None:
    for seed in range(3):
        starts = {"bunch": _bunch, "open": _open, "corridor": _line}[name](n, seed)
        before = _simulate(starts, walls=walls, apart=False, monkeypatch=monkeypatch)
        monkeypatch.undo()
        after = _simulate(starts, walls=walls, monkeypatch=monkeypatch)
        assert set(after.attacks) == set(before.attacks) and len(after.attacks) == n, "everybody still attacks"
        assert set(after.hits) == set(before.hits), "everybody who hit still hits"
        assert abs(_hits(after) - _hits(before)) <= 0.1 * _hits(before)
        assert after.reversals == 0 and after.on_the_spot == 0
        if walls:
            assert after.covered <= before.covered  # (no room: as it was, never worse)
        else:
            assert after.covered * 4 < before.covered, f"covered {before.covered} -> {after.covered} (frames x pairs)"


@pytest.mark.parametrize("fps", [20, 60, 144])
def test_it_never_shakes_at_any_frame_rate(fps: int, monkeypatch: pytest.MonkeyPatch) -> None:
    for starts, walls in ((_bunch(5, 1), ()), (_line(5, 1), _CORRIDOR), (_line(12, 2), _CORRIDOR)):
        run = _simulate(starts, walls=walls, fps=fps, monkeypatch=monkeypatch)
        assert run.reversals == 0 and run.on_the_spot == 0
        monkeypatch.undo()


def test_walls_and_the_leash_hold_in_random_rooms(monkeypatch: pytest.MonkeyPatch) -> None:
    gained = [0, 0]
    for seed in range(12):
        rnd = random.Random(seed)
        walls = tuple((x, y, x + rnd.uniform(0.5, 2.0) * PX, y + rnd.uniform(0.5, 2.0) * PX)
                      for x, y in ((rnd.uniform(-3, 4) * PX, rnd.uniform(-3, 3) * PX) for _ in range(4)))
        free = [(rnd.uniform(2.5, 6) * PX, rnd.uniform(-2.5, 2.5) * PX) for _ in range(20)]
        starts = [p for p in free if not any(x0 - 20 < p[0] < x1 + 20 and y0 - 20 < p[1] < y1 + 20 for x0, y0, x1, y1 in walls)][:5]
        before = _simulate(starts, walls=walls, apart=False, leash=6.0 * PX, seconds=6.0, monkeypatch=monkeypatch)
        monkeypatch.undo()
        after = _simulate(starts, walls=walls, leash=6.0 * PX, seconds=6.0, monkeypatch=monkeypatch)
        monkeypatch.undo()
        assert after.in_wall == before.in_wall == 0
        assert after.worst_leash <= max(before.worst_leash, 0.0) + 1e-6, "never further out than its leash allows"
        assert set(before.attacks) <= set(after.attacks), "nobody who attacked was cut"
        assert _hits(after) >= 0.9 * _hits(before) and after.reversals == 0
        gained[0] += before.covered
        gained[1] += after.covered
    assert gained[1] <= gained[0], "and it never covers more"


def test_a_blow_with_travel_and_the_pack_rules_are_as_without_it(monkeypatch: pytest.MonkeyPatch) -> None:
    lunge = {**BITE, "name": "leap", "start_range": 3.0, "telegraph": True, "lock_s": 0.15, "active_s": 0.05,
             "area": {"shape": "circle", "reach": 2.0, "radius": 0.75}, "travel": {"distance": 2.0, "short": 0.2}}
    starts = [(4.0 * PX, 0.0), (4.1 * PX, 1.0), (4.0 * PX, -1.0)]
    runs = []
    for apart in (False, True):
        runs.append(_simulate(starts, apart=apart, patterns=(lunge,), pack="wolves", seconds=2.0, monkeypatch=monkeypatch))
        monkeypatch.undo()
    before, after = runs
    assert after.impacts == before.impacts, "the first blow lands from the same places"
    assert after.engaged == before.engaged and after.engaged, "the pack engages as before"
    assert _hits(after) == _hits(before)


def test_the_target_is_never_a_mate_so_a_brawl_still_reaches(monkeypatch: pytest.MonkeyPatch) -> None:
    """Enemies whose tag is their own ``target_tag`` (a brawl) hit each other as without it, however bodies are sized."""
    seen = []
    for apart in (False, True):
        if not apart:
            monkeypatch.setattr(PatternAttacker, "_apart", lambda self, dt: (0.0, 0.0))
        room = Room()
        room.hero.center_x = room.hero.center_y = 5000.0
        pair = [room.enemy(n, x, target_tag="enemy", patterns=[BITE], aggro_range=2000.0, leash_range=2000.0, speed=96.0)
                for n, x in (("A", 100.0), ("B", 164.0))]
        for _ in range(600):
            for e in pair:
                e.update(1 / 60)
            seen.append([h for ev in room.bus.events if ev.type == "enemy_attack_impact" for h in ev.payload["hits"]])
            room.bus.events.clear()
        monkeypatch.undo()
    flat = [sum(s, []) for s in (seen[:600], seen[600:])]
    assert flat[0] and sorted(set(flat[0])) == sorted(set(flat[1])) == ["A", "B"]
    assert abs(len(flat[0]) - len(flat[1])) <= 0.1 * len(flat[0])


NARROW = {**BITE, "start_range": 1.4, "area": {"shape": "circle", "reach": 1.0, "radius": 0.3}}


def test_a_step_is_taken_only_where_the_blow_still_hits(monkeypatch: pytest.MonkeyPatch) -> None:
    """A narrow blow hits from a few spots only: the step stops where the next would miss, so hits stay as they were."""
    for seed in range(3):
        starts = _bunch(5, seed)
        before = _simulate(starts, apart=False, patterns=(NARROW,), monkeypatch=monkeypatch)
        monkeypatch.undo()
        after = _simulate(starts, patterns=(NARROW,), monkeypatch=monkeypatch)
        monkeypatch.undo()
        assert abs(_hits(after) - _hits(before)) <= 0.1 * _hits(before) and set(after.hits) == set(before.hits)
def test_a_step_never_takes_it_past_its_leash() -> None:
    """Covered by a mate it would step; with its leash used up it stands, and the speed reported is nothing."""
    for leash, moves in ((2000.0, True), (0.01, False)):
        room = Room()
        room.enemy("A", 48.0, patterns=[BITE])
        late = room.enemy("B", 48.0, patterns=[BITE], speed=96.0, leash_range=leash)
        late.target, late.home = room.hero, (late.entity.center_x / PX, late.entity.center_y / PX)
        before = (late.entity.center_x, late.entity.center_y)
        velocity = late._apart(1 / 60)
        assert (velocity != (0.0, 0.0)) is moves and ((late.entity.center_x, late.entity.center_y) != before) is moves


def test_in_hd2d_a_step_never_leaves_the_floor(monkeypatch: pytest.MonkeyPatch) -> None:
    """On the edge of the ground, covered by a mate, an enemy whose way round the target leads off the floor stands."""
    from engine.behaviours.auto_attack import centre_m
    from engine.hd2d.settings import parse_hd2d
    from engine.hd2d.world import World

    world = World(parse_hd2d({"ground": {"to": [1024, 768]}}), {})
    room = Room()
    room.window.hd2d_world = world
    solid = {"elevation": 0.0, "components": {"collider": {"kind": "box", "auto": True}}}
    room.hero.center_x, room.hero.center_y, room.hero.width, room.hero.height = 16 * PX, 0.6 * PX + 18, 20.0, 36.0
    room.hero.mesh_entity_data = dict(solid)
    health = room.hero.mesh_behaviours_runtime[0]
    health.hp = health.max_hp = 1e9
    pair = []
    for name in ("A", "B"):
        e = room.enemy(name, 17.0 * PX, patterns=[BITE], speed=96.0, aggro_range=2000.0, leash_range=2000.0)
        e.entity.center_y, e.entity.width, e.entity.height = 0.3 * PX + 18, 32.0, 48.0
        e.entity.mesh_entity_data = dict(solid)
        e.home = centre_m(e.entity)
        pair.append(e)
    pair[1].target, pair[1]._side = room.hero, (room.hero, -1)  # (round to the south: off the edge of the ground)
    ys = []
    for _ in range(240):
        pair[1]._apart(1 / 60)
        assert world.stands(pair[1].entity)
        ys.append(centre_m(pair[1].entity)[1])
    assert ys[-1] < ys[0] - 0.05 and ys[-1] > 0.1, "it stepped south, and not over the edge of the ground (at about 0.1 m)"
    assert ys[-1] == ys[-60] and pair[1]._apart(1 / 60) == (0.0, 0.0), "and stands there, no velocity"
