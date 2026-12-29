"""Enemies and companions on HD-2D floors: whatever moves through the scene's mover (EnemyAI, FollowTarget, Wander,
RangedEnemyAI, PatrolChase, a sequence's move_to...) goes by the floors as the player and Patrol do (World.move): up and
down the stairs, over a bridge and under it, never off a ledge, never hanging or buried. One placed or saved off its floor,
or where its room's character size no longer lets it stand, is put on one. 2D rooms: the 2D mover, untouched.

Headless, through the scene's own mover (engine.scene_controller_parts.gameplay_runtime): a World from parse_hd2d and the
stone crossing's Blender collision (two 2 m platforms, a bridge between them, stairs up the west one)."""

from __future__ import annotations

import ast
import logging
import math
from pathlib import Path
from types import MethodType, SimpleNamespace
from typing import Any, Callable, Iterator

import pytest

from engine import environment
from engine import project_ops as ops
from engine.behaviours.chase_target import ChaseTargetBehaviour
from engine.behaviours.enemy_ai import EnemyAI
from engine.behaviours.flee_from_target import FleeFromTargetBehaviour
from engine.behaviours.follow import FollowBehaviour
from engine.behaviours.follow_path import FollowPathBehaviour
from engine.behaviours.npc_schedule import NpcSchedule
from engine.behaviours.patrol import PatrolBehaviour
from engine.behaviours.patrol_chase import PatrolChaseBehaviour
from engine.behaviours.patrol_path import PatrolPathBehaviour
from engine.behaviours.pattern_attacker import PatternAttacker
from engine.behaviours.ranged_enemy_ai import RangedEnemyAI
from engine.behaviours.sequence_player import SequencePlayer
from engine.behaviours.wander import WanderBehaviour
from engine.cutscene_controller import CutsceneController
from engine.hd2d import river
from engine.hd2d.glb import Collider, Model, load_glb
from engine.hd2d.runtime import SPOTS_A_FRAME, STILL_S, WALKERS, put_down_the_moved
from engine.hd2d.settings import parse_hd2d
from engine.hd2d.world import REACH_SPOTS, World, elevation_of, place_of, same_level, walk
from engine.pathfinding import NavGrid
from engine.scene_controller_parts.gameplay_runtime import move_entity_with_collision

pytestmark = pytest.mark.fast

CROSSING = Path(__file__).resolve().parents[1] / "tooling" / "hd2d_assets" / "stone_crossing.glb"
DT = 1 / 30
MOMENT = int(STILL_S / DT) + 3  # frames: until one that nothing moves is put on a floor
P = 32.0


@pytest.fixture(scope="module")
def world() -> World:
    settings = parse_hd2d({"structures": [{"id": "crossing", "model": "c.glb", "x": 512, "y": 384}],
                           "ground": {"to": [1024, 768]}})
    return World(settings, {"c.glb": load_glb(CROSSING)})


@pytest.fixture(autouse=True)
def no_2d_walls(monkeypatch: pytest.MonkeyPatch) -> None:
    """What the 2D mover asks Arcade: nothing solid here (the solids on a level: tests/test_patrol_hd2d.py)."""
    import engine.scene_controller_core as core

    monkeypatch.setattr(core.optional_arcade.arcade, "check_for_collision_with_list", lambda *_a: [], raising=False)


class Character(SimpleNamespace):
    left = property(lambda s: s.center_x - s.width / 2)
    right = property(lambda s: s.center_x + s.width / 2)
    bottom = property(lambda s: s.center_y - s.height / 2)
    top = property(lambda s: s.center_y + s.height / 2)


def character(x_m: float, y_m: float, elevation_m: float = 0.0, *, tag: str = "enemy", name: str = "it",
              behaviour: str = "EnemyAI") -> Any:
    """A 32 x 48 px character whose feet box (the bottom quarter) is centred at (x, y) m."""
    return Character(center_x=x_m * P, center_y=y_m * P + 18, width=32.0, height=48.0, scale_x=1.0, visible=True,
                     mesh_behaviours=[behaviour], sprite_lists=[object()], mesh_name=name, mesh_id=name, mesh_tag=tag, mesh_behaviours_runtime=[],
                     mesh_entity_data={"elevation": elevation_m * P,
                                       "components": {"collider": {"kind": "box", "auto": True}}})


def at(x_m: float, y_m: float) -> tuple[float, float]:
    return x_m * P, y_m * P + 18  # (a character's centre whose feet are at (x, y) m)


def feet(sprite: Any) -> tuple[float, float, float]:
    return sprite.center_x / P, (sprite.center_y - 18) / P, elevation_of(sprite)


def room_of(world: World | None, *sprites: Any, solids: tuple[Any, ...] = ()) -> Any:
    """A window whose room has ``sprites``: its mover is the scene's own; its map (Studio's HD-2D rooms have one) is all
    open."""
    grid = NavGrid(32, 24, 32, 32, frozenset())
    if world is not None:
        world.tended, world.at_once, world.since = True, False, 0.0  # (a new room of a running game)
    scene = SimpleNamespace(all_sprites=list(sprites), solid_sprites=list(solids), get_nav_grid=lambda: grid,
                            current_scene_path="", find_entity=lambda name: next(s for s in sprites if s.mesh_name == name))
    window = SimpleNamespace(cutscene_controller=SimpleNamespace(is_running=False), hd2d_world=world,
                             scene_controller=scene, event_bus=None, paused=False, game_over=False,
                             find_sprite_by_name=lambda name: next(s for s in sprites if s.mesh_name == name),
                             game_state_controller=None, day_night=None, engine_config=None, is_dialogue_active=None,
                             is_input_locked=None, emit_signal=lambda *_a, **_k: None, get_flag=None,
                             close_dialogue=None, console_log=lambda *_a: None,
                             lock_player_input=lambda *_a: None, unlock_player_input=lambda *_a: None)
    scene.window = window
    scene.move_entity_with_collision = MethodType(move_entity_with_collision, scene)
    window.move_entity_with_collision = scene.move_entity_with_collision
    return window


def play(window: Any, frames: int, *behaviours: Any, each: Callable[[], bool] = lambda: True) -> None:
    """The game loop: everybody's update, then whoever something else set down is put on a floor; ``each`` holds in every
    frame."""
    for _ in range(frames):
        for behaviour in behaviours:
            behaviour.update(DT)
        environment.advance(window, DT)
        put_down_the_moved(window)
        assert each()


def stands(world: World, sprite: Any) -> bool:
    """Where it is, at the height it has, a character can stand: neither hanging nor in anything."""
    x, y, z = feet(sprite)
    got = world.stand(x, y, z, 0.3, 0.19)
    return got is not None and got[0] == pytest.approx(z, abs=1e-3)


MOVERS = {
    "EnemyAI": lambda s, w, hero: EnemyAI(s, w, detect_radius=2000, attack_radius=8, speed=120),
    "RangedEnemyAI": lambda s, w, hero: RangedEnemyAI(s, w, detect_radius=2000, attack_radius=8, flee_radius=0, speed=120),
    "FollowTarget": lambda s, w, hero: FollowBehaviour(s, w, follow_target="hero", follow_speed=120),
    "PatrolChase": lambda s, w, hero: PatrolChaseBehaviour(
        s, w, patrol_points=[{"x": x, "y": y} for x, y in (at(*feet(hero)[:2]), at(*feet(s)[:2]))], patrol_speed=120),
    "SequencePlayer": lambda s, w, hero: _playing(SequencePlayer(
        s, w, steps=[{"type": "move_to", "x": hero.center_x, "y": hero.center_y, "speed": 120}])),
    "FollowPath": lambda s, w, hero: FollowPathBehaviour(s, w, target_name="hero", speed=120, arrive_dist=2),
}


def _playing(sequence: SequencePlayer) -> SequencePlayer:
    sequence.start()
    return sequence


# ------------------------------------------------------------------ every mover, on the stairs and at a ledge


@pytest.mark.parametrize("mover", MOVERS)
def test_it_climbs_the_stairs_to_its_target_and_stands_all_the_way(world: World, mover: str) -> None:
    hero, it = character(10, 12, 2.0, tag="player", name="hero"), character(10, 3)
    behaviour = MOVERS[mover](it, room_of(world, hero, it), hero)
    top = 0.0
    for _ in range(100):
        behaviour.update(DT)
        assert stands(world, it), (mover, feet(it))
        top = max(top, elevation_of(it) if feet(it)[1] > 9 else 0.0)  # (on the platform: PatrolChase walks on, back down)
    assert top == pytest.approx(2.0), (mover, feet(it))


@pytest.mark.parametrize("mover", MOVERS)
def test_it_never_walks_off_a_ledge_or_into_the_platform_under_its_target(world: World, mover: str) -> None:
    down, up = character(16, 12, 0.0, tag="player", name="hero"), character(24, 12, 2.0, tag="player", name="hero")
    from_above, from_below = character(11, 14.5, 2.0), character(16, 12)
    above = MOVERS[mover](from_above, room_of(world, down, from_above), down)
    below = MOVERS[mover](from_below, room_of(world, up, from_below), up)
    for _ in range(100):
        above.update(DT)
        below.update(DT)
        assert stands(world, from_above) and stands(world, from_below), mover
    assert elevation_of(from_above) == pytest.approx(2.0), "it stays up: no jumping down"
    assert elevation_of(from_below) == 0.0 and feet(from_below)[0] < 19, "stopped by the platform's side"


def test_the_last_bit_onto_a_goal_is_never_off_the_floor(world: World) -> None:
    """The goal lies 0.3 px past the west platform's edge (x 13): near enough to be "there", but nobody can stand on it."""
    x, y = at(13.01, 14.5)
    for build in (
        lambda s, w: FollowBehaviour(s, w, follow_target="mark", follow_speed=20),
        lambda s, w: PatrolChaseBehaviour(s, w, patrol_points=[{"x": x, "y": y}, {"x": x - 20, "y": y}], patrol_speed=120),
        lambda s, w: _playing(SequencePlayer(s, w, steps=[{"type": "move_to", "x": x, "y": y, "speed": 20}])),
    ):
        it, mark = character(12.9, 14.5, 2.0), character(13.01, 14.5, 2.0, name="mark")
        behaviour, furthest = build(it, room_of(world, it, mark)), 0.0
        for _ in range(20):
            behaviour.update(DT)
            assert stands(world, it) and feet(it)[0] <= 13.0, type(behaviour).__name__
            furthest = max(furthest, feet(it)[0])
        assert furthest >= 12.9, type(behaviour).__name__


def test_the_scenes_mover_itself_goes_by_the_floors_and_a_2d_rooms_does_not(world: World) -> None:
    climber = character(10, 3)
    scene = room_of(world, climber).scene_controller
    for _ in range(90):
        scene.move_entity_with_collision(climber, 0.0, 3.2)
    assert feet(climber) == (pytest.approx(10), pytest.approx(12), pytest.approx(2.0))
    flat = SimpleNamespace(solid_sprites=[], window=SimpleNamespace(hd2d_world=None, camera_controller=None))
    sprite = character(10, 3)
    before = (sprite.center_x, sprite.center_y)
    move_entity_with_collision(flat, sprite, 3.0, 4.0)
    assert (sprite.center_x, sprite.center_y) == (before[0] + 3.0, before[1] + 4.0)
    assert sprite.mesh_entity_data["elevation"] == 0.0


# ------------------------------------------------------------------ a companion, the bridge and under it


@pytest.mark.parametrize(("way", "height", "floor"), [
    ([(10, 12, 2.0), (22, 12, 2.0)], 2.0, "crossing/col_bridge_deck"),
    ([(16, 8, 0.0), (16, 15.5, 0.0)], 0.0, "ground")], ids=["over the bridge", "under it"])
def test_a_companion_follows_over_the_bridge_and_under_it(world: World, way: Any, height: float, floor: str) -> None:
    (x0, y0, z), (x1, y1, _z) = way
    hero, pal = character(x0, y0, z, tag="player", name="hero"), character(x0, y0, z, tag="friend", name="pal")
    follow = FollowBehaviour(pal, room_of(world, hero, pal), follow_target="hero", follow_speed=140)
    floors = set()
    for i in range(130):
        t = min(1.0, i / 110)
        hero.center_x, hero.center_y = at(x0 + (x1 - x0) * t, y0 + (y1 - y0) * t)
        follow.update(DT)
        assert stands(world, pal) and elevation_of(pal) == pytest.approx(height)
        floors.add(getattr(pal, "mesh_hd2d_floor", None))
    assert feet(pal)[:2] == (pytest.approx(x1, abs=0.2), pytest.approx(y1, abs=0.2)), "beside the player"
    assert floor in floors


# ------------------------------------------------------------------ fighting: hanging, buried, old saves


def test_an_enemy_from_up_the_stairs_comes_down_and_both_are_on_one_level(world: World) -> None:
    """TD6: it kept its 2 m, stood in the air over the grass beside the player, and neither could hit the other."""
    hero, goblin = character(10, 3, tag="player", name="hero"), character(10, 12, 2.0)
    ai = EnemyAI(goblin, room_of(world, hero, goblin), detect_radius=2000, attack_radius=40, speed=120)
    for _ in range(120):
        ai.update(DT)
    assert ai._state == ai.ATTACK and elevation_of(goblin) == 0.0
    assert same_level(world, goblin, hero) and same_level(world, hero, goblin)


@pytest.mark.parametrize("z", [2.0, 0.6])
def test_an_enemy_an_old_save_left_hanging_is_on_the_ground_and_fights(world: World, z: float) -> None:
    hero, goblin = character(10, 3, tag="player", name="hero"), character(12, 3, z)
    window = room_of(world, hero, goblin)
    ai = EnemyAI(goblin, window, detect_radius=300, attack_radius=40, speed=60)
    play(window, MOMENT, ai)
    assert elevation_of(goblin) == 0.0 and same_level(world, hero, goblin)


def attacker(sprite: Any, window: Any, **config: Any) -> PatternAttacker:
    behaviour = PatternAttacker(sprite, window, **{"aggro_range": 400, "leash_range": 600, "speed": 60, "patterns": [
        {"name": "cut", "area": {"shape": "circle", "reach": 1.0, "radius": 0.8}}], **config})
    behaviour._emit = lambda *_a, **_k: None  # type: ignore[method-assign]
    sprite.mesh_behaviours_runtime.append(behaviour)
    return behaviour


@pytest.mark.parametrize("z", [2.0, -0.6])
def test_a_pattern_attacker_placed_off_its_floor_is_put_on_it_and_fights(world: World, z: float) -> None:
    hero, goblin = character(10, 3, tag="player", name="hero"), character(14, 3, z)
    window = room_of(world, hero, goblin)
    it = attacker(goblin, window)
    play(window, 3, it)
    assert elevation_of(goblin) == z and it.target is None, "not before nothing has moved it for a moment"
    play(window, 30, it)
    assert elevation_of(goblin) == 0.0 and it.target is hero and stands(world, goblin)
    assert it.home[0] == pytest.approx(14, abs=1.0)


def test_a_pattern_attacker_placed_partly_in_a_wall_gets_a_home_it_can_stand_on(world: World) -> None:
    goblin = character(13.2, 12)  # (its feet box reaches into the west platform's side at x 13)
    window = room_of(world, goblin)
    it = attacker(goblin, window)
    assert not stands(world, goblin)
    play(window, 60, it)
    assert stands(world, goblin) and it.home == (pytest.approx(feet(goblin)[0]), pytest.approx(feet(goblin)[1]))
    assert goblin.mesh_velocity_x == goblin.mesh_velocity_y == 0.0, "and doesn't walk back into it"


def test_a_pattern_attacker_set_down_elsewhere_keeps_its_home(world: World) -> None:
    goblin = character(24, 3)
    window = room_of(world, goblin)
    it = attacker(goblin, window)
    play(window, 1, it)
    home = it.home
    _put(goblin, 16, 8)
    goblin.mesh_entity_data["elevation"] = 2 * P
    play(window, 40, it)
    assert it.home == home and stands(world, goblin) and feet(goblin)[0] > 16.2, "on its way home"


def test_pattern_attackers_move_and_leash_are_as_a_game_calls_them(world: World) -> None:
    """A game may carry its enemy through ``_move`` and ``_within_leash`` (a pounce): the floors' step, nothing more."""
    wolf, hanging, twin = character(14, 3), character(14, 5, 1.0), character(14, 3)
    room = room_of(world, wolf)
    attacker(wolf, room)._move(8.0, 3.0)
    world.move(twin, (8.0, 3.0), [])
    assert feet(wolf) == feet(twin) and feet(wolf)[0] == pytest.approx(14.25)
    attacker(hanging, room)._move(8.0, 0.0)
    assert feet(hanging) == (14.0, 5.0, 1.0), "_move never puts it on a floor"
    it = attacker(character(14, 3), room, leash_range=64)
    assert it._within_leash((15.9, 3.0)) and not it._within_leash((16.1, 3.0))


# ------------------------------------------------------------------ set down by something else than its own steps
# (engine.hd2d.runtime.put_down_the_moved, once a frame after everybody's update)

HUNTERS = {**{n: MOVERS[n] for n in ("EnemyAI", "RangedEnemyAI", "FollowTarget", "FollowPath")},
           "PatternAttacker": lambda s, w, hero: attacker(s, w, speed=120, leash_range=9999, aggro_range=9999),
           "Patrol": lambda s, w, hero: PatrolBehaviour(
               s, w, patrol_points=[{"x": hero.center_x, "y": hero.center_y}, {"x": 0, "y": 0}], patrol_speed=120)}
WAITING = {  # (nobody near, or between two strolls: they take no step)
    "Wander": lambda s, w: WanderBehaviour(s, w, idle_time_min=9, idle_time_max=9),
    "ChaseTarget": lambda s, w: ChaseTargetBehaviour(s, w, target_tag="player", acquire_radius_tiles=2),
    "FleeFromTarget": lambda s, w: FleeFromTargetBehaviour(s, w, target_tag="player", safe_distance=2, trigger_distance=1),
    "PatrolPath": lambda s, w: PatrolPathBehaviour(s, w, waypoints=[[s.center_x, s.center_y], [0, 0]], wait_time=9),
    "EnemyAI": lambda s, w: EnemyAI(s, w, detect_radius=50),
    "RangedEnemyAI": lambda s, w: RangedEnemyAI(s, w, detect_radius=50),
    "PatternAttacker": lambda s, w: attacker(s, w, aggro_range=50)}


def _put(sprite: Any, x_m: float, y_m: float) -> None:
    """What a cutscene's move_entity and a script do: x and y, not the height."""
    sprite.center_x, sprite.center_y = at(x_m, y_m)


def _off_the_hill(it: Any) -> None:
    _put(it, 16, 8)


def _into_the_hill(it: Any) -> None:
    _put(it, 12.6, 14.6)
    it.mesh_entity_data["elevation"] = 0.0


def _lifted(it: Any) -> None:
    _put(it, 16, 8)
    it.mesh_entity_data["elevation"] = 5 * P


def _knocked(it: Any) -> None:
    it.center_y -= 7 * P


@pytest.mark.parametrize("mover", HUNTERS)
@pytest.mark.parametrize("outside", [_off_the_hill, _into_the_hill, _lifted, _knocked])
def test_whoever_is_set_down_at_another_height_goes_on_from_the_floor_there(world: World, mover: str, outside: Any) -> None:
    """A cutscene or a script moves one that has already walked: it hung, or stood in the hill, for good."""
    hero, it = character(16, 3, tag="player", name="hero"), character(16.0 - 6, 14, 2.0, behaviour=mover)
    window = room_of(world, hero, it)
    behaviour = HUNTERS[mover](it, window, hero)
    _put(hero, 12, 14)  # (first a walk on the hill)
    hero.mesh_entity_data["elevation"] = 2 * P
    play(window, 20, behaviour)
    assert stands(world, it) and it.mesh_hd2d_floor == "crossing/col_platform_west"
    _put(hero, 16, 3)
    hero.mesh_entity_data["elevation"] = 0.0
    outside(it)
    assert not stands(world, it)
    play(window, MOMENT + 2, behaviour)
    there = feet(it)
    assert stands(world, it), (mover, there)
    if mover != "PatternAttacker" or outside in (_off_the_hill, _lifted):  # (in the hill's shadow it sees nobody)
        play(window, 60, behaviour, each=lambda: stands(world, it))
        assert feet(it)[:2] != there[:2], (mover, "it walks on")


@pytest.mark.parametrize("waiting", WAITING)
def test_one_that_waits_is_put_down_too(world: World, waiting: str) -> None:
    """(It took no step, so it hung until its next stroll, or until somebody came near.)"""
    hero, it = character(30, 22, tag="player", name="hero"), character(16, 8, behaviour=waiting)
    window = room_of(world, hero, it)
    behaviour = WAITING[waiting](it, window)
    play(window, 2, behaviour)
    it.mesh_entity_data["elevation"] = 3 * P
    play(window, MOMENT, behaviour)
    assert elevation_of(it) == 0.0 and stands(world, it), waiting


@pytest.mark.parametrize("mover", HUNTERS)
def test_one_carried_through_the_air_is_not_put_down_until_it_is_let_go(world: World, mover: str) -> None:
    hero, it = character(16, 3, tag="player", name="hero"), character(16, 8, behaviour=mover)
    window = room_of(world, hero, it)
    behaviour = HUNTERS[mover](it, window, hero)
    play(window, 1, behaviour)
    for i in range(60):  # (2 s: up and along, as a script that climbs a wall)
        place = (16 * P, 8 * P + 18 + i, (0.5 + i * 0.02) * P)
        it.center_x, it.center_y, it.mesh_entity_data["elevation"] = place
        play(window, 1, behaviour)
        assert (it.center_x, it.center_y, it.mesh_entity_data["elevation"]) == place, (mover, i)
    play(window, MOMENT, behaviour)
    assert stands(world, it), mover


@pytest.mark.parametrize("mover", HUNTERS)
def test_one_a_script_holds_in_the_air_neither_flickers_nor_fills_the_log(world: World, mover: str,
                                                                          said: pytest.LogCaptureFixture) -> None:
    """The script sets its place anew every frame: it is put down once, and left there when it is put straight back."""
    hero, it = character(16, 3, tag="player", name="hero"), character(16, 8, behaviour=mover)
    window = room_of(world, hero, it)
    behaviour, down = HUNTERS[mover](it, window, hero), 0
    for _ in range(120):
        it.center_x, it.center_y, it.mesh_entity_data["elevation"] = 16 * P, 8 * P + 18, 3 * P
        play(window, 1, behaviour)
        down += elevation_of(it) != 3.0
    assert down <= 1 and len(said.records) == 1, (mover, down)
    play(window, 2, behaviour)
    it.mesh_entity_data["elevation"] = 2 * P
    play(window, MOMENT, behaviour)
    assert stands(world, it), "let go of elsewhere, it is put down again"


@pytest.mark.parametrize("mover", HUNTERS)
def test_a_cutscene_may_hold_anybody_in_the_air_and_when_it_is_over_they_stand_at_once(world: World, mover: str) -> None:
    hero, it = character(16, 3, tag="player", name="hero"), character(16, 8, 3.0, behaviour=mover)
    window = room_of(world, hero, it)
    behaviour = HUNTERS[mover](it, window, hero)
    window.cutscene_controller.is_running = True
    play(window, 90, behaviour, each=lambda: feet(it) == (16.0, 8.0, 3.0))  # (3 s, from the room's first frame)
    window.cutscene_controller.is_running = False
    window.is_dialogue_active = lambda: True  # (also when somebody speaks at once)
    play(window, 1, behaviour)
    assert stands(world, it), mover


def test_one_set_down_twice_at_the_very_same_place_is_put_down_twice(world: World) -> None:
    it = character(16, 8)
    window = room_of(world, it)
    for _ in range(3):
        it.center_x, it.center_y, it.mesh_entity_data["elevation"] = 16 * P, 8 * P + 18, 3 * P
        play(window, MOMENT)
        assert elevation_of(it) == 0.0


def test_a_conversation_or_a_locked_input_stops_the_clock(world: World) -> None:
    it = character(16, 8, 3.0)
    window = room_of(world, it)
    play(window, 3, each=lambda: elevation_of(it) == 3.0)
    window.is_dialogue_active = lambda: True
    play(window, 60, each=lambda: elevation_of(it) == 3.0)
    window.is_dialogue_active = None
    play(window, 3, each=lambda: elevation_of(it) == 3.0)
    play(window, MOMENT)
    assert elevation_of(it) == 0.0


def test_ones_own_sequence_may_hold_it_and_lets_go_of_it_at_its_end(world: World) -> None:
    it = character(16, 8, 3.0)
    window = room_of(world, it)
    scene = SequencePlayer(it, window, steps=[{"type": "wait", "duration": 1.0}], lock_player_input=False)
    it.mesh_behaviours_runtime.append(_playing(scene))
    play(window, 27, scene, each=lambda: elevation_of(it) == 3.0)
    it.center_x += 4  # (it carries it on until the end)
    play(window, 2, scene, each=lambda: elevation_of(it) == 3.0)
    play(window, 4, scene)
    assert elevation_of(it) == 0.0, "at once"


def test_only_who_walks_is_put_down(world: World) -> None:
    lamp, bird = character(16, 8, 3.0, behaviour="LightSource"), character(18, 8, 3.0, behaviour="Dialogue")
    hidden, hero = character(20, 8, 3.0), character(22, 8, 3.0, tag="player", name="hero", behaviour="PlayerController")
    hidden.visible = False
    window = room_of(world, lamp, bird, hidden, hero)
    play(window, 60, each=lambda: {elevation_of(s) for s in (lamp, bird, hidden, hero)} == {3.0})
    hidden.visible = True
    play(window, MOMENT)
    assert elevation_of(hidden) == 0.0, "shown, it stands"


def test_the_walkers_are_those_the_online_server_knows_as_movers() -> None:
    """(A new behaviour that walks belongs in both.)"""
    source = (Path(__file__).resolve().parents[1] / "mesh_net" / "scene_room.py").read_text(encoding="utf-8")
    movers = next(ast.literal_eval(n.value) for n in ast.parse(source).body if isinstance(n, ast.Assign)
                  and getattr(n.targets[0], "id", "") == "MOVERS")
    assert set(movers) - {"NpcSchedule", "PlayerController", "SequencePlayer"} | {"PatternAttacker"} == WALKERS


def test_one_a_script_moves_along_the_floor_is_let_be_without_a_word(world: World, said: pytest.LogCaptureFixture) -> None:
    it = character(16, 8)
    window = room_of(world, it)
    play(window, MOMENT)
    _put(it, 18, 3)
    play(window, MOMENT * 2)
    assert feet(it) == (18.0, 3.0, 0.0) and not said.records


def test_set_down_by_a_cutscene_it_drops_and_never_climbs_onto_a_roof_over_it() -> None:
    """2 m up, a roof 0.8 m over it, the ground 2 m under it."""
    roof = Model(Path("r.glb"), [], [Collider("r", "floor", [((4.0, 0.0, 2.8), (8.0, 0.0, 2.8), (8.0, 4.0, 2.8)),
                                                              ((4.0, 0.0, 2.8), (8.0, 4.0, 2.8), (4.0, 4.0, 2.8))],
                                              (4.0, 0.0, 2.8), (8.0, 4.0, 2.8))])
    room = World(parse_hd2d({"ground": {"from": [0, 0], "to": [640, 640]},
                             "structures": [{"id": "r", "model": "r.glb", "x": 0, "y": 0}]}), {"r.glb": roof})
    it = character(6, 2, 2.0)
    assert room.settle_here(it) and feet(it) == (6.0, 2.0, 0.0)


@pytest.mark.parametrize("who", ["EnemyAI", "PlayerController"])
@pytest.mark.parametrize(("x", "level"), [(13.1, 0.0), (13.2, 0.0), (13.28, 0.0), (16.0, 0.0), (18.9, 0.0), (12.9, 2.0),
                                          (19.1, 2.0)])
def test_set_down_by_a_cutscene_under_a_bridge_it_is_under_it_also_at_its_side(world: World, who: str, x: float,
                                                                               level: float) -> None:
    """From the grass (the way under the bridge is x 13 to 19 m, between the two hills): a hand into a hill's side it is put
    aside down there, not up on the deck; past the side it is on the hill."""
    it = character(16, 8, tag="player" if who == "PlayerController" else "enemy", behaviour=who)
    window = room_of(world, it)
    play(window, MOMENT)
    window.cutscene_controller.is_running = True
    _put(it, x, 12)
    it.mesh_hd2d_carried = True  # (CutsceneController's move_entity)
    play(window, 1)
    window.cutscene_controller.is_running = False
    play(window, 20)
    assert stands(world, it) and elevation_of(it) == pytest.approx(level) and abs(feet(it)[0] - x) <= 1.0, feet(it)


def test_set_down_by_a_cutscene_in_deep_water_under_a_deck_it_stays_in_the_water() -> None:
    deck = Model(Path("d.glb"), [], [Collider("d", "floor", [((9.0, 16.0, 1.0), (11.0, 16.0, 1.0), (11.0, 22.0, 1.0)),
                                                              ((9.0, 16.0, 1.0), (11.0, 22.0, 1.0), (9.0, 22.0, 1.0))],
                                              (9.0, 16.0, 1.0), (11.0, 22.0, 1.0))])
    crossing = _stream([{"id": "d", "model": "d.glb", "x": 0, "y": 0}], {"d.glb": deck})
    bed = min(h for h, _s in crossing.heights_at(10.0, 19.0))
    it = character(10, 19, bed)
    assert not crossing.settle_here(it) and feet(it) == (10.0, 19.0, pytest.approx(bed))


def test_one_whose_floor_a_flag_took_while_it_was_away_is_on_a_floor_when_it_is_back() -> None:
    """(A condition took it out of the room: showing and hiding structures moves only who is there.)"""
    deck = Model(Path("d.glb"), [], [Collider("deck", "floor", [((4.0, 0.0, 1.0), (8.0, 0.0, 1.0), (8.0, 4.0, 1.0)),
                                                                 ((4.0, 0.0, 1.0), (8.0, 4.0, 1.0), (4.0, 4.0, 1.0))],
                                              (4.0, 0.0, 0.0), (8.0, 4.0, 1.0))])
    room = World(parse_hd2d({"ground": {"from": [0, 0], "to": [640, 640]},
                             "structures": [{"id": "d", "model": "d.glb", "x": 0, "y": 0}]}), {"d.glb": deck})
    it = character(6, 2, 1.0)
    window = room_of(room, it)
    play(window, MOMENT)
    assert it.mesh_hd2d_stood[0] == (it.center_x, it.center_y, 1.0)
    room.set_hidden(frozenset({"d"}))
    play(window, MOMENT)
    assert feet(it) == (6.0, 2.0, 0.0)
    walk(window, it, 5.0, 0.0)
    assert it.mesh_hd2d_stood == ((it.center_x, it.center_y, 0.0), room.hidden), "its own step: nothing to look at"


def test_who_stands_where_its_own_steps_left_it_costs_a_comparison(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    hero, archer, goblin = character(16, 3, tag="player", name="hero"), character(16, 8), character(24, 3)
    window = room_of(world, hero, archer, goblin)
    waiting = [RangedEnemyAI(archer, window, detect_radius=2000, attack_radius=2000, flee_radius=0),
               EnemyAI(goblin, window, detect_radius=50)]
    play(window, MOMENT, *waiting)
    monkeypatch.setattr(world, "move", lambda *_a: pytest.fail("a move of nothing"))
    monkeypatch.setattr(world, "stand", lambda *_a, **_k: pytest.fail("looked at the floor"))
    play(window, 10, *waiting)


# ------------------------------------------------------------------ the player, after a cutscene or a load


@pytest.mark.parametrize(("start", "goal", "height"), [
    ((10, 12, 2.0), (16, 8), 0.0), ((16, 8, 0.0), (10, 12), 2.0), ((16, 3, 0.0), (24, 11), 2.0),
    ((10, 12, 2.0), (16, 12), 2.0), ((16, 8, 0.0), (16, 12), 0.0)],
    ids=["off a ledge", "onto a terrace", "to another level", "onto the bridge", "under the bridge"])
def test_a_player_a_cutscene_moved_stands_where_it_set_them_down_and_can_walk(world: World, start: Any, goal: Any,
                                                                              height: float) -> None:
    hero = character(*start, tag="player", name="hero", behaviour="PlayerController")
    window = room_of(world, hero)
    scenes = CutsceneController(window)
    window.cutscene_controller = scenes
    x, y = at(*goal)
    scenes.register_cutscenes([{"id": "walk", "steps": [{"type": "move_entity", "entity": "hero", "x": x, "y": y,
                                                         "duration": 0.0}, {"type": "wait", "duration": 1.0}]}])
    assert scenes.play_cutscene("walk")
    while scenes.is_running:
        scenes.update(DT)
        if scenes.is_running:
            play(window, 1)
            assert elevation_of(hero) == start[2], "it may hold them in the air"
    play(window, 1)
    assert feet(hero) == (goal[0], goal[1], pytest.approx(height)) and stands(world, hero)
    world.move(hero, (3.0, 0.0), [])
    assert feet(hero)[0] > goal[0], "and they can walk"


def test_a_scripts_height_after_a_cutscene_or_a_load_is_left_as_it_is(world: World) -> None:
    """(The mark that they may be put down goes with the first look, a loaded player's also with their first step.)"""
    hero = character(16, 8, tag="player", name="hero", behaviour="PlayerController")
    window = room_of(world, hero)
    hero.mesh_hd2d_carried = place_of(hero)  # (as a load marks them)
    for frame in range(90):  # (they walk on without a stop, then a script lifts them)
        world.move(hero, (0.5 if frame % 2 else -0.5, 0.0), [])
        play(window, 1)
    hero.mesh_entity_data["elevation"] = 1 * P
    play(window, 60, each=lambda: elevation_of(hero) == 1.0)
    hero.mesh_entity_data["elevation"] = 0.0
    hero.mesh_hd2d_carried = True  # (a cutscene moved them, along the ground)
    window.cutscene_controller.is_running = True
    play(window, 2)
    window.cutscene_controller.is_running = False
    play(window, 2)
    hero.mesh_entity_data["elevation"] = 1 * P
    play(window, 60, each=lambda: elevation_of(hero) == 1.0)


def test_a_loaded_player_who_hangs_is_put_down_unless_a_script_takes_them_first(world: World) -> None:
    for lifted in (False, True):
        hero = character(16, 8, 2.0, tag="player", name="hero", behaviour="PlayerController")
        window = room_of(world, hero)
        hero.mesh_hd2d_carried = place_of(hero)  # (as a load marks them)
        play(window, 2)
        if lifted:
            hero.mesh_entity_data["elevation"] = 3 * P
        play(window, MOMENT * 2)
        assert elevation_of(hero) == (3.0 if lifted else 0.0)


@pytest.mark.parametrize("by", ["a cutscene", "a load"])
def test_a_players_search_goes_on_for_as_many_frames_as_it_takes(world: World, monkeypatch: pytest.MonkeyPatch, by: str) -> None:
    """In the hut on the east hill: the nearest free spot is past the first frame's. They were forgotten after one frame."""
    monkeypatch.setattr("engine.hd2d.runtime.SPOTS_A_FRAME", 4)
    hero = character(22, 13.5, 2.0, tag="player", name="hero", behaviour="PlayerController")
    window = room_of(world, hero)
    hero.mesh_hd2d_carried = True if by == "a cutscene" else place_of(hero)
    world.at_once = by == "a cutscene"
    frames = 0
    while not stands(world, hero):
        play(window, 1)
        frames += 1
        assert frames < 100, "still looked for"
    assert frames > (1 if by == "a cutscene" else MOMENT)
    hero.mesh_entity_data["elevation"] = 5 * P  # (and now a script lifts them)
    play(window, 60, each=lambda: elevation_of(hero) == 5.0)


def test_a_player_with_no_floor_in_reach_is_looked_for_once_and_said_so_once(said: pytest.LogCaptureFixture) -> None:
    walled = World(parse_hd2d({"ground": {"from": [0, 0], "to": [320, 320]}, "structures": [
        {"id": "w", "model": "w.glb", "x": 0, "y": 0}]}), {"w.glb": Model(Path("w.glb"), [], [
            Collider("w", "wall", [], (0.0, 0.0, 0.0), (10.0, 10.0, 4.0))])})
    hero = character(5, 5, tag="player", name="hero", behaviour="PlayerController")
    window = room_of(walled, hero)
    hero.mesh_hd2d_carried = True
    searches = [0]
    search = walled.search
    walled.search = lambda *a: searches.__setitem__(0, searches[0] + 1) or search(*a)  # type: ignore[method-assign,func-returns-value]
    play(window, 600)
    assert searches[0] == 1 and feet(hero) == (5.0, 5.0, 0.0)
    assert len(said.records) == 1 and "no free spot" in said.records[0].getMessage()


def test_a_player_a_games_own_script_lifts_is_left_as_it_is(world: World) -> None:
    hero = character(16, 8, tag="player", name="hero", behaviour="PlayerController")
    window = room_of(world, hero)
    play(window, 5)
    hero.mesh_entity_data["elevation"] = 3 * P
    window.cutscene_controller.is_running = True  # (a cutscene that moves somebody else)
    play(window, 5)
    window.cutscene_controller.is_running = False
    play(window, 60, each=lambda: elevation_of(hero) == 3.0)


# ------------------------------------------------------------------ putting someone on a floor is not felt


def test_the_search_is_spread_over_frames_and_a_long_one_holds_nobody_up(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    deep = [character(9.5 + i * 0.3, 12, 0.0, name=f"g{i}") for i in range(3)]  # (in the hill, metres from its edge)
    easy = [character(26 + i * 0.5, 3, 2.0, name=f"h{i}") for i in range(5)]  # (a floor right under them)
    window = room_of(world, *deep, *easy)
    looked = [0]
    stand = World.stand

    def counted(self: World, *a: Any, **k: Any) -> Any:
        looked[0] += 1
        return stand(self, *a, **k)

    monkeypatch.setattr(World, "stand", counted)
    done: dict[str, int] = {}
    for frame in range(200):
        looked[0] = 0
        play(window, 1)
        assert looked[0] <= SPOTS_A_FRAME + 60, "no frame looks at more"
        done.update({s.mesh_name: frame for s in (*deep, *easy) if s.mesh_name not in done and world.stands(s)})
    assert len(done) == 8, done
    assert max(done[s.mesh_name] for s in easy) == min(done.values()) < min(done[s.mesh_name] for s in deep), done


def test_all_who_wait_share_each_frames_spots(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    crowd = [character(9 + i * 0.1, 12, 0.0, name=f"g{i}") for i in range(30)]
    steps = [0]

    def endless(_sprite: Any, _solids: Any) -> Iterator[None]:
        while True:
            steps[0] += 1
            yield

    monkeypatch.setattr(world, "search", endless)
    window = room_of(world, *crowd)
    for _ in range(MOMENT + 5):
        steps[0] = 0
        play(window, 1)
        assert steps[0] <= SPOTS_A_FRAME
    assert steps[0] >= SPOTS_A_FRAME - 30


def test_dear_looks_cost_more_of_a_frame_and_cheap_ones_less(monkeypatch: pytest.MonkeyPatch) -> None:
    def steps(room: World, it: Any) -> int:
        return sum(1 for _ in room.search(it, []))

    paid = steps(deck_by_a_wall(), character(6, 3.4))  # (at 1.65 it asks how far one gets from the spot found)
    monkeypatch.setattr("engine.hd2d.world.REACH_SPOTS", 0)
    assert paid == steps(deck_by_a_wall(), character(6, 3.4)) + REACH_SPOTS
    flat = World(parse_hd2d({"ground": {"from": [0, 0], "to": [1600, 1600]}}), {})
    assert 800 < steps(flat, character(25, 25, -1.0)) < 1200, "7,200 spots without a floor at its height: an eighth each"


def test_a_search_begins_anew_when_the_character_is_moved_meanwhile(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("engine.hd2d.runtime.SPOTS_A_FRAME", 5)
    it = character(10, 12)
    window = room_of(world, it)
    play(window, MOMENT + 2)
    assert not stands(world, it)
    _put(it, 28, 3)
    it.mesh_entity_data["elevation"] = 3 * P
    play(window, MOMENT)
    assert feet(it) == (28.0, 3.0, 0.0), "on the floor under it now, not by where it was"


def test_the_walls_near_are_those_there_are_now() -> None:
    box = Model(Path("w.glb"), [], [Collider("w", "wall", [], (4.0, 4.0, 0.0), (6.0, 6.0, 3.0))])
    room = World(parse_hd2d({"ground": {"from": [0, 0], "to": [640, 640]}, "structures": [
        {"id": "a", "model": "w.glb", "x": 0, "y": 0}, {"id": "b", "model": "w.glb", "x": 256, "y": 0}]}), {"w.glb": box})
    assert [w.name for w in room._walls_in(3, 3, 5, 5)] == ["a/w"]
    room.set_hidden(frozenset({"a"}))
    assert room._walls_in(3, 3, 5, 5) == [] and [w.name for w in room._walls_in(12, 4, 13, 5)] == ["b/w"]
    room.set_hidden(frozenset({"b"}))
    assert [w.name for w in room._walls_in(3, 3, 5, 5)] == ["a/w"]


@pytest.fixture
def said(caplog: pytest.LogCaptureFixture) -> Iterator[pytest.LogCaptureFixture]:
    """caplog on ``engine.hd2d.runtime`` (engine loggers don't propagate: caplog would miss them)."""
    logger = logging.getLogger("engine.hd2d.runtime")
    logger.addHandler(caplog.handler)
    try:
        with caplog.at_level(logging.INFO, logger=logger.name):
            yield caplog
    finally:
        logger.removeHandler(caplog.handler)


def test_it_says_once_whom_it_put_where(world: World, said: pytest.LogCaptureFixture) -> None:
    bat = character(28, 3, 2.0, name="Bat")
    window = room_of(world, bat)
    window.scene_controller.current_scene_path = "scenes/cave.json"
    play(window, 60)
    lines = [r.getMessage() for r in said.records]
    assert len(lines) == 1 and "Bat" in lines[0] and "scenes/cave.json" in lines[0] and "2.00 m up" in lines[0]
    said.clear()
    nowhere = World(parse_hd2d({"ground": {"from": [0, 0], "to": [64, 64]}, "structures": [
        {"id": "w", "model": "w.glb", "x": 0, "y": 0}]}), {"w.glb": Model(Path("w.glb"), [], [
            Collider("w", "wall", [], (0.0, 0.0, 0.0), (2.0, 2.0, 4.0))])})
    window = room_of(nowhere, character(1, 1, name="Mole"))
    play(window, 300)
    lines = [r.getMessage() for r in said.records]
    assert len(lines) == 1 and "Mole" in lines[0] and "no free spot" in lines[0]


# ------------------------------------------------------------------ water


def _stream(structures: list[dict[str, Any]] | None = None, models: dict[str, Model] | None = None,
            depth: float = 1.1, **look: Any) -> World:
    """A flat room with a stream along y 19 m, 4 m wide and ``depth`` m deep, its water 0.19 m under the ground."""
    scene: Any = {"entities": [], "settings": {"world_width": 1600, "world_height": 1200, "hd2d": {
        "ground": {"texture": "assets/textures/grass.png", "from": [0, 0], "to": [1600, 1200]}}}}
    scene = ops.add_river(scene, "stream", [[4.0, 608.0, 128.0, -6.0], [800.0, 608.0, 128.0, -6.0], [1596.0, 608.0, 128.0, -6.0]], **look)
    scene = ops.carve_river_bed(scene, "stream", depths=[depth] * 3)
    return World(parse_hd2d({**scene["settings"]["hd2d"], "structures": structures or []}), models or {})


@pytest.fixture(scope="module")
def stream() -> World:
    return _stream()


def test_an_enemy_waiting_in_deep_water_stays_and_wades_out_to_fight(stream: World) -> None:
    bed = min(h for h, _s in stream.heights_at(25.0, 19.0))
    hero, thing = character(25, 40 / 3, tag="player", name="hero"), character(25, 19, bed)
    window = room_of(stream, hero, thing)
    it = attacker(thing, window, speed=90)
    hero.visible = False
    play(window, 60, it)
    assert feet(thing) == (25.0, 19.0, pytest.approx(bed, abs=1e-3)), "two seconds later it is still in the water"
    chaser = EnemyAI(character(20, 19, bed), window, detect_radius=2000, attack_radius=8, speed=90)
    for _ in range(60):
        chaser.update(DT)
        x, y, z = feet(chaser.entity)
        assert abs(y - 19) < 6.1 and (y == 19.0 or y < 19.0)
    assert feet(chaser.entity)[2] == pytest.approx(0.0, abs=0.05) and feet(chaser.entity)[1] < 17, "waded out"


def test_one_with_a_corner_over_blocking_water_is_let_be() -> None:
    """(It can't stand there by the player's rule, but it can walk away: nothing is wrong with it.)"""
    room = _stream(passable="block")
    y = next(16.0 + i / 50 for i in range(200) if room.stand(20.0, 16.0 + i / 50, 0.0, 0.3, 0.19) is None)
    it = character(20, y, room.stand(20.0, y, 0.0, 0.0, 0.0, allow=1e9, block=1e9)[0])  # type: ignore[index]
    window = room_of(room, it)
    before = feet(it)
    play(window, 60, EnemyAI(it, window, detect_radius=50))
    assert feet(it) == before


def test_a_boat_in_a_sequence_goes_down_the_river_and_a_guide_along_the_bank(stream: World) -> None:
    boat, guide = character(10, 19, -6 / P, name="boat"), character(10, 14, name="guide")
    x, y = at(20, 19)
    sailing = _playing(SequencePlayer(boat, room_of(stream, boat), steps=[{"type": "move_to", "x": x, "y": y, "speed": 120}]))
    into = _playing(SequencePlayer(guide, room_of(stream, guide), steps=[{"type": "move_to", "x": guide.center_x, "y": y,
                                                                         "speed": 120}]))
    for _ in range(120):
        sailing.update(DT)
        into.update(DT)
        assert elevation_of(boat) == -6 / P and feet(boat)[1] == pytest.approx(19)
    assert feet(boat)[0] == pytest.approx(20) and not boat.mesh_hd2d_floats
    assert feet(guide)[1] < 18.5, "the guide stops where it gets too deep"
    walk(room_of(stream, guide), guide, 0.0, -3.0)
    assert not getattr(guide, "mesh_hd2d_floats", False)


@pytest.mark.parametrize("depth", [0.1, 0.2, 0.35, 0.45])
def test_a_guide_a_sequence_walks_through_a_ford_in_two_steps_stands_on_the_far_bank(depth: float) -> None:
    """It stood in the ford between the steps, was taken for a boat and slid into the bank."""
    ford = _stream(depth=depth)
    guide = character(10, 14, name="guide")
    steps = [{"type": "move_to", "x": at(10, y)[0], "y": at(10, y)[1], "speed": 120} for y in (19, 24)]
    sequence = _playing(SequencePlayer(guide, room_of(ford, guide), steps=steps))
    lowest = 0.0
    for _ in range(150):
        sequence.update(DT)
        assert stands(ford, guide)
        lowest = min(lowest, elevation_of(guide))
    assert feet(guide) == (10.0, pytest.approx(24.0), pytest.approx(0.0)) and lowest < -depth


def test_a_boat_a_sequence_sets_elsewhere_lies_on_the_water_there(stream: World) -> None:
    """(In the shallows by the bank, where somebody could stand on the bed.)"""
    boat = character(10, 19, -6 / P, name="boat")
    shallow = next(18.9 - i / 20 for i in range(60) if -0.45 < min(h for h, _s in stream.heights_at(20.0, 18.9 - i / 20)))
    x, y = at(20, shallow)
    _playing(SequencePlayer(boat, room_of(stream, boat), steps=[{"type": "move_to", "x": x, "y": y, "speed": 0}])).update(DT)
    assert feet(boat) == (20.0, pytest.approx(shallow), -6 / P)


def test_what_lies_on_a_pond_floats(world: World) -> None:
    pond = {"id": "pond", "x": 640, "y": 640, "elevation": 6, "behaviours": ["WaterSurface"],
            "behaviour_config": {"WaterSurface": {"width": 256, "height": 256}}}
    room = World(parse_hd2d({"ground": {"from": [0, 0], "to": [1024, 1024]}}), {}, river.ponds_of([pond]))
    assert room.floats(character(20, 20, 6 / P)), "on its water, a hand over its bed"
    assert not room.floats(character(20, 20)) and not room.floats(character(28, 20)), "one wading, one beside it"


def test_what_floats_and_what_stands(stream: World, world: World) -> None:
    """In the shallows by the bank the bed is within a step under a boat; a character on a bridge stands dry over the water."""
    level = -6 / P
    y = next(18.9 - i / 20 for i in range(60) if level - 0.3 < min(h for h, _s in stream.heights_at(20.0, 18.9 - i / 20)))
    assert stream.floats(character(20, y, level)) and stream.floats(character(20, 19, level))
    assert not stream.floats(character(20, 13))
    assert stream.floats(character(20, 13, 2.0)), "what hangs in the air is carried as it is"
    assert not world.floats(character(16, 12, 2.0))
    deck = Model(Path("d.glb"), [], [Collider("d", "floor", [((9.0, 16.0, 1.0), (11.0, 16.0, 1.0), (11.0, 22.0, 1.0)),
                                                              ((9.0, 16.0, 1.0), (11.0, 22.0, 1.0), (9.0, 22.0, 1.0))],
                                              (9.0, 16.0, 1.0), (11.0, 22.0, 1.0))])
    crossing = _stream([{"id": "d", "model": "d.glb", "x": 0, "y": 0}], {"d.glb": deck})
    assert not crossing.floats(character(10, 19, 1.0)) and crossing.floats(character(14, 19, level))


# ------------------------------------------------------------------ strolls, schedules, jumps


def test_a_stroll_that_meets_a_ledge_ends_there_and_another_begins(world: World) -> None:
    it = character(16, 12)
    window = room_of(world, it)
    wander = WanderBehaviour(it, window, speed=120, idle_time_min=0.1, idle_time_max=0.1)
    wander._state, wander._path_tiles, wander._path_index = "wandering", [(24, 11)], 0  # (inside the east platform)
    for _ in range(100):
        wander.update(DT)
        assert stands(world, it)
        if wander._state == "idle":
            break
    assert wander._state == "idle" and 18 < feet(it)[0] < 19, "at the platform's side, not pushing at it for ever"


def test_who_flees_stays_on_the_floor(world: World) -> None:
    it, wolf = character(11, 12, 2.0), character(10, 12, 2.0, tag="player", name="hero")
    flee = FleeFromTargetBehaviour(it, room_of(world, wolf, it), target_tag="player", speed=120)
    for _ in range(100):
        flee.update(DT)
        assert stands(world, it) and elevation_of(it) == pytest.approx(2.0)


def test_a_schedules_next_place_and_a_sequences_jump_are_on_the_floor_there(world: World) -> None:
    x, y = at(24, 11)
    baker = character(10, 3, name="baker")
    NpcSchedule(baker, room_of(world, baker), schedules=[{"start_hour": 0, "end_hour": 23.9, "mode": "stand", "x": x,
                                                         "y": y}]).update(DT)
    assert feet(baker) == (24.0, 11.0, pytest.approx(2.0)) and stands(world, baker)
    guide = character(24, 11, 2.0, name="guide")
    x, y = at(10, 3)
    _playing(SequencePlayer(guide, room_of(world, guide),
                            steps=[{"type": "move_to", "x": x, "y": y, "speed": 0}])).update(DT)
    assert feet(guide) == (10.0, 3.0, 0.0)


# ------------------------------------------------------------------ rooms of another character size


def deck_by_a_wall() -> World:
    """Character size 1.65: a flat ground 20 m square, a deck 2 m up (x 4 to 8, y 0 to 4 m) and a wall along y 4."""
    tris = [((4.0, 0.0, 2.0), (8.0, 0.0, 2.0), (8.0, 4.0, 2.0)), ((4.0, 0.0, 2.0), (8.0, 4.0, 2.0), (4.0, 4.0, 2.0))]
    colliders = [Collider("deck", "floor", tris, (4.0, 0.0, 0.0), (8.0, 4.0, 2.0)),
                 Collider("wall", "wall", [], (0.0, 4.0, 0.0), (20.0, 4.2, 4.0))]
    return World(parse_hd2d({"body_scale": 1.65, "ground": {"from": [0, 0], "to": [640, 640]},
                             "structures": [{"id": "s", "model": "m.glb", "x": 0, "y": 0}]}),
                 {"m.glb": Model(Path("m.glb"), [], colliders)})


@pytest.mark.parametrize("who", ["EnemyAI", "FollowTarget", "PatternAttacker"])
def test_an_enemy_or_companion_saved_where_it_is_now_too_low_frees_itself_on_its_own_side_of_the_wall(who: str) -> None:
    """Under a 2 m deck at 1.65 (2.475 m needed). The nearest free ground is over the wall along y 4; the player's own rule
    finds the ground they could have walked to."""
    low = deck_by_a_wall()
    hero, it = character(12, 2, tag="player", name="hero"), character(6, 3.4)
    window = room_of(low, hero, it)
    behaviour = attacker(it, window) if who == "PatternAttacker" else MOVERS[who](it, window, hero)
    assert not stands(low, it)
    play(window, 60, behaviour)
    x, y, z = feet(it)
    assert stands(low, it) and y < 4.0 and z == 0.0 and (x < 3.75 or x > 8.25 or y < 0), (who, x, y, z)


# ------------------------------------------------------------------ the walk home of a PatternAttacker, through the room's own loop
# (the room marks every walker that has not stepped yet when it starts: the mark alone says nothing)
def _home_play(window: Any, seconds: float, it: Any) -> None:
    play(window, round(seconds / DT), it)


def test_an_enemy_that_stood_for_a_second_and_then_has_no_way_home_stands_and_takes_a_new_home(world: World) -> None:
    goblin = character(16, 3)
    window = room_of(world, goblin)
    it = attacker(goblin, window)
    _home_play(window, 1.2, it)  # (it stands: the room marked it when it started, and the mark stays)
    it.home, it._home_z, it._home_z_of = (22.0, 13.5), 2.0, (22.0, 13.5)  # (inside the hut: no way there from the ground)
    _home_play(window, 40.0, it)
    assert it.home != (22.0, 13.5) and math.dist(it.home, feet(goblin)[:2]) < 0.1, "no way home: its place is its home now"
    assert (goblin.mesh_velocity_x, goblin.mesh_velocity_y) == (0.0, 0.0), "and it stands"


def test_an_enemy_left_hanging_longer_than_the_walk_home_waits_keeps_its_home_and_gets_there(
        world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    real = World.search

    def slow(self: World, *args: Any, **kwargs: Any) -> Iterator[Any]:  # (the room takes its time to find a floor)
        for _ in range(4000):  # (SPOTS_A_FRAME a frame: a second and more)
            yield None
        yield from real(self, *args, **kwargs)

    monkeypatch.setattr(World, "search", slow)
    goblin = character(24, 3)
    window = room_of(world, goblin)
    it = attacker(goblin, window)
    play(window, 1, it)
    home = it.home
    _put(goblin, 16, 8)
    goblin.mesh_entity_data["elevation"] = 2 * P
    hung = 0
    while elevation_of(goblin) == 2.0 and hung < 600:
        play(window, 1, it)
        hung += 1
        assert it.home == home and it._way.standing is None, "in the air, it is still where it lives"
    assert hung * DT > 1.4, "(it hung for longer than the walk home waits when it is blocked)"
    _home_play(window, 40.0, it)
    assert it.home == home and stands(world, goblin) and feet(goblin)[0] == pytest.approx(24.0, abs=0.3), "put down, and home"


def test_an_enemy_the_room_cannot_put_anywhere_does_not_run_on_the_spot_for_good(world: World) -> None:
    goblin = character(24, 3)
    window = room_of(world, goblin)
    it = attacker(goblin, window)
    play(window, 1, it)
    goblin.center_x, goblin.center_y = at(80.0, 60.0)  # (far outside the ground: no free spot near)
    _home_play(window, 10.0, it)
    assert (goblin.mesh_velocity_x, goblin.mesh_velocity_y) == (0.0, 0.0), "it stands"
    assert it.home == pytest.approx(feet(goblin)[:2], abs=0.1), "and its place is its home"
