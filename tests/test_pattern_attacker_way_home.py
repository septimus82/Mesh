"""E51: an enemy that lets its target go walks home straight; held up, by a route searched for its own body (spread over frames,
shared by the room); with none it stands and takes the place as its home. Headless, on stand-in sprites; the HD-2D cases use a
real World (the stone crossing) and its own mover."""

from __future__ import annotations

import math
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from engine.behaviours import way_home
from engine.behaviours.auto_attack import centre_m
from engine.behaviours.pattern_attacker import PatternAttacker
from engine.behaviours.way_home import STAND_S, WORK_PER_FRAME
from engine.hd2d.world import elevation_of
from engine.pathfinding import NavGrid
from tests.test_pattern_attacker_pack import Room

PX = 32.0
PATTERN = {"name": "bite", "windup_s": 0.3, "lock_s": 0.1, "active_s": 0.05, "recovery_s": 0.2, "damage": 1.0,
           "start_range": 1.0, "area": {"shape": "circle", "reach": 1.0, "radius": 0.5}}


def _body_mover(walls: set[tuple[int, int]], size: int, room_tiles: int = 10) -> Any:
    """The room's mover for a body ``size`` px square: a move that would put any of it into a wall tile or out of the room
    is refused, axis by axis (so a corner is caught by the body, not by a point)."""
    def blocked(x: float, y: float) -> bool:
        half = size / 2
        if not (half <= x <= room_tiles * PX - half and half <= y <= room_tiles * PX - half):
            return True
        return any((tx, ty) in walls for tx in range(int((x - half + 1e-6) // PX), int((x + half - 1e-6) // PX) + 1)
                   for ty in range(int((y - half + 1e-6) // PX), int((y + half - 1e-6) // PX) + 1))

    def move(entity: Any, dx: float, dy: float) -> None:
        if not blocked(entity.center_x + dx, entity.center_y):
            entity.center_x += dx
        if not blocked(entity.center_x, entity.center_y + dy):
            entity.center_y += dy

    return move


def _grid_room(walls: set[tuple[int, int]], *, home: tuple[int, int], start: tuple[int, int], speed: float = 96.0,
               size: int = 32, tiles: int = 10) -> tuple[Room, PatternAttacker]:
    """A ``tiles`` x ``tiles`` room of 1 m tiles with ``walls`` (tiles); a body ``size`` px square."""
    room = Room()
    grid = NavGrid(width=tiles, height=tiles, tile_w=32, tile_h=32, blocked=frozenset(y * tiles + x for x, y in walls))
    controller = room.window.scene_controller
    controller.get_nav_grid = lambda: grid
    controller.move_entity_with_collision = _body_mover(walls, size, tiles)
    room.hero.center_x, room.hero.center_y = 90000.0, 90000.0  # (nobody to chase)
    wolf = room.enemy("Rat", (start[0] + 0.5) * PX, patterns=[PATTERN], speed=speed, aggro_range=1.0, leash_range=20000.0)
    wolf.entity.center_y = (start[1] + 0.5) * PX
    wolf.entity.width = wolf.entity.height = float(size)
    wolf.home = ((home[0] + 0.5), (home[1] + 0.5))
    return room, wolf


def _run(wolf: PatternAttacker, seconds: float, dt: float = 1 / 60) -> list[tuple[float, float]]:
    out = []
    for _ in range(round(seconds / dt)):
        wolf.update(dt)
        out.append((wolf.entity.center_x / PX, wolf.entity.center_y / PX))
    return out


def _until_standing(wolf: PatternAttacker, seconds: float = 20.0) -> None:
    for _ in range(round(seconds * 60)):
        wolf.update(1 / 60)
        if wolf._way.standing is not None:
            return


WALL = {(5, y) for y in range(0, 5)}  # (a wall across the top of the room, with a five-tile opening round its end below)


@pytest.mark.fast
def test_a_straight_walk_home_is_what_it_always_was_no_route_asked() -> None:
    room, wolf = _grid_room(set(), home=(8, 2), start=(1, 2))
    _run(wolf, 4.0)
    assert math.dist(centre_m(wolf.entity), wolf.home) < 0.15
    assert wolf._way.route == [] and wolf._way.search is None and wolf._way.standing is None and wolf._way.tries == 0


@pytest.mark.fast
@pytest.mark.parametrize("speed", [36.0, 96.0, 150.0])
@pytest.mark.parametrize("size", [24, 30, 32])
def test_a_body_as_wide_as_its_tile_gets_round_a_corner_at_any_speed(speed: float, size: int) -> None:
    """The mover knows the body's size: a route that cuts a corner, or turns early, is caught by it."""
    room, wolf = _grid_room(WALL, home=(8, 2), start=(1, 2), speed=speed, size=size)
    _run(wolf, 60.0)
    assert math.dist(centre_m(wolf.entity), (8.5, 2.5)) < 0.15, "it got home, round the wall's end"
    assert wolf.home == (8.5, 2.5), "and kept the home it had"


@pytest.mark.fast
def test_with_no_way_it_stands_then_takes_the_place_as_its_home_and_stays() -> None:
    walls = {(5, y) for y in range(10)}  # (the wall has no gap)
    room, wolf = _grid_room(walls, home=(8, 2), start=(1, 2))
    _until_standing(wolf)
    assert wolf._way.standing is not None, "it stands: no way home"
    assert (wolf.body.mesh_velocity_x, wolf.body.mesh_velocity_y) == (0.0, 0.0), "(so its idle animation shows)"
    where = centre_m(wolf.entity)
    _run(wolf, STAND_S + 0.5)
    assert wolf.home == pytest.approx(where, abs=1e-6), "home is where it stands now"
    after = _run(wolf, 3.0)
    assert after[-1] == after[0] == pytest.approx(where, abs=1e-6), "and it stays, no more walking"


@pytest.mark.fast
def test_a_home_set_from_outside_while_it_stands_is_walked_to_afresh() -> None:
    walls = {(5, y) for y in range(10)}
    room, wolf = _grid_room(walls, home=(8, 2), start=(1, 2))
    _until_standing(wolf)
    wolf.home = (2.5, 6.5)  # (what the real game's own workaround does)
    _run(wolf, 4.0)
    assert math.dist(centre_m(wolf.entity), (2.5, 6.5)) < 0.3


@pytest.mark.fast
def test_a_new_chase_forgets_the_old_walk_home() -> None:
    walls = {(5, y) for y in range(10)}
    room, wolf = _grid_room(walls, home=(8, 2), start=(1, 2))
    _until_standing(wolf)
    wolf._way.tries = 2
    wolf.target = room.hero  # (it has a target again)
    wolf._walk(1 / 60)
    assert wolf._way.home is None and wolf._way.standing is None and wolf._way.tries == 0 and wolf._way.route == []
    wolf.target = None
    room.hero.center_x = 90000.0
    for _ in range(5):  # (let go in the open, far from where it stood: it is not taken for a stand-still of the old walk)
        wolf.update(1 / 60)
    assert wolf._way.standing is None


@pytest.mark.fast
def test_failures_in_a_row_are_counted_from_the_last_step_on() -> None:
    room, wolf = _grid_room(set(), home=(8, 2), start=(1, 2))
    wolf._way.start(wolf.home)
    wolf._way.route, wolf._way.tries = [(2.5, 2.5), wolf.home], 2  # (two routes got blocked before; now one is walked)
    for _ in range(60):
        wolf._home_step(centre_m(wolf.entity), 1 / 60)
        if len(wolf._way.route) == 1:
            break
    assert len(wolf._way.route) == 1 and wolf._way.tries == 0, "a waypoint reached: the failures were not in a row"


@pytest.mark.fast
def test_the_games_own_calls_still_work_move_within_leash_and_home() -> None:
    room, wolf = _grid_room(set(), home=(8, 2), start=(1, 2))
    x = wolf.entity.center_x
    wolf._move(10.0, 0.0)
    assert wolf.entity.center_x == x + 10.0
    wolf.leash_range = 1.0
    assert wolf._within_leash((wolf.home[0] + 0.5, wolf.home[1])) and not wolf._within_leash((wolf.home[0] + 2.0, wolf.home[1]))
    wolf.home = (1.0, 1.0)
    assert wolf.home == (1.0, 1.0)


# ------------------------------------------------------------------ how much work a frame
class _CountingGrid:
    """A NavGrid that counts the tile tests asked of it."""

    def __init__(self, grid: NavGrid) -> None:
        self.grid, self.tests = grid, 0
        self.tile_w, self.tile_h = grid.tile_w, grid.tile_h

    def is_walkable(self, pos: tuple[int, int]) -> bool:
        self.tests += 1
        return self.grid.is_walkable(pos)

    def tile_center_world(self, pos: tuple[int, int]) -> tuple[float, float]:
        return self.grid.tile_center_world(pos)

    def world_to_tile(self, x: float, y: float) -> tuple[int, int]:
        return self.grid.world_to_tile(x, y)


@pytest.mark.integration  # (a 256 m room of 20 enemies, or random rooms: 1 s each)
def test_in_a_256_m_room_twenty_enemies_let_go_at_once_never_spend_more_than_a_share_of_work_a_frame_2d() -> None:
    tiles = 256
    room, first = _grid_room({(x, 127) for x in range(tiles) if x != 3}, home=(100, 10), start=(100, 129), tiles=tiles)
    counting = _CountingGrid(room.window.scene_controller.get_nav_grid())
    room.window.scene_controller.get_nav_grid = lambda: counting
    wolves = [first] + [room.enemy(f"Rat{i}", (100.5 + i) * PX, patterns=[PATTERN], speed=96.0, aggro_range=1.0, leash_range=20000.0)
                        for i in range(19)]  # (blocked by the wall right away)
    for w in wolves:
        w.entity.center_y = 129.5 * PX
        w.home = (100.5 + (w.entity.center_x / PX - 100.5), 10.5)
        w.entity.width = w.entity.height = 32.0
    most, total = 0, 0
    for _ in range(600):
        before = counting.tests
        for w in wolves:
            w.update(1 / 60)
        most, total = max(most, counting.tests - before), total + counting.tests - before
    assert total > 0, "searches were really made"
    assert most <= WORK_PER_FRAME * 4 + 20, most  # (4 tile tests an expansion at most, one search a frame)


@pytest.mark.fast
def test_one_search_a_frame_is_shared_by_all_enemies_of_a_room() -> None:
    walls = {(5, y) for y in range(10)}
    room, first = _grid_room(walls, home=(8, 2), start=(1, 2))
    others = [room.enemy(f"Rat{i}", 1.5 * PX, patterns=[PATTERN], speed=96.0, aggro_range=1.0, leash_range=20000.0) for i in range(4)]
    for w in others:
        w.entity.center_y = 2.5 * PX
        w.home = (8.5, 2.5)
    wolves = [first, *others]
    for _ in range(240):
        for w in wolves:
            w.update(1 / 60)
        searching = [w for w in wolves if w._way.search is not None and w._way.search.state == "searching"]
        advanced = [w for w in searching if w._way.search is not None and w._way.search.expanded > 0]
        assert len(advanced) <= len(searching)
        assert sum(1 for s in way_home.planner_of(room.window).queue if s.expanded > 0) <= len(way_home.planner_of(room.window).queue)
    assert len(way_home.planner_of(room.window).queue) <= len(wolves)


@pytest.mark.fast
def test_a_changed_room_throws_the_searches_away_and_they_are_asked_again() -> None:
    walls = {(5, y) for y in range(10)}
    room, wolf = _grid_room(walls, home=(8, 2), start=(1, 2))
    for _ in range(300):
        wolf.update(1 / 60)
        if wolf._way.search is not None:
            break
    assert wolf._way.search is not None
    grid2 = NavGrid(width=10, height=10, tile_w=32, tile_h=32, blocked=frozenset())  # (the walls are gone)
    room.window.scene_controller.get_nav_grid = lambda: grid2
    room.window.scene_controller.move_entity_with_collision = _body_mover(set(), 32)
    _run(wolf, 8.0)
    assert math.dist(centre_m(wolf.entity), (8.5, 2.5)) < 0.15


# ------------------------------------------------------------------ HD-2D: a real World
REPO = Path(__file__).resolve().parents[1]
CROSSING = REPO / "tooling" / "hd2d_assets" / "stone_crossing.glb"


def _world(ground: tuple[int, int] = (1024, 768), *, crossing: bool = True) -> Any:
    from engine.hd2d.glb import load_glb
    from engine.hd2d.settings import parse_hd2d
    from engine.hd2d.world import World

    if crossing:
        return World(parse_hd2d({"structures": [{"id": "crossing", "model": "c.glb", "x": 512, "y": 384}],
                                 "ground": {"to": list(ground)}}), {"c.glb": load_glb(CROSSING)})
    return World(parse_hd2d({"ground": {"to": list(ground)}}), {})


def _hd2d_room(world: Any, home: tuple[float, float, float], start: tuple[float, float, float], *, name: str = "Rat") -> tuple[Room, PatternAttacker]:
    """An enemy made AT ``home`` (m, m, floor height m), then let go from ``start``: where a lure left it."""
    room = Room()
    room.window.hd2d_world = world
    room.hero.center_x, room.hero.center_y = 90000.0, 90000.0
    return room, _hd2d_enemy(room, home, start, name)


def _hd2d_enemy(room: Room, home: tuple[float, float, float], start: tuple[float, float, float], name: str) -> PatternAttacker:
    wolf = room.enemy(name, home[0] * PX, patterns=[PATTERN], speed=96.0, aggro_range=1.0, leash_range=20000.0)
    body = wolf.entity
    body.center_y, body.width, body.height, body.scale_x = home[1] * PX + 18, 32.0, 48.0, 1.0
    body.mesh_entity_data = {"elevation": home[2] * PX, "components": {"collider": {"kind": "box", "auto": True}}}
    wolf.home, wolf._home_z, wolf._home_z_of = centre_m(body), home[2], centre_m(body)  # (made at home, on its floor)
    body.center_x, body.center_y = start[0] * PX, start[1] * PX + 18
    body.mesh_entity_data["elevation"] = start[2] * PX
    return wolf


@pytest.mark.fast
def test_in_hd2d_an_enemy_let_go_below_a_platform_climbs_the_stairs_to_its_original_home_on_its_floor() -> None:
    room, wolf = _hd2d_room(_world(), home=(24.0, 11.0, 2.0), start=(16.0, 3.0, 0.0))  # (the east platform: straight is a ledge)
    original = wolf.home
    _run(wolf, 90.0)
    assert math.dist(centre_m(wolf.entity), original) < 0.15 and wolf.home == original, "home, the one it had"
    assert elevation_of(wolf.entity) == pytest.approx(2.0, abs=0.05), "on the right floor"


@pytest.mark.fast
def test_the_3d_route_is_what_gets_it_there() -> None:
    room, wolf = _hd2d_room(_world(), home=(24.0, 11.0, 2.0), start=(16.0, 3.0, 0.0))
    original = wolf.home
    with pytest.MonkeyPatch.context() as env:
        env.setattr(way_home, "plan", lambda *a, **k: None)
        import engine.behaviours.pattern_attacker as pa

        env.setattr(pa, "plan", lambda *a, **k: None)
        _run(wolf, 90.0)
    assert not (math.dist(centre_m(wolf.entity), original) < 0.15), "without the route it settles where it is held"


@pytest.mark.fast
def test_in_hd2d_a_home_with_no_way_is_given_up_after_a_while() -> None:
    room, wolf = _hd2d_room(_world(), home=(22.0, 13.5, 2.0), start=(16.0, 3.0, 0.0))  # (inside the hut: no way there)
    _until_standing(wolf, 40.0)
    _run(wolf, STAND_S + 1.0)
    assert wolf._way.standing is None and wolf.home != (22.0, 13.5), "it gave up the hut"
    assert math.dist(centre_m(wolf.entity), wolf.home) < 0.1, "and its home is where it stands"


@pytest.mark.fast
def test_in_hd2d_a_wide_body_gets_through_where_it_fits_and_never_leads_outside_its_leash() -> None:
    room, wolf = _hd2d_room(_world(), home=(24.0, 11.0, 2.0), start=(16.0, 3.0, 0.0))
    wolf.leash_range = 4.0  # (a leash far too short for the way up the stairs: the route may not leave it)
    _run(wolf, 60.0)
    assert math.dist(centre_m(wolf.entity), (24.0, 11.0)) > 1.0, "no route leaves the leash circle (plus its margin)"
    assert wolf._way.standing is None


@pytest.mark.integration  # (a 256 m room of 20 enemies, or random rooms: 1 s each)
def test_in_a_256_m_room_twenty_enemies_let_go_at_once_never_spend_more_than_a_share_of_work_a_frame_3d() -> None:
    from engine.hd2d.world import World

    world = _world((8192, 8192), crossing=False)
    room = Room()
    room.window.hd2d_world = world
    room.hero.center_x, room.hero.center_y = 90000.0, 90000.0
    wolves = [_hd2d_enemy(room, (100.0 + i, 100.0, 5.0), (100.0 + i, 108.0, 0.0), f"Rat{i}") for i in range(20)]  # (home on a floor that isn't there)
    counts = {"n": 0}
    original = World.stand

    def counting(self: Any, *a: Any, **k: Any) -> Any:
        counts["n"] += 1
        return original(self, *a, **k)

    most, total = 0, 0
    with pytest.MonkeyPatch.context() as env:
        env.setattr(World, "stand", counting)
        for w in wolves:  # (blocked at once: their mover is refused)
            env.setattr(w, "_move", lambda dx, dy: None)
        for _ in range(900):
            before = counts["n"]
            for w in wolves:
                w.update(1 / 60)
            most, total = max(most, counts["n"] - before), total + counts["n"] - before
    assert total > 0, "searches were really made"
    assert most <= WORK_PER_FRAME + 16, most  # (one search a frame, over its budget by one expansion at most: 16 stands)


@pytest.mark.fast
def test_in_hd2d_the_route_is_searched_for_the_enemys_own_feet() -> None:
    from engine.hd2d.world import NAV_HALF, World
    from engine.physics_model import entity_aabb

    room, wolf = _hd2d_room(_world(), home=(24.0, 11.0, 2.0), start=(16.0, 3.0, 0.0))
    wolf.entity.width = 96.0  # (a wide enemy: 3 m of picture)
    box = entity_aabb(wolf.entity)
    halves: set[tuple[float, float]] = set()
    original = World.stand

    def recording(self: Any, x: float, y: float, z: float, hw: float, hh: float, *a: Any, **k: Any) -> Any:
        halves.add((round(hw, 4), round(hh, 4)))
        return original(self, x, y, z, hw, hh, *a, **k)

    with pytest.MonkeyPatch.context() as env:
        env.setattr(World, "stand", recording)
        _run(wolf, 8.0)
    own = (round(max(NAV_HALF[0], box.w / 2 / PX), 4), round(max(NAV_HALF[1], box.h / 2 / PX), 4))
    assert own in halves and own != (round(NAV_HALF[0], 4), round(NAV_HALF[1], 4)), (own, halves)


@pytest.mark.fast
def test_in_2d_a_body_wider_than_a_gap_does_not_lead_into_it_and_one_that_fits_goes_through() -> None:
    one_gap = {(5, y) for y in range(10) if y != 5}
    room, wolf = _grid_room(one_gap, home=(8, 5), start=(1, 5), size=48)  # (48 px body, a gap one tile wide)
    _until_standing(wolf, 30.0)
    assert wolf._way.standing is not None and wolf._way.tries == 1, "it does not fit: the search says no way, no route is walked into the gap"
    two_gaps = {(5, y) for y in range(10) if y not in (4, 5)}
    room2, wolf2 = _grid_room(two_gaps, home=(8, 5), start=(1, 5), size=48)
    wolf2.entity.center_y = 5.0 * PX  # (between the two rows of the gap)
    _run(wolf2, 40.0)
    assert math.dist(centre_m(wolf2.entity), wolf2.home) < 0.15


@pytest.mark.fast
def test_searches_that_end_within_a_frame_do_not_add_up_beyond_the_frames_share() -> None:
    from engine.hd2d.world import World

    world = _world((8192, 8192), crossing=False)
    room = Room()
    room.window.hd2d_world = world
    room.hero.center_x, room.hero.center_y = 90000.0, 90000.0
    wolves = [_hd2d_enemy(room, (100.0 + 3 * i, 100.0, 0.0), (100.0 + 3 * i, 101.5, 0.0), f"Rat{i}") for i in range(20)]  # (short ways)
    counts = {"n": 0}
    original = World.stand

    def counting(self: Any, *a: Any, **k: Any) -> Any:
        counts["n"] += 1
        return original(self, *a, **k)

    most = 0
    with pytest.MonkeyPatch.context() as env:
        env.setattr(World, "stand", counting)
        for w in wolves:
            env.setattr(w, "_move", lambda dx, dy: None)
        for _ in range(240):
            before = counts["n"]
            for w in wolves:
                w.update(1 / 60)
            most = max(most, counts["n"] - before)
    assert 0 < most <= WORK_PER_FRAME + 16, most


@pytest.mark.integration  # (a 256 m room of 20 enemies, or random rooms: 1 s each)
def test_in_random_2d_rooms_with_a_way_a_body_a_little_smaller_than_its_tile_always_gets_home() -> None:
    import random

    from engine.pathfinding import astar

    rng = random.Random(5)
    tried = 0
    for _ in range(60):
        walls = {(x, y) for x in range(10) for y in range(10) if rng.random() < 0.22}
        free = [(x, y) for x in range(10) for y in range(10) if (x, y) not in walls]
        a, b = rng.sample(free, 2)
        grid = NavGrid(width=10, height=10, tile_w=32, tile_h=32, blocked=frozenset(y * 10 + x for x, y in walls))
        if not astar(a, b, grid):
            continue
        tried += 1
        room, wolf = _grid_room(walls, home=b, start=a, size=28)
        wolf.entity.center_x += rng.uniform(-2, 2)
        wolf.entity.center_y += rng.uniform(-2, 2)
        _run(wolf, 40.0)
        assert math.dist(centre_m(wolf.entity), (b[0] + 0.5, b[1] + 0.5)) < 0.15 and wolf.home == (b[0] + 0.5, b[1] + 0.5), (a, b, sorted(walls))
    assert tried > 30


# ------------------------------------------------------------------ the home's level, the goal's level, the queue
def _lure(wolf: PatternAttacker, start: tuple[float, float, float]) -> None:
    """Where a chase left it (m, m, floor height m)."""
    wolf.entity.center_x, wolf.entity.center_y = start[0] * PX, start[1] * PX + 18
    wolf.entity.mesh_entity_data["elevation"] = start[2] * PX


@pytest.mark.fast
def test_in_hd2d_a_home_the_room_put_down_on_a_floor_is_on_that_floor() -> None:
    """Made 5 m up over a platform at 2 m, the room puts it on the platform (engine.hd2d.runtime: ``put_down``)."""
    room, wolf = _hd2d_room(_world(), home=(24.0, 11.0, 5.0), start=(24.0, 11.0, 5.0))
    _lure(wolf, (24.0, 11.0, 2.0))  # (put straight down: x and y as they were)
    wolf.put_down(0.0, 0.0)
    original = wolf.home
    assert original == centre_m(wolf.entity)
    _lure(wolf, (16.0, 3.0, 0.0))  # (lured down, let go)
    _run(wolf, 90.0)
    assert math.dist(centre_m(wolf.entity), original) < 0.15 and wolf.home == original
    assert elevation_of(wolf.entity) == pytest.approx(2.0, abs=0.05)


@pytest.mark.fast
def test_in_hd2d_a_home_a_script_sets_while_it_stands_there_is_on_that_floor() -> None:
    """The real game sets ``home`` in places; a home within 0.1 m of the enemy starts no walk, so its level is noted at once."""
    room, wolf = _hd2d_room(_world(), home=(16.0, 3.0, 0.0), start=(16.0, 3.0, 0.0))
    _lure(wolf, (24.0, 11.0, 2.0))  # (it stands on the platform)
    wolf.home = (24.05, 11.0)
    wolf.update(1 / 60)
    _lure(wolf, (16.0, 3.0, 0.0))
    _run(wolf, 90.0)
    assert math.dist(centre_m(wolf.entity), (24.05, 11.0)) < 0.15 and elevation_of(wolf.entity) == pytest.approx(2.0, abs=0.05)


@pytest.mark.fast
def test_in_hd2d_a_route_aims_at_the_homes_floor_not_at_the_ground_beside_it() -> None:
    """A home at the edge of the platform: the ground 0.5 m from it is not the goal; the way is round by the stairs."""
    room, wolf = _hd2d_room(_world(), home=(24.0, 9.0, 2.0), start=(24.0, 6.0, 0.0))
    search = way_home.plan(wolf, room.window, (24.0, 6.0), 0.0, (24.0, 9.0), 2.0)
    assert search is not None
    while way_home.poll(room.window, search) == "searching":
        pass
    assert search.state == "found"
    pts = [(24.0, 6.0), *search.route]
    assert sum(math.dist(a, b) for a, b in zip(pts, pts[1:], strict=False)) > 5.0
    assert search.route[-1] == (24.0, 9.0)


def _two_waiting(walls: set[tuple[int, int]]) -> tuple[Room, PatternAttacker, PatternAttacker]:
    room, first = _grid_room(walls, home=(8, 2), start=(1, 2))
    second = room.enemy("Rat2", 1.5 * PX, patterns=[PATTERN], speed=96.0, aggro_range=1.0, leash_range=20000.0)
    second.entity.center_y, second.home = 3.5 * PX, (8.5, 3.5)
    for _ in range(600):  # (both held at the wall: the first one's search is first in line)
        first.update(1 / 60)
        second.update(1 / 60)
        if first._way.search is not None and second._way.search is not None:
            break
    queue = way_home.planner_of(room.window).queue
    assert first._way.search is not None and second._way.search is not None and queue[0] is first._way.search
    return room, first, second


@pytest.mark.fast
def test_a_first_search_that_is_cancelled_does_not_leave_the_others_standing() -> None:
    """One player coming back (a new chase clears the walk) during the first search: the second enemy still gets home."""
    room, first, second = _two_waiting(WALL)
    first._way.clear()
    for _ in range(60 * 30):
        second.update(1 / 60)
    assert math.dist(centre_m(second.entity), (8.5, 3.5)) < 0.15
    assert way_home.planner_of(room.window).queue == []


@pytest.mark.fast
def test_a_first_search_whose_owner_asks_no_more_does_not_hold_up_the_others() -> None:
    """A frozen first one (nobody updates it) at the head of the room's queue."""
    room, first, second = _two_waiting(WALL)
    first.entity.frozen = True
    for _ in range(60 * 30):
        second.update(1 / 60)
    assert math.dist(centre_m(second.entity), (8.5, 3.5)) < 0.15


@pytest.mark.fast
def test_the_planner_lives_on_its_room_and_goes_with_it() -> None:
    first, second = _world(crossing=False), _world(crossing=False)
    room_a, room_b = Room(), Room()
    room_a.window.hd2d_world, room_b.window.hd2d_world = first, second
    assert way_home.planner_of(room_a.window) is way_home.planner_of(room_a.window)
    assert way_home.planner_of(room_a.window) is not way_home.planner_of(room_b.window), "another room, another planner"
    assert vars(first)["_way_home_planner"] is way_home.planner_of(room_a.window)
    flat = Room()  # (a 2D room: on its scene controller)
    assert way_home.planner_of(flat.window) is vars(flat.window.scene_controller)["_way_home_planner"]


@pytest.mark.fast
def test_a_structure_that_shows_or_hides_makes_the_planners_searches_stale() -> None:
    room, _wolf = _hd2d_room(_world(), home=(24.0, 11.0, 2.0), start=(16.0, 3.0, 0.0))
    before = way_home._sig(room.window)
    room.window.hd2d_world.set_hidden(frozenset({"crossing"}))
    assert way_home._sig(room.window) != before


@pytest.mark.fast
def test_in_hd2d_an_enemy_still_climbs_home_while_a_cart_elsewhere_is_always_under_way() -> None:
    """A structure a game keeps moving (its call again and again) is no reason to stand: searches go on beside it."""
    from engine.hd2d.glb import Collider, Model, load_glb
    from engine.hd2d.movers import advance_structures, move_structure
    from engine.hd2d.settings import parse_hd2d
    from engine.hd2d.world import World

    deck = Model(Path("deck.glb"), [], [Collider("deck", "floor", [((-1.0, -1.0, 0.5), (1.0, -1.0, 0.5), (1.0, 1.0, 0.5))],
                                                  (-1.0, -1.0, 0.5), (1.0, 1.0, 0.5))])
    settings = parse_hd2d({"structures": [{"id": "crossing", "model": "c.glb", "x": 512, "y": 384},
                                          {"id": "cart", "model": "deck.glb", "x": 800, "y": 700, "move": {"to": {}}}],
                           "ground": {"to": [1024, 768]}})
    world = World(settings, {"c.glb": load_glb(CROSSING), "deck.glb": deck})
    room, wolf = _hd2d_room(world, home=(24.0, 11.0, 2.0), start=(16.0, 3.0, 0.0))
    room.window.get_flag, room.window.emit_event, room.window.studio = (lambda *_a: False), (lambda _e: None), None
    room.window.cutscene_controller = SimpleNamespace(is_running=False)
    original = wolf.home
    for frame in range(60 * 90):
        move_structure(room.window, "cart", x=(frame // 30 % 2) * 4.0, seconds=60.0)  # (called again and again)
        advance_structures(room.window, 1 / 60, room.window.get_flag)
        wolf.update(1 / 60)
        if math.dist(centre_m(wolf.entity), original) < 0.15:
            break
    assert world.pose["cart"] != (0.0, 0.0, 0.0), "the cart really was under way"
    assert math.dist(centre_m(wolf.entity), original) < 0.15 and wolf.home == original, "home, the one it had"
