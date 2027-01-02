"""E54 PR B: a PatternAttacker chase held up by water or an obstacle looks for a way round (``goes_round``, on by default); off, it
stands at the bank facing its target and goes on when the straight way is free. Headless: a real World with a blocking lake and
the room of tests/test_pattern_attacker_pack.py. The search is the room's (engine.hd2d.search): spread over updates, one store."""

from __future__ import annotations

import math
from typing import Any

import pytest

from engine import project_ops as ops
from engine.behaviours import pattern_attacker
from engine.behaviours.auto_attack import centre_m
from engine.behaviours.pattern_attacker import PatternAttacker
from engine.hd2d import river
from engine.hd2d import search as search_module
from engine.hd2d.settings import parse_hd2d
from engine.hd2d.world import World
from tests.test_pattern_attacker_pack import Room
from tests.test_pattern_attacker_way_home import PATTERN

pytestmark = pytest.mark.fast
PX = 32.0


def _lake(lake: bool = True) -> World:
    """64 x 48 m of grass; a lake of 20 x 12 m in the middle that characters may not enter (``passable`` block)."""
    scene: dict[str, Any] = {"entities": [], "settings": {"world_width": 2048, "world_height": 1536, "hd2d": {
        "ground": {"texture": "assets/textures/grass.png", "from": [0, 0], "to": [2048, 1536]}}}}
    if lake:
        scene, pid = ops.place_blank(scene, "start", "Lake", 1024.0, 768.0)
        scene = ops.set_water(scene, pid, preset="natural_pond", shape="ellipse", width=640.0, height=384.0, passable="block")
    return World(parse_hd2d(scene["settings"]["hd2d"]), {}, river.ponds_of(scene["entities"]))


def _chase(world: World, *, hero: tuple[float, float] = (1408.0, 786.0), count: int = 1, **config: Any) -> tuple[Room, list[PatternAttacker]]:
    """``count`` chasers on the west bank of the lake, their hero (px) on the east bank."""
    room = Room()
    room.window.hd2d_world = world
    room.hero.center_x, room.hero.center_y = hero
    room.hero.mesh_entity_data = {"elevation": 0.0}
    wolves = []
    for k in range(count):
        wolf = room.enemy(f"Wolf{k}", 640.0, patterns=[PATTERN], speed=96.0, aggro_range=3000.0, leash_range=20000.0, **config)
        body: Any = wolf.entity
        body.center_y, body.width, body.height, body.scale_x = 768.0 + 18 + (k - count / 2) * 2, 32.0, 48.0, 1.0
        body.mesh_entity_data = {"elevation": 0.0, "components": {"collider": {"kind": "box", "auto": True}}}
        wolf.home, wolf._home_z, wolf._home_z_of = centre_m(body), 0.0, centre_m(body)
        wolves.append(wolf)
    return room, wolves


def _plans(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Every ask of the chase and the way home for a route (their arguments), as the behaviour makes them."""
    asked: list[dict[str, Any]] = []
    real = pattern_attacker.plan

    def counted(*args: Any, **kwargs: Any) -> Any:
        asked.append({"args": args, **kwargs})
        return real(*args, **kwargs)

    monkeypatch.setattr(pattern_attacker, "plan", counted)
    return asked


def _run(room: Room, wolves: list[PatternAttacker], seconds: float, hz: int = 60) -> None:
    for _ in range(int(seconds * hz)):
        for wolf in wolves:
            wolf.update(1 / hz)


def _d(wolf: PatternAttacker, room: Room) -> float:
    return math.dist(centre_m(wolf.entity), centre_m(room.hero))


def test_a_chaser_held_at_a_lake_walks_round_it_and_reaches_its_target(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = _plans(monkeypatch)
    room, (wolf,) = _chase(_lake())
    _run(room, [wolf], 20.0)
    assert _d(wolf, room) < 1.6, f"{_d(wolf, room):.1f} m from the target after 20 s"
    assert 1 <= len(asked) <= 3, len(asked)


def test_with_goes_round_off_it_stops_at_the_bank_idle_facing_the_target_and_asks_for_no_way(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = _plans(monkeypatch)
    room, (wolf,) = _chase(_lake(), goes_round=False)
    _run(room, [wolf], 20.0)
    assert centre_m(wolf.entity)[0] < 23.0 and _d(wolf, room) > 10.0, "it stays at the bank"
    assert (wolf.body.mesh_velocity_x, wolf.body.mesh_velocity_y) == (0.0, 0.0), "idle, not walking on the spot"
    assert wolf.facing == "right", "facing its target"
    assert asked == []


def test_a_chase_that_is_never_held_is_the_same_walk_with_goes_round_on_and_off_and_asks_for_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = _plans(monkeypatch)
    traces = []
    for goes_round in (True, False):
        room, (wolf,) = _chase(_lake(lake=False), goes_round=goes_round)
        trace = []
        for _ in range(8 * 60):
            wolf.update(1 / 60)
            trace.append((wolf.entity.center_x, wolf.entity.center_y, wolf.facing))
        traces.append(trace)
    assert traces[0] == traces[1] and traces[0][-1][0] > traces[0][0][0] + 200.0, "it walked, the same both ways"
    assert asked == []


def test_a_target_that_keeps_moving_is_asked_for_no_oftener_than_every_1_5_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = _plans(monkeypatch)
    room, (wolf,) = _chase(_lake())
    for second in range(30):
        room.hero.center_y = 786.0 + (160.0 if second % 2 else -160.0)  # (across the bank, 10 m each way)
        _run(room, [wolf], 1.0)
    assert 2 <= len(asked) <= 30 / pattern_attacker.ROUND_REPLAN_S + 3, len(asked)


def test_a_target_nobody_can_reach_leaves_it_standing_facing_and_asks_again_only_every_two_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = _plans(monkeypatch)
    room, (wolf,) = _chase(_lake(), hero=(1024.0, 786.0))  # (in the middle of the lake)
    _run(room, [wolf], 15.0)
    assert (wolf.body.mesh_velocity_x, wolf.body.mesh_velocity_y) == (0.0, 0.0) and wolf.facing == "right"
    assert 2 <= len(asked) <= 15 / pattern_attacker.ROUND_IDLE_S + 1, len(asked)
    assert centre_m(wolf.entity)[0] < 24.0, "it waited at the bank"


def test_a_way_round_ends_with_its_chase(monkeypatch: pytest.MonkeyPatch) -> None:
    room, (wolf,) = _chase(_lake())
    _run(room, [wolf], 3.0)  # (held, and its way is on)
    assert wolf._round.route or wolf._round.search is not None
    wolf.target = None  # (the target died, left its leash, was let go)
    wolf.update(1 / 60)
    assert wolf._round.route == [] and wolf._round.search is None and wolf._round.made is None


def test_the_chase_and_the_way_home_give_the_search_the_rooms_solids_not_the_chaser_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = _plans(monkeypatch)
    room, (wolf,) = _chase(_lake())
    solids = room.window.scene_controller.solid_sprites
    _run(room, [wolf], 3.0)
    wolf._plan_home((20.0, 24.0))
    assert len(asked) >= 2
    for ask in asked:
        assert ask["solids"] is solids and ask["skip"] == (wolf.entity,), ask
    assert asked[0]["tol"] is not None and "tol" not in asked[-1], "the chase asks for a way to near the target, the way home for home"


def test_ten_chasers_held_at_one_bank_all_have_a_way_within_two_seconds_and_no_update_spends_more_than_the_store(
        monkeypatch: pytest.MonkeyPatch) -> None:
    spent = [0]
    worst = [0]
    real = search_module.Search.step

    def counted(self: Any, budget: float) -> int:
        n = real(self, budget)
        spent[0] += n
        return n

    monkeypatch.setattr(search_module.Search, "step", counted)
    room, wolves = _chase(_lake(), count=10)
    asked: dict[int, float] = {}
    found: dict[int, float] = {}
    for i in range(12 * 60):
        spent[0] = 0
        for wolf in wolves:
            wolf.update(1 / 60)
        worst[0] = max(worst[0], spent[0])
        for k, wolf in enumerate(wolves):
            if wolf._round.search is not None and k not in asked:
                asked[k] = i / 60
            if wolf._round.route and k not in found:
                found[k] = i / 60
    assert len(asked) == len(found) == 10
    waits = [found[k] - asked[k] for k in found]
    assert max(waits) <= 2.0, sorted(waits)
    assert worst[0] <= search_module.STORE_MAX + 20, worst[0]
