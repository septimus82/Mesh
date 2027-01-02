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

pytestmark = pytest.mark.integration  # (walks rooms for minutes of game time: ~35 s)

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


def test_the_walker_its_target_the_player_and_those_who_walk_are_no_obstacles_but_things_are() -> None:
    world, start, goal = _room(), (6.5, 9.0, 0.0), (6.5, 15.0, 0.0)
    mate = _crate(6.5, 12.0, behaviours=("PatternAttacker",))  # (someone who moves on: a route round them is a guess)
    me, target = _crate(6.5, 11.0), _crate(6.5, 13.0)  # (shapes that would block, named as the walker and its target)
    player = _crate(6.5, 12.0)  # (one who has not moved yet: no walking behaviour; the player is told by its tag)
    player.mesh_entity_data["tag"] = "player"
    for who in (mate, player):
        assert any(5.6 < x < 7.4 for x in _crosses(world.path(start, goal, [who]), 12.0)), who.mesh_entity_data["id"]
    moved = _crate(6.5, 12.0)
    moved.mesh_hd2d_floor = "ground"  # (a cutscene's move_to put it on a floor: it is still a crate)
    for thing in (moved, _crate(6.5, 12.0, behaviours=("Collectible",)), _crate(6.5, 12.0, behaviours=("Dialogue", "Vendor", "QuestGiver"))):
        assert not any(5.6 < x < 7.4 for x in _crosses(world.path(start, goal, [thing]), 12.0)), thing.mesh_behaviours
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


def _spots(hw: float, hh: float) -> list[tuple[float, float]]:
    """Where a walker's feet may stand beside a 1 m crate at (10, 10) m: each side, three places along it, flush (a hair off:
    float noise), 5 cm, 10 cm and 20 cm clear, and pressed in 10 cm (last)."""
    out = []
    for g in (1e-4, 0.05, 0.1, 0.2, -0.1):
        for t in (-0.4, 0.0, 0.4):
            out += [(9.5 - hw - g, 10 + t), (10.5 + hw + g, 10 + t), (10 + t, 9.5 - hh - g), (10 + t, 10.5 + hh + g)]
    return out


def _reaches(start: tuple[float, float], goal: tuple[float, float], solids: list[Any], ticks: int = 400) -> float:
    """How far from ``goal`` (m) a FloorRoute walker put at ``start`` is after ``ticks`` (at 1/20 s) of walking to it."""
    world = _room()
    who = _walker(*start)
    route = FloorRoute([(goal[0] * PX, goal[1] * PX, 0.0)], speed=60.0, wait=0.0)
    for _ in range(ticks):
        route.update(world, who, 1 / 20, [*solids, who], sweep=move)
        if math.dist(_feet(who), goal) < 0.05:
            break
    return math.dist(_feet(who), goal)


def test_somebody_who_stands_at_a_crate_is_given_a_way_from_every_spot_beside_it() -> None:
    """Flush with it, a hair off, 5 to 20 cm clear and pressed 10 cm into it (the middle of the walker's own cell may lie inside
    the crate grown by its feet): a route round it to the far side and one away from it, walked with FloorRoute, arrives from
    every spot, as the walk did before the room's solids were planned (it walked away from a crate it touched)."""
    box = entity_aabb(_walker(0.0, 0.0))
    hw, hh = box.w / 2 / PX, box.h / 2 / PX
    crate, world = _crate(10.0, 10.0), _room()
    failed, pressed = [], set(_spots(hw, hh)[-12:])
    for x, y in _spots(hw, hh):
        if (x, y) not in pressed:
            assert world.path((x, y, 0.0), (x + (10.0 - x) * 2, y + (10.0 - y) * 2, 0.0), [crate], half=(hw, hh)), (x, y)  # across
        else:  # (pressed in: a route out, not to the spot pressed into the far side)
            assert world.path((x, y, 0.0), (x + (x - 10.0) * 6, y + (y - 10.0) * 6, 0.0), [crate], half=(hw, hh)), (x, y)
        for goal in ((10.0 + (10.0 - x) * 6, 10.0 + (10.0 - y) * 6), (x + (x - 10.0) * 6, y + (y - 10.0) * 6)):
            if _reaches((x, y), goal, [crate]) > 0.15:
                failed.append(((round(x, 2), round(y, 2)), goal))
    assert not failed, failed


def test_a_goal_beside_a_crate_is_reached_from_afar_and_from_every_side() -> None:
    """The goal's own cell middle may lie inside the grown crate as well: the last step is made to the goal itself."""
    box = entity_aabb(_walker(0.0, 0.0))
    hw, hh = box.w / 2 / PX, box.h / 2 / PX
    crate, failed = _crate(10.0, 10.0), []
    for x, y in _spots(hw, hh)[:-12]:  # (not the ones pressed in: no goal is one)
        for start in ((10.0 + (10.0 - x) * 6, 10.0 + (10.0 - y) * 6), (x + (x - 10.0) * 6, y + (y - 10.0) * 6)):
            if _reaches(start, (x, y), [crate]) > 0.15:
                failed.append((start, (round(x, 2), round(y, 2))))
    assert not failed, failed


def test_a_point_nobody_can_reach_is_said_once_and_asked_for_less_and_less(monkeypatch: pytest.MonkeyPatch) -> None:
    """A patrol point ringed by crates: the walker says once it can't get through, and plans for it again after 1, 2, 4 ...
    seconds, not once a second for ever (each search covers the room)."""
    world = _room()
    ring = [_crate(10.0 + dx, 10.0 + dy) for dx in (-1.0, 0.0, 1.0) for dy in (-1.0, 0.0, 1.0) if dx or dy]
    who, said, asked = _walker(4.0, 4.0), [], []
    plan = World.path_search

    def counted(self: World, *args: Any, **kwargs: Any) -> Any:
        asked.append(1)
        return plan(self, *args, **kwargs)

    monkeypatch.setattr(World, "path_search", counted)
    route = FloorRoute([(10.0 * PX, 10.0 * PX, 0.0)], speed=60.0, wait=0.0, on_stuck=lambda body, point: said.append(point))
    for _ in range(20 * 30):
        route.update(world, who, 1 / 20, [*ring, who], sweep=move)
    assert len(said) == 1, said
    assert 4 <= len(asked) <= 6, len(asked)


def test_feet_narrower_than_the_grids_are_judged_by_their_own_width() -> None:
    """Feet 0.5 m wide stand 0.25 m from a crate, which is 5 cm closer than the grid's 0.3 m: the walker is sent there, not
    refused as if its feet were the grid's."""
    crate = _crate(10.0, 10.0)
    who = SimpleNamespace(center_x=4.0 * PX, center_y=10.0 * PX, mesh_behaviours=["FloorRoute"],
                          mesh_entity_data={"elevation": 0.0, "components": {"collider": {"kind": "box", "w": 0.5 * PX, "h": 0.38 * PX}}})
    goal = (9.5 - 0.25 - 1e-4, 10.0)  # (flush with the crate's west side)
    route = FloorRoute([(goal[0] * PX, goal[1] * PX, 0.0)], speed=60.0, wait=0.0)
    world = _room()
    for _ in range(400):
        route.update(world, who, 1 / 20, [crate, who], sweep=move)
    assert math.dist(_feet(who), goal) < 0.05, _feet(who)


def _doorway(offset: float, niche: bool = False) -> list[SimpleNamespace]:
    """A row of 1 m crates along y = 12 m on 1 m tiles shifted ``offset`` m from the navigation grid, with a 1 m doorway at
    x 8 to 9 (+ offset); ``niche``: the doorway is a 1 m niche, closed on the north side by one more crate."""
    row = [_crate(k + offset + 0.5, 12.0) for k in range(3, 14) if k not in (8,)]
    return row + ([_crate(8.5 + offset, 11.0)] if niche else [])


@pytest.mark.parametrize("offset", [i * 0.05 for i in range(10)])
def test_an_ordinary_doorway_is_walked_through_at_every_offset_to_the_grid_both_ways_and_out_of(offset: float) -> None:
    """A gap of 1 m between crates leaves 0.4 m for the middle of 0.6 m feet: it holds no middle of the 0.5 m grid at some
    offsets, and the route is given all the same; somebody standing in it, or in a niche of 1 m, gets out."""
    world, door = _room(), 8.5 + offset
    solids = _doorway(offset)
    for start, goal in (((door, 9.0), (door, 15.0)), ((door, 15.0), (door, 9.0)), ((door, 12.0), (door, 16.0)), ((door, 12.0), (door, 8.0))):
        route = world.path((*start, 0.0), (*goal, 0.0), solids, half=(0.297, 0.1875))
        assert route, (start, goal)
        assert _walk(world, _walker(*start), route, solids) < 0.1, (start, goal)
    niche = _doorway(offset, niche=True)
    out = world.path((door, 11.6, 0.0), (door, 15.0, 0.0), niche, half=(0.297, 0.1875))
    assert out and _walk(world, _walker(door, 11.6), out, niche) < 0.1, "out of a niche"
    who = _walker(door, 12.0)
    walking = FloorRoute([(door * PX, 16.0 * PX, 0.0)], speed=60.0, wait=0.0)
    for _ in range(400):
        walking.update(world, who, 1 / 20, [*solids, who], sweep=move)
    assert math.dist(_feet(who), (door, 16.0)) < 0.1, "walked out of the doorway by FloorRoute"


def test_a_point_behind_a_door_that_opens_is_asked_for_again_at_once() -> None:
    """Shut in by eight crates (the door is one of them): no way, and the next asking is a while off (1, 2, 4 ... s); when the
    door goes from the room's solids the walker is on its way within a second or two, not at the end of that wait."""
    world = _room()
    ring = [_crate(10.0 + dx, 10.0 + dy) for dx in (-1.0, 0.0, 1.0) for dy in (-1.0, 0.0, 1.0) if dx or dy]
    who = _walker(4.0, 4.0)
    solids = [*ring, who]
    route = FloorRoute([(10.0 * PX, 10.0 * PX, 0.0)], speed=60.0, wait=0.0)
    for _ in range(20 * 20):  # (twenty seconds shut: the waits have grown)
        route.update(world, who, 1 / 20, solids, sweep=move)
    assert math.dist(_feet(who), (10.0, 10.0)) > 3.0
    solids.remove(ring[3])  # the door (west of the middle) opens
    for tick in range(20 * 20):
        route.update(world, who, 1 / 20, solids, sweep=move)
        if math.dist(_feet(who), (10.0, 10.0)) < 0.1:
            break
    assert tick < 20 * 9, f"arrived after {tick / 20:.1f} s"


def test_a_goal_or_start_touching_a_crate_off_the_grid_has_a_route_from_every_offset() -> None:
    """A crate at (10.1, 10.2), off the 0.5 m grid: seven places along each side, flush to 20 cm clear, as start and as goal, a
    route is given (the last cell's middle, or the places beside it, may lie in the crate grown by the feet; the goal is then
    walked to straight)."""
    box = entity_aabb(_walker(0.0, 0.0))
    hw, hh = box.w / 2 / PX, box.h / 2 / PX
    cx, cy, crate, world, missing = 10.1, 10.2, _crate(10.1, 10.2), _room(), []
    for g in (1e-4, 0.05, 0.1, 0.2):
        for k in range(7):
            t = -0.45 + 0.15 * k
            for x, y in ((cx - 0.5 - hw - g, cy + t), (cx + 0.5 + hw + g, cy + t), (cx + t, cy - 0.5 - hh - g), (cx + t, cy + 0.5 + hh + g)):
                far = (x + (x - cx) * 8, y + (y - cy) * 8)
                for a, b in (((x, y), far), (far, (x, y))):
                    if not world.path((*a, 0.0), (*b, 0.0), [crate], half=(hw, hh)):
                        missing.append((round(a[0], 2), round(a[1], 2), round(b[0], 2), round(b[1], 2)))
    assert not missing, (len(missing), missing[:5])


@pytest.mark.parametrize("change", ["a structure of the model moved", "the floors and walls were settled again"])
def test_a_point_with_no_way_is_asked_for_again_when_a_structure_of_the_model_changes(monkeypatch: pytest.MonkeyPatch, change: str) -> None:
    """A gate of the model opens or moves (its pose, ``World.layout``): not only solid sprites change what has a way."""
    world = _room()
    ring = [_crate(10.0 + dx, 10.0 + dy) for dx in (-1.0, 0.0, 1.0) for dy in (-1.0, 0.0, 1.0) if dx or dy]
    who, asked, plan = _walker(4.0, 4.0), [], World.path_search

    def counted(self: World, *args: Any, **kwargs: Any) -> Any:
        asked.append(1)
        return plan(self, *args, **kwargs)

    monkeypatch.setattr(World, "path_search", counted)
    route = FloorRoute([(10.0 * PX, 10.0 * PX, 0.0)], speed=60.0, wait=0.0)
    for _ in range(20 * 20):
        route.update(world, who, 1 / 20, [*ring, who], sweep=move)
    before = len(asked)
    if "moved" in change:
        world.pose["gate"] = (0.0, 1.0, 0.0)
    else:
        world.layout += 1
    for _ in range(20 * 2):
        route.update(world, who, 1 / 20, [*ring, who], sweep=move)
    assert len(asked) > before, "asked for again within two seconds, not when the wait of seconds was over"


# ---- the room's store of checks: long and hopeless searches are spread over updates, the walker standing meanwhile -------------


def _big_room() -> World:
    world = World(parse_hd2d({"ground": {"to": [2048, 1536]}}), {})  # 64 x 48 m
    world.path((1.0, 1.0, 0.0), (2.0, 1.0, 0.0))  # (a first, short way: the cells it meets are worked out)
    return world


def _ringed(x: float, y: float) -> list[SimpleNamespace]:
    return [_crate(x + dx, y + dy) for dx in (-1.0, 0.0, 1.0) for dy in (-1.0, 0.0, 1.0) if dx or dy]


class _Counting:
    """World.stand calls, per update (the unit the room's store is spent in)."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.calls, original = 0, World.stand

        def counted(world: World, *args: Any, **kwargs: Any) -> Any:
            self.calls += 1
            return original(world, *args, **kwargs)

        monkeypatch.setattr(World, "stand", counted)


def _walk_to(world: World, who: SimpleNamespace, goal: tuple[float, float], solids: list[Any], dt: float = 1 / 60) -> FloorRoute:
    route = FloorRoute([(goal[0] * PX, goal[1] * PX, 0.0)], speed=60.0, wait=0.0)
    route.update(world, who, dt, [*solids, who], sweep=move)
    return route


def test_a_hopeless_search_is_spread_and_no_update_costs_more_than_the_store(monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.hd2d.search import STORE_MAX, STORE_RATE

    world, who, count = _big_room(), _walker(1.0, 1.0), _Counting(monkeypatch)
    solids = _ringed(50.0, 30.0)
    said: list[Any] = []
    route = FloorRoute([(50.0 * PX, 30.0 * PX, 0.0)], speed=60.0, wait=0.0, on_stuck=lambda body, point: said.append(point))
    most, updates, start = 0, 0, _feet(who)
    while not said and updates < 1200:
        before = count.calls
        route.update(world, who, 1 / 60, [*solids, who], sweep=move)
        most, updates = max(most, count.calls - before), updates + 1
        assert not said or _feet(who) == start, "it stands while the way is looked for"
    assert said, "in the end there is no way, said once"
    assert most <= STORE_MAX + 300, most  # (one expansion over at most, paid back from the next fill)
    assert updates > 60, f"{updates} updates: a hopeless search is spread (about {98000 / STORE_RATE:.1f} s of game time)"
    assert all(_feet(who) == start for _ in (0,)), "and it has not moved"


def test_an_ordinary_way_is_found_in_the_update_that_asks_after_a_quiet_second() -> None:
    world, who = _big_room(), _walker(10.0, 10.0)
    world.planner().store = 0.0  # (something has just spent it all)
    idle, ticker = _walker(1.0, 1.0), FloorRoute([(2.0 * PX, 1.0 * PX, 0.0)], speed=60.0, wait=5.0)
    for _ in range(60):  # (a quiet second: somebody updated, nobody searched)
        ticker.update(world, idle, 1 / 60, [idle], sweep=move)
    route = _walk_to(world, who, (30.0, 10.0), [])  # (20 m)
    assert route.path, "found in the first update"


def test_four_hopeless_searches_do_not_hold_up_an_ordinary_one_for_long() -> None:
    world = _big_room()
    hopeless = [(_walker(1.0 + k, 1.0), FloorRoute([(50.0 * PX, (30.0 + 4 * k) * PX, 0.0)], speed=60.0, wait=0.0)) for k in range(4)]
    solids = [s for k in range(4) for s in _ringed(50.0, 30.0 + 4 * k)]
    ordinary, ride = _walker(10.0, 10.0), FloorRoute([(30.0 * PX, 10.0 * PX, 0.0)], speed=60.0, wait=0.0)
    world.planner().store = 0.0
    for tick in range(600):
        for who, route in hopeless:
            route.update(world, who, 1 / 60, [*solids, who], sweep=move)
        ride.update(world, ordinary, 1 / 60, [*solids, ordinary], sweep=move)
        if ride.path:
            break
    assert ride.path and tick <= 40, f"the ordinary way took {tick} updates ({tick / 60:.2f} s at 60 Hz) behind four hopeless ones"


@pytest.mark.parametrize("dt", [1 / 60, 1 / 20])
def test_a_long_way_starts_at_the_same_game_time_at_60_and_at_20_hz(dt: float) -> None:
    """A way of about 36,600 checks across the 64 x 48 m room: its walker starts when the store has paid for it, at the same game
    time (within one update of 20 Hz) whatever the update rate."""
    world, who = _big_room(), _walker(1.0, 2.0)
    route = FloorRoute([(60.0 * PX, 44.0 * PX, 0.0)], speed=60.0, wait=0.0)
    updates = 0
    while not route.path and updates < 1000:
        route.update(world, who, dt, [who], sweep=move)
        updates += 1
    assert route.path
    seconds = updates * dt
    assert abs(seconds - 1.25) <= 0.1, f"{seconds:.2f} s at {1 / dt:.0f} Hz"


def test_a_search_whose_walker_is_removed_is_dropped_by_the_room() -> None:
    world, solids = _big_room(), _ringed(50.0, 30.0)
    gone, gone_route = _walker(1.0, 1.0), FloorRoute([(50.0 * PX, 30.0 * PX, 0.0)], speed=60.0, wait=0.0)
    other, other_route = _walker(5.0, 5.0), FloorRoute([(6.0 * PX, 5.0 * PX, 0.0)], speed=60.0, wait=0.0)
    for _ in range(3):
        gone_route.update(world, gone, 1 / 60, [*solids, gone], sweep=move)
        other_route.update(world, other, 1 / 60, [other], sweep=move)
    assert gone_route._search is not None and world.planner().queue
    for _ in range(200):  # (removed: only the other one is updated)
        other_route.update(world, other, 1 / 60, [other], sweep=move)
    assert world.planner().queue == []


def test_a_walker_taken_to_another_room_or_a_game_loaded_in_mid_search_leaves_nothing_behind() -> None:
    first, solids = _big_room(), _ringed(50.0, 30.0)
    who, route = _walker(1.0, 1.0), FloorRoute([(50.0 * PX, 30.0 * PX, 0.0)], speed=60.0, wait=0.0)
    for _ in range(5):
        route.update(first, who, 1 / 60, [*solids, who], sweep=move)
    started = route._search
    assert started is not None and started.state == "searching"
    second = _big_room()  # (another room: a saved game loaded, a door taken)
    for _ in range(2):  # (the first update finds its old search is not this room's, the next asks again)
        route.update(second, who, 1 / 60, [*solids, who], sweep=move)
    assert route._search is not started and [s for s in second.planner().queue] == [route._search], "a search of its own, in its own room"
    loaded, loaded_route = _big_room(), FloorRoute([(30.0 * PX, 30.0 * PX, 0.0)], speed=60.0, wait=0.0)  # (the loaded game's walker)
    loaded_route.update(loaded, _walker(10.0, 30.0), 1 / 60, [], sweep=move)
    assert loaded_route.path and loaded.planner().queue == [], "a fresh one: nothing of the old search"


def _wolves(count: int) -> tuple[Any, World, list[Any]]:
    """A 64 x 48 m room with a long wall, and ``count`` enemies west of it whose homes are east: each is held up by the wall."""
    from engine.hd2d.world import Wall
    from tests.test_pattern_attacker_pack import Room
    from tests.test_pattern_attacker_way_home import PATTERN

    world = World(parse_hd2d({"ground": {"to": [64 * PX, 48 * PX]}}), {})
    world.walls = world.walls + [Wall("long", (20.0, 4.0, 0.0), (21.0, 24.0, 3.0)), Wall("cap", (12.0, 23.0, 0.0), (21.0, 24.0, 3.0))]
    world._nav = None
    room = Room()
    room.window.hd2d_world = world
    room.hero.center_x = room.hero.center_y = 9e5
    wolves = []
    for k in range(count):
        rat = room.enemy(f"Rat{k}", 18.0 * PX, patterns=[PATTERN], speed=96.0, aggro_range=1.0, leash_range=20000.0)
        entity: Any = rat.entity
        entity.center_y = (8.0 + 1.2 * k) * PX
        entity.mesh_entity_data.setdefault("elevation", 0.0)
        rat.home = (24.0, 8.0 + 1.2 * k)
        wolves.append(rat)
    return room, world, wolves


def test_an_enemy_going_home_and_a_patrol_with_no_way_search_in_one_room_without_dropping_each_others_search(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """The way home and FloorRoute share the room's planner: both must name the room the same way (``plan_sig``), or each one's
    poll throws the other's search away, no route is found and the patrol never says it has no way."""
    from engine.behaviours.auto_attack import centre_m

    room, world, wolves = _wolves(1)
    solids = _ringed(50.0, 10.0)
    room.window.scene_controller.solid_sprites = solids
    body = SimpleNamespace(center_x=2.0 * PX, center_y=40.0 * PX, mesh_behaviours=["FloorRoute"],
                           mesh_entity_data={"elevation": 0.0, "components": {"collider": {"kind": "box", "w": 19, "h": 12}}})
    said: list[int] = []
    patrol = FloorRoute([(50.0 * PX, 10.0 * PX, 0.0)], speed=60.0, wait=0.0, on_stuck=lambda *_: said.append(1))
    import engine.physics_runtime as pr

    monkeypatch.setattr(pr, "move_entity_with_physics", move)  # (stand-in sprites: the authority's Arcade-free twin of the same move)
    for _ in range(20 * 60):
        patrol.update(world, body, 1 / 60, solids + [body], sweep=move)
        wolves[0].update(1 / 60)
    assert math.dist(centre_m(wolves[0].entity), (24.0, 8.0)) < 0.3, "the enemy held up by the wall walked home"
    assert said == [1], "the patrol shut in by crates said once that it has no way"


def test_ten_enemies_going_home_are_served_one_after_the_other_as_before_the_planner_and_a_patrol_is_not_held_up(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """Ten enemies held up by a wall ask for a way home at once: the way home spends 80 checks a frame, the searches one after the
    other (the order of trunk), not in turns of 500: the ones that have a way have it by 3.8 s at 60 Hz (trunk: 3.6 s). A patrol with
    a free way of 14 m in the same room is not held up behind them: it sets off within a few updates of asking (they have their own line)."""
    import engine.physics_runtime as pr

    room, world, wolves = _wolves(10)
    body = SimpleNamespace(center_x=2.0 * PX, center_y=40.0 * PX, mesh_behaviours=["FloorRoute"],
                           mesh_entity_data={"elevation": 0.0, "components": {"collider": {"kind": "box", "w": 19, "h": 12}}})
    patrol = FloorRoute([(16.0 * PX, 40.0 * PX, 0.0)], speed=60.0, wait=0.0)
    found: list[tuple[int, float]] = []
    set_off = None
    monkeypatch.setattr(pr, "move_entity_with_physics", move)
    for i in range(8 * 60):
        for k, rat in enumerate(wolves):
            rat.update(1 / 60)
            if rat._way.route and k not in [f[0] for f in found]:
                found.append((k, i / 60))
        if i >= 60:  # (a second on: they are all in the queue for their way home)
            patrol.update(world, body, 1 / 60, [body], sweep=move)
            if set_off is None and patrol.path:
                set_off = i - 60
    assert len(found) >= 4 and max(t for _k, t in found) <= 3.8, found
    assert set_off is not None and set_off <= 5, f"the patrol's way was found at update {set_off}"


def test_a_search_works_out_only_the_cells_it_meets_and_finds_the_way_a_whole_grid_does() -> None:
    """The routes' grid is filled as a search asks for cells (paid from the search's own checks), not all at once at the first."""
    lazy, whole = (World(parse_hd2d({"ground": {"to": [2048, 1536]}}), {}) for _ in range(2))  # (64 x 48 m)
    assert lazy._nav is None
    route = lazy.path((2.0, 2.0, 0.0), (22.0, 2.0, 0.0), [])
    worked = len(lazy._nav or {}) + len(lazy._nav_none)
    assert route and 0 < worked < 0.15 * 12288, f"{worked} of 12,288 cells worked out for a way of 20 m"
    assert not lazy._nav_all
    whole._nav_grid()
    assert whole.path((2.0, 2.0, 0.0), (22.0, 2.0, 0.0), []) == route
    assert whole._nav_all and len(whole._nav or {}) == 12288
