"""E51: an enemy that lets its target go walks home straight; blocked, by a route the room's navigation finds; with none it
stands and takes the place as its home. Chasers keep a body apart (nobody is pushed). Headless, on stand-in sprites; the HD-2D
cases use a real World (the stone crossing) and its own mover."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import pytest

from engine.behaviours.pattern_attacker import PatternAttacker
from engine.behaviours.way_home import STAND_S, apart
from engine.pathfinding import NavGrid
from tests.test_pattern_attacker_pack import Room

pytestmark = pytest.mark.fast

PX = 32.0
PATTERN = {"name": "bite", "windup_s": 0.3, "lock_s": 0.1, "active_s": 0.05, "recovery_s": 0.2, "damage": 1.0,
           "start_range": 1.0, "area": {"shape": "circle", "reach": 1.0, "radius": 0.5}}


def _grid_room(walls: set[tuple[int, int]], *, home: tuple[int, int], start: tuple[int, int]) -> tuple[Room, PatternAttacker]:
    """A 10 x 10 tile room (1 m tiles) with ``walls`` (tiles); its mover refuses to enter one, axis by axis."""
    room = Room()
    grid = NavGrid(width=10, height=10, tile_w=32, tile_h=32, blocked=frozenset(y * 10 + x for x, y in walls))
    controller = room.window.scene_controller
    controller.get_nav_grid = lambda: grid

    def blocked(x: float, y: float) -> bool:
        return (int(x // PX), int(y // PX)) in walls or not (0 <= x < 320 and 0 <= y < 320)

    def move(entity: Any, dx: float, dy: float) -> None:
        if not blocked(entity.center_x + dx, entity.center_y):
            entity.center_x += dx
        if not blocked(entity.center_x, entity.center_y + dy):
            entity.center_y += dy

    controller.move_entity_with_collision = move
    room.hero.center_x, room.hero.center_y = 9000.0, 9000.0  # (nobody to chase)
    wolf = room.enemy("Rat", (start[0] + 0.5) * PX, patterns=[PATTERN], speed=96.0, aggro_range=1.0, leash_range=2000.0)
    wolf.entity.center_y = (start[1] + 0.5) * PX
    wolf.home = ((home[0] + 0.5), (home[1] + 0.5))
    return room, wolf


def _run(wolf: PatternAttacker, seconds: float, dt: float = 1 / 60) -> list[tuple[float, float]]:
    out = []
    for _ in range(round(seconds / dt)):
        wolf.update(dt)
        out.append((wolf.entity.center_x / PX, wolf.entity.center_y / PX))
    return out


def _until_standing(wolf: PatternAttacker, seconds: float = 6.0) -> None:
    for _ in range(round(seconds * 60)):
        wolf.update(1 / 60)
        if wolf._way.standing is not None:
            return


WALL = {(5, y) for y in range(0, 9)}  # (a wall across the room with a gap at the top, y = 9)


def test_a_straight_walk_home_is_what_it_always_was_no_route_asked() -> None:
    room, wolf = _grid_room(set(), home=(8, 2), start=(1, 2))
    _run(wolf, 4.0)
    assert math.dist((wolf.entity.center_x / PX, wolf.entity.center_y / PX), wolf.home) < 0.15
    assert wolf._way.route == [] and wolf._way.standing is None and wolf._way.tries == 0


def test_a_wall_across_the_way_is_walked_round_not_run_against() -> None:
    room, wolf = _grid_room(WALL, home=(8, 2), start=(1, 2))
    _run(wolf, 20.0)
    assert math.dist((wolf.entity.center_x / PX, wolf.entity.center_y / PX), wolf.home) < 0.3, "it got home, round the wall's end"
    assert wolf.home == (8.5, 2.5), "and its home is the one it had"


def test_with_no_way_it_stands_then_takes_the_place_as_its_home_and_stays() -> None:
    walls = {(5, y) for y in range(10)}  # (the wall has no gap)
    room, wolf = _grid_room(walls, home=(8, 2), start=(1, 2))
    _until_standing(wolf)
    assert wolf._way.standing is not None, "it stands: no way home"
    assert (wolf.body.mesh_velocity_x, wolf.body.mesh_velocity_y) == (0.0, 0.0), "(so its idle animation shows)"
    where = (wolf.entity.center_x, wolf.entity.center_y)
    _run(wolf, STAND_S + 0.5)
    assert wolf.home == pytest.approx((where[0] / PX, where[1] / PX), abs=1e-6), "home is where it stands now"
    after = _run(wolf, 3.0)
    assert after[-1] == after[0] == pytest.approx((where[0] / PX, where[1] / PX), abs=1e-6), "and it stays, no more walking"
    assert (wolf.body.mesh_velocity_x, wolf.body.mesh_velocity_y) == (0.0, 0.0)


def test_a_home_set_from_outside_while_it_stands_is_walked_to_afresh() -> None:
    walls = {(5, y) for y in range(10)}
    room, wolf = _grid_room(walls, home=(8, 2), start=(1, 2))
    _until_standing(wolf)
    assert wolf._way.standing is not None
    wolf.home = (2.5, 6.5)  # (what the real game's own workaround does)
    _run(wolf, 4.0)
    assert math.dist((wolf.entity.center_x / PX, wolf.entity.center_y / PX), (2.5, 6.5)) < 0.3


def test_the_games_own_calls_still_work_move_within_leash_and_home() -> None:
    room, wolf = _grid_room(set(), home=(8, 2), start=(1, 2))
    x = wolf.entity.center_x
    wolf._move(10.0, 0.0)
    assert wolf.entity.center_x == x + 10.0
    wolf.leash_range = 1.0
    assert wolf._within_leash((wolf.home[0] + 0.5, wolf.home[1])) and not wolf._within_leash((wolf.home[0] + 2.0, wolf.home[1]))
    wolf.home = (1.0, 1.0)
    assert wolf.home == (1.0, 1.0)


# ------------------------------------------------------------------ HD-2D: a real World
REPO = Path(__file__).resolve().parents[1]


def _hd2d_room(start: tuple[float, float, float], home: tuple[float, float, float]) -> tuple[Room, PatternAttacker]:
    from engine.hd2d.glb import load_glb
    from engine.hd2d.settings import parse_hd2d
    from engine.hd2d.world import World

    world = World(parse_hd2d({"structures": [{"id": "crossing", "model": "c.glb", "x": 512, "y": 384}],
                              "ground": {"to": [1024, 768]}}), {"c.glb": load_glb(REPO / "tooling" / "hd2d_assets" / "stone_crossing.glb")})
    room = Room()
    room.window.hd2d_world = world
    room.hero.center_x, room.hero.center_y = 9000.0, 9000.0
    wolf = room.enemy("Rat", start[0] * PX, patterns=[PATTERN], speed=96.0, aggro_range=1.0, leash_range=2000.0)
    body = wolf.entity
    body.center_y, body.width, body.height, body.scale_x = start[1] * PX + 18, 32.0, 48.0, 1.0
    body.mesh_entity_data = {"elevation": start[2] * PX, "components": {"collider": {"kind": "box", "auto": True}}}
    wolf.home = (home[0], home[1])
    return room, wolf


def test_in_hd2d_an_enemy_below_a_platform_finds_the_stairs_by_the_worlds_own_path() -> None:
    room, wolf = _hd2d_room((16.0, 3.0, 0.0), (24.0, 11.0, 2.0))  # (the east platform: straight is a ledge)
    _run(wolf, 40.0)
    assert math.dist((wolf.entity.center_x / PX, (wolf.entity.center_y - 18) / PX), wolf.home) < 0.5, "it walked up the east stairs"


def test_in_hd2d_a_home_with_no_way_is_given_up_after_a_while() -> None:
    room, wolf = _hd2d_room((16.0, 3.0, 0.0), (22.0, 13.5, 2.0))  # (inside the hut: no way there)
    _run(wolf, 8.0)
    from engine.behaviours.auto_attack import centre_m

    assert wolf._way.standing is None and wolf.home != (22.0, 13.5), "it gave up the hut"
    assert math.dist(centre_m(wolf.entity), wolf.home) < 0.1, "and its home is where it stands"


# ------------------------------------------------------------------ chasers keep a body apart
def test_apart_takes_off_only_the_inward_part_of_a_step() -> None:
    mate = [((0.0, 0.0), 1.0)]
    step = (2.9, 0.0)
    assert apart((3.0, 0.0), step, mate) is step, "far enough: untouched, the very same tuple (no float drift for the recordings)"
    assert apart((1.5, 0.0), (1.2, 0.0), mate) == (1.2, 0.0), "coming nearer but still outside a body: not cut"
    assert apart((1.0, 0.0), (0.99, 0.3), mate) == (0.99, 0.3), "a step that ends outside a body is not cut"
    assert apart((1.05, 0.0), (0.95, 0.0), mate) == pytest.approx((1.05, 0.0)), "straight at it: stands"
    slid = apart((1.05, 0.0), (0.95, 0.1), mate)
    assert slid == pytest.approx((1.05, 0.1)), "sideways part kept"
    assert apart((0.5, 0.0), (0.6, 0.0), mate) == (0.6, 0.0), "overlapping already: may move apart"


def _two_chasers() -> tuple[Room, PatternAttacker, PatternAttacker]:
    room = Room()
    room.hero.center_x, room.hero.center_y = 0.0, 100.0
    a = room.enemy("RatA", 5.0 * PX, patterns=[PATTERN], speed=96.0, aggro_range=640.0, leash_range=2000.0)
    b = room.enemy("RatB", 5.0 * PX, patterns=[PATTERN], speed=96.0, aggro_range=640.0, leash_range=2000.0)
    b.entity.center_y = 100.0 + 3.0 * PX
    return room, a, b


def test_two_enemies_chasing_one_player_do_not_end_inside_each_other() -> None:
    room, a, b = _two_chasers()
    for _ in range(60 * 4):
        for w in (a, b):
            w.update(1 / 60)
    gap = math.dist((a.entity.center_x, a.entity.center_y), (b.entity.center_x, b.entity.center_y)) / PX
    assert gap >= 0.99, gap  # (their two half widths: a body)
    assert all(w.target is room.hero for w in (a, b)), "both still after him"


def test_the_separation_never_leaves_the_leash_and_never_moves_the_other() -> None:
    room, a, b = _two_chasers()
    a.leash_range = 5.0  # (its home is 5 m out: it may not follow him further in than the leash lets it)
    others = (b.entity.center_x, b.entity.center_y)
    for _ in range(60 * 3):
        a.update(1 / 60)
        assert math.dist(centre := (a.entity.center_x / PX, a.entity.center_y / PX), a.home) <= 5.0 + 1e-6, centre
    assert (b.entity.center_x, b.entity.center_y) == others, "only its own step is ever changed"


def test_an_enemy_alone_or_of_another_tag_walks_to_the_player_as_before() -> None:
    room, a, _b = _two_chasers()
    room.sprites.remove(_b.entity)
    for _ in range(60 * 4):
        a.update(1 / 60)
    assert a.entity.center_x / PX < 1.9, "stops its attack range short of him, on the line"
    room2, a2, b2 = _two_chasers()
    b2.entity.mesh_tag = "ally"
    for _ in range(60 * 4):
        a2.update(1 / 60)
    assert a2.entity.center_x / PX < 1.9


def test_a_lunge_is_not_held_apart() -> None:
    assert "apart" not in PatternAttacker._lunge_to.__code__.co_names and "_mates" not in PatternAttacker._lunge_to.__code__.co_names
