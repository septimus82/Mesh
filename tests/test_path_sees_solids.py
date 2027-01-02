"""World.path promised ways the same World's move refused: it knew floors, walls and water, not the scene's 2D solids (a
pipe, a barrel, a blocking water surface), which ``World.move`` sweeps. Now every route it gives is one that is walked
with ``World.move`` and the room's solids, or it gives none. Headless: a flat room, crates for solids, the net
authority's Arcade-free sweep."""

from __future__ import annotations

import math
from types import SimpleNamespace
from typing import Any

import pytest

from engine.hd2d.route import FloorRoute
from engine.hd2d.settings import parse_hd2d
from engine.hd2d.world import World
from engine.physics_model import entity_aabb
from mesh_net.scene_room import move

pytestmark = pytest.mark.fast

PX = 32.0


def _room() -> World:
    return World(parse_hd2d({"ground": {"to": [1024, 768]}}), {})


def _crate(x: float, y: float, z: float = 0.0, behaviours: tuple[str, ...] = (), size: float = 1.0) -> SimpleNamespace:
    """A solid box ``size`` m wide, centred at (x, y) m on a floor at z."""
    data: dict[str, Any] = {"id": f"c{x}_{y}", "elevation": z * PX,
                            "components": {"collider": {"kind": "box", "w": size * PX, "h": size * PX}}}
    return SimpleNamespace(center_x=x * PX, center_y=y * PX, mesh_entity_data=data, mesh_behaviours=list(behaviours))


def _walker(x: float, y: float) -> SimpleNamespace:
    """A character (32 x 48 px, its feet box the bottom quarter) whose feet stand at (x, y) m."""
    who = SimpleNamespace(center_x=x * PX, center_y=y * PX, width=32.0, height=48.0, scale_x=1.0, mesh_behaviours=["FloorRoute"],
                          mesh_entity_data={"elevation": 0.0, "components": {"collider": {"kind": "box", "auto": True}}})
    who.center_y += y * PX - entity_aabb(who).y  # (feet, not the middle of the picture, at y)
    return who


def _feet(who: SimpleNamespace) -> tuple[float, float]:
    box = entity_aabb(who)
    return box.x / PX, box.y / PX


def _row(gap: bool) -> list[SimpleNamespace]:
    """Crates along y = 12 m from x 5 to 13, with (or without) a 2 m gap at x 8 to 10."""
    return [_crate(x + 0.5, 12.0) for x in range(5, 13) if not (gap and x in (8, 9))]


def _walk(world: World, who: SimpleNamespace, route: list[tuple[float, float, float]], solids: list[Any]) -> float:
    """Walk ``route`` as the player walks (2.5 px a frame) with the room's solids; how far from its end it stops (m)."""
    for tx, ty, _z in route:
        stuck = 0
        while stuck < 20:
            fx, fy = _feet(who)
            dist = math.hypot(tx - fx, ty - fy)
            if dist < 0.02:
                break
            step = min(2.5, dist * PX)
            before = (who.center_x, who.center_y)
            world.move(who, ((tx - fx) / dist * step, (ty - fy) / dist * step), solids, sweep=move)
            stuck = stuck + 1 if math.hypot(who.center_x - before[0], who.center_y - before[1]) < step * 0.25 else 0
    fx, fy = _feet(who)
    end = route[-1]
    return math.hypot(end[0] - fx, end[1] - fy)


def _crosses(route: list[tuple[float, float, float]], y: float) -> list[float]:
    """Where (x, m) a route's legs cross the row at ``y``."""
    points = list(zip(route, route[1:]))
    return [a[0] + (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1]) for a, b in points if (a[1] - y) * (b[1] - y) < 0]


def test_a_route_goes_round_a_crate_through_the_gap() -> None:
    world, solids = _room(), _row(gap=True)
    start, goal = (6.5, 9.0, 0.0), (6.5, 15.0, 0.0)
    assert any(5.6 < x < 7.4 for x in _crosses(world.path(start, goal), 12.0)), "without solids: straight through the crate"
    route = world.path(start, goal, solids)
    assert route and route[-1] == goal
    assert all(8.0 < x < 10.0 for x in _crosses(route, 12.0)), "through the 2 m gap, clear of the crates either side"
    assert _walk(world, _walker(*start[:2]), route, solids) < 0.1, "and it is a way the same world walks"


def test_a_closed_row_is_walked_round_and_a_sealed_one_has_no_way_and_the_walk_agrees() -> None:
    world, solids = _room(), _row(gap=False)
    start, goal = (6.5, 9.0, 0.0), (6.5, 15.0, 0.0)
    route = world.path(start, goal, solids)
    assert route and not [x for x in _crosses(route, 12.0) if 5.0 < x < 13.0], "round the end of the row, not through it"
    assert _walk(world, _walker(*start[:2]), route, solids) < 0.1
    sealed = [_crate(x + 0.5, 12.0) for x in range(0, 32)]  # (edge to edge of the 32 m room)
    assert world.path(start, goal, sealed) == [], "no way through a wall of crates from edge to edge"
    assert _walk(world, _walker(*start[:2]), [goal], sealed) > 2.0, "and the walk is stopped by them too: the two agree"


def test_a_goal_inside_a_crate_has_no_way() -> None:
    world = _room()
    assert world.path((6.5, 9.0, 0.0), (6.5, 12.0, 0.0), _row(gap=True)) == []
    assert world.path((6.5, 9.0, 0.0), (6.5, 12.0, 0.0)), "(unknown to the floors alone, as before)"
    post = _crate(6.6, 12.0, size=0.3)  # (a goal in it that the centre of its own cell, 6.75 m, 12.25 m, is clear of)
    assert world.path((6.5, 9.0, 0.0), (6.6, 12.0, 0.0), [post], half=(0.01, 0.01)) == []


def test_characters_the_walker_and_its_target_are_no_obstacles_but_things_are() -> None:
    world, start, goal = _room(), (6.5, 9.0, 0.0), (6.5, 15.0, 0.0)
    mate = _crate(6.5, 12.0, behaviours=("PatternAttacker",))  # (someone: moves on, a route round them is a guess)
    mate_moved = _crate(6.5, 12.0)
    mate_moved.mesh_hd2d_floor = "ground"  # (or put on a floor by its own steps)
    me, target = _crate(6.5, 11.0), _crate(6.5, 13.0)  # (shapes that would block, named as the walker and its target)
    chest = _crate(6.5, 12.0, behaviours=("Collectible",))
    player = _crate(6.5, 12.0)  # (one who has not moved yet: no floor, no walking behaviour; the player is told by its tag)
    player.mesh_entity_data["tag"] = "player"
    for who in (mate, mate_moved, player):
        assert any(5.6 < x < 7.4 for x in _crosses(world.path(start, goal, [who]), 12.0)), who.mesh_entity_data["id"]
    assert not any(5.6 < x < 7.4 for x in _crosses(world.path(start, goal, [chest]), 12.0)), "a pickup is a thing"
    assert any(5.6 < x < 7.4 for x in _crosses(world.path(start, goal, [me, target], skip=(me, target)), 12.0))
    assert not any(5.6 < x < 7.4 for x in _crosses(world.path(start, goal, [me, target]), 12.0))


def test_the_net_authoritys_bodies_are_read_by_their_entity() -> None:
    """A Body has no behaviour list: its entity's own says who is someone."""
    world, start, goal = _room(), (6.5, 9.0, 0.0), (6.5, 15.0, 0.0)
    scenery = SimpleNamespace(center_x=6.5 * PX, center_y=12 * PX, mesh_hd2d_floor=None,
                              mesh_entity_data={"id": "s", "elevation": 0.0, "components": {"collider": {"kind": "box", "w": 32, "h": 32}}})
    enemy = SimpleNamespace(center_x=6.5 * PX, center_y=12 * PX, mesh_hd2d_floor=None,
                            mesh_entity_data={"id": "e", "elevation": 0.0, "behaviours": ["FloorRoute", {"type": "Health"}],
                                              "components": {"collider": {"kind": "box", "w": 32, "h": 32}}})
    assert not any(5.6 < x < 7.4 for x in _crosses(world.path(start, goal, [scenery]), 12.0))
    assert any(5.6 < x < 7.4 for x in _crosses(world.path(start, goal, [enemy]), 12.0))


def test_a_solid_on_another_level_is_no_obstacle() -> None:
    world, start, goal = _room(), (6.5, 9.0, 0.0), (6.5, 15.0, 0.0)
    deck = _crate(6.5, 12.0, z=4.0)  # (a body's height and more above the ground: a character walks under it)
    assert any(5.6 < x < 7.4 for x in _crosses(world.path(start, goal, [deck]), 12.0))


def test_a_wider_walker_keeps_clear_of_the_crates_by_its_own_feet() -> None:
    """A gap 1.2 m wide (x 8 to 9.2): feet 0.6 m wide go through it, feet 1.4 m wide are routed round the crates."""
    world, start, goal = _room(), (8.75, 9.0, 0.0), (8.75, 15.0, 0.0)
    pair = [_crate(7.5, 12.0), _crate(9.7, 12.0)]
    assert any(8.3 < x < 8.9 for x in _crosses(world.path(start, goal, pair), 12.0))
    assert not any(8.0 < x < 9.2 for x in _crosses(world.path(start, goal, pair, half=(0.7, 0.19)), 12.0))


def test_a_solid_thinner_than_the_step_between_two_cells_is_met_on_the_way() -> None:
    """A 0.1 m post between two cell centres (0.5 m apart), a walker with feet 0.1 m wide: no sample of a cell falls in
    it, the segment from one centre to the next does."""
    world, start, goal = _room(), (6.75, 9.25, 0.0), (6.75, 14.75, 0.0)
    post = _crate(6.75, 12.1, size=0.1)
    assert any(6.6 < x < 6.9 for x in _crosses(world.path(start, goal), 12.1))
    assert not any(6.65 < x < 6.85 for x in _crosses(world.path(start, goal, [post], half=(0.05, 0.05)), 12.1))


def test_three_hundred_solids_change_no_route_they_are_not_on() -> None:
    world = _room()
    far = [_crate(1.0 + i % 30, 16.0 + (i // 30) * 0.7) for i in range(300)]
    start, goal = (6.5, 3.0, 0.0), (20.5, 9.0, 0.0)
    assert world.path(start, goal, far) == world.path(start, goal)


def test_a_floor_route_walks_round_a_crate_to_its_point() -> None:
    """The production walker (FloorRoute, the model the behaviour and the net authority run) plans with the room's
    solids: a point behind a row of crates is reached through its gap, not walked at for ever."""
    world, solids = _room(), _row(gap=True)
    who = _walker(6.5, 9.0)
    route = FloorRoute([(6.5 * PX, 15.0 * PX, 0.0)], speed=60.0, wait=0.0)
    for _ in range(60 * 30):
        route.update(world, who, 1 / 60, solids + [who], sweep=move)
        if math.dist(_feet(who), (6.5, 15.0)) < 0.2:
            break
    assert math.dist(_feet(who), (6.5, 15.0)) < 0.2, _feet(who)
