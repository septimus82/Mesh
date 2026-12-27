"""Enemies and companions on HD-2D floors: whatever moves through the scene's mover (EnemyAI, FollowTarget, Wander,
RangedEnemyAI, PatrolChase, a sequence's move_to...) goes by the floors as the player and Patrol do (World.move): up and
down the stairs, over a bridge and under it, never off a ledge, never hanging or buried. One placed or saved off its floor,
or where its room's character size no longer lets it stand, is put on one. 2D rooms: the 2D mover, untouched.

Headless, through the scene's own mover (engine.scene_controller_parts.gameplay_runtime): a World from parse_hd2d and the
stone crossing's Blender collision (two 2 m platforms, a bridge between them, stairs up the west one)."""

from __future__ import annotations

from pathlib import Path
from types import MethodType, SimpleNamespace
from typing import Any

import pytest

from engine.behaviours.enemy_ai import EnemyAI
from engine.behaviours.flee_from_target import FleeFromTargetBehaviour
from engine.behaviours.follow import FollowBehaviour
from engine.behaviours.follow_path import FollowPathBehaviour
from engine.behaviours.npc_schedule import NpcSchedule
from engine.behaviours.patrol_chase import PatrolChaseBehaviour
from engine.behaviours.pattern_attacker import SEAT_S, PatternAttacker
from engine.behaviours.ranged_enemy_ai import RangedEnemyAI
from engine.behaviours.sequence_player import SequencePlayer
from engine.behaviours.wander import WanderBehaviour
from engine.hd2d.glb import Collider, Model, load_glb
from engine.hd2d.settings import parse_hd2d
from engine.hd2d.world import World, elevation_of, same_level
from engine.pathfinding import NavGrid
from engine.scene_controller_parts.gameplay_runtime import move_entity_with_collision

pytestmark = pytest.mark.fast

CROSSING = Path(__file__).resolve().parents[1] / "tooling" / "hd2d_assets" / "stone_crossing.glb"
DT = 1 / 30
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


def character(x_m: float, y_m: float, elevation_m: float = 0.0, *, tag: str = "enemy", name: str = "it") -> Any:
    """A 32 x 48 px character whose feet box (the bottom quarter) is centred at (x, y) m."""
    return Character(center_x=x_m * P, center_y=y_m * P + 18, width=32.0, height=48.0, scale_x=1.0, visible=True,
                     sprite_lists=[object()], mesh_name=name, mesh_id=name, mesh_tag=tag, mesh_behaviours_runtime=[],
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
    scene = SimpleNamespace(all_sprites=list(sprites), solid_sprites=list(solids), get_nav_grid=lambda: grid)
    window = SimpleNamespace(hd2d_world=world, scene_controller=scene, event_bus=None, paused=False, game_over=False,
                             find_sprite_by_name=lambda name: next(s for s in sprites if s.mesh_name == name),
                             game_state_controller=None, day_night=None, engine_config=None, is_dialogue_active=None,
                             is_input_locked=None, emit_signal=lambda *_a, **_k: None, get_flag=None,
                             close_dialogue=None, console_log=lambda *_a: None,
                             lock_player_input=lambda *_a: None, unlock_player_input=lambda *_a: None)
    scene.window = window
    scene.move_entity_with_collision = MethodType(move_entity_with_collision, scene)
    window.move_entity_with_collision = scene.move_entity_with_collision
    return window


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
    assert sprite.mesh_entity_data["elevation"] == 0.0 and not hasattr(sprite, "mesh_hd2d_seated")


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
def test_an_enemy_an_old_save_left_hanging_is_on_the_ground_before_it_attacks(world: World, z: float) -> None:
    hero, goblin = character(10, 3, tag="player", name="hero"), character(10.9, 3, z)
    ai = EnemyAI(goblin, room_of(world, hero, goblin), detect_radius=300, attack_radius=40, speed=60)
    ai.update(DT)
    assert elevation_of(goblin) == 0.0 and same_level(world, hero, goblin)


@pytest.mark.parametrize("ai", [EnemyAI, RangedEnemyAI])
def test_an_enemy_placed_in_the_air_waits_on_the_ground(world: World, ai: Any) -> None:
    hero, goblin = character(10, 3, tag="player", name="hero"), character(28, 3, 2.0)
    waiting = ai(goblin, room_of(world, hero, goblin), detect_radius=100)
    waiting.update(DT)
    assert feet(goblin) == (28.0, 3.0, 0.0)


def attacker(sprite: Any, window: Any, **config: Any) -> PatternAttacker:
    behaviour = PatternAttacker(sprite, window, **{"aggro_range": 400, "leash_range": 600, "speed": 60, "patterns": [
        {"name": "cut", "area": {"shape": "circle", "reach": 1.0, "radius": 0.8}}], **config})
    behaviour._emit = lambda *_a, **_k: None  # type: ignore[method-assign]
    return behaviour


@pytest.mark.parametrize("z", [2.0, -0.6])
def test_a_pattern_attacker_placed_off_its_floor_is_put_on_it_once_and_fights(world: World, z: float) -> None:
    hero, goblin = character(10, 3, tag="player", name="hero"), character(14, 3, z)
    it = attacker(goblin, room_of(world, hero, goblin))
    for _ in range(int(SEAT_S / DT) - 1):
        it.update(DT)
        assert elevation_of(goblin) == z and it.target is None
    for _ in range(4):
        it.update(DT)
    assert elevation_of(goblin) == 0.0 and it.target is hero and stands(world, goblin)
    assert it.home[0] == pytest.approx(14, abs=1.0)


def test_a_pattern_attacker_placed_partly_in_a_wall_gets_a_home_it_can_stand_on(world: World) -> None:
    goblin = character(13.2, 12)  # (its feet box reaches into the west platform's side at x 13)
    it = attacker(goblin, room_of(world, goblin))
    assert not stands(world, goblin)
    for _ in range(60):
        it.update(DT)
    assert stands(world, goblin) and it.home == (pytest.approx(feet(goblin)[0]), pytest.approx(feet(goblin)[1]))
    assert goblin.mesh_velocity_x == goblin.mesh_velocity_y == 0.0, "and doesn't walk back into it"


def test_a_pattern_attacker_a_script_carries_through_the_air_is_left_to_it(world: World) -> None:
    hero, climber = character(10, 3, tag="player", name="hero"), character(18.2, 15, 0.5)
    it = attacker(climber, room_of(world, hero, climber))
    for i in range(60):  # (2 s, four times SEAT_S)
        climber.mesh_entity_data["elevation"] = (0.5 + i * 0.01) * P
        x, y = climber.center_x, climber.center_y
        it.update(DT)
        assert (climber.center_x, climber.center_y, elevation_of(climber)) == (x, y, pytest.approx(0.5 + i * 0.01))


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
    for _ in range(30):
        behaviour.update(DT)
    x, y, z = feet(it)
    assert stands(low, it) and y < 4.0 and z == 0.0 and (x < 3.75 or x > 8.25 or y < 0), (who, x, y, z)
