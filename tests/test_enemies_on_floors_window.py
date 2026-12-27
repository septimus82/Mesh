"""An enemy on HD-2D floors in a real hidden GameWindow (the game's own loading, update, combat and saving): it comes down
the stone crossing's stairs to the player and the two hit each other (TD6: it stood 2 m up in the air over the grass, and
neither could), one an old save left hanging is on the ground after loading, and one that a cutscene set down in the air, or
that a condition brought back there, goes on from the ground. The World is the crossing's, given to
the window as engine.hd2d.runtime would, with a stand-in renderer. The last tests play the HD-2D starter village itself: a
cutscene may hold anybody in the air, and the player it moved can walk, also from a save made while they could not.
Every mover's cases: tests/test_movers_hd2d.py. GL-gated: set MESH_GL_SMOKE=1."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Iterator
from unittest.mock import MagicMock

import pytest

from engine import optional_arcade
from engine import project_ops as ops

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="real hidden window is opt-in (set MESH_GL_SMOKE=1)")]

CROSSING = Path(__file__).resolve().parents[1] / "tooling" / "hd2d_assets" / "stone_crossing.glb"


@pytest.fixture()
def arena(tmp_path: Path) -> Iterator[Any]:
    from tests._b01_arena import Arena, close_window, make_window

    window = make_window()
    try:
        yield Arena(window, tmp_path)
    finally:
        close_window(window)


def _person(eid: str, tag: str, x: float, y: float, elevation: float, enemy: str, **behaviours: Any) -> dict[str, Any]:
    """A 32 px person whose feet box (the bottom quarter) is centred at (x, y) m."""
    from tests._b01_arena import PIC

    config = {"Health": {"max_hp": 50, "hp": 50},
              "Combat": {"target_tag": enemy, "damage": 5, "cooldown": 0.2, "range": 24}, **behaviours}
    return {"id": eid, "name": eid, "tag": tag, "x": x * 32, "y": y * 32 + 8, "sprite": PIC, "scale": 0.5,
            "layer": "entities", "elevation": elevation, "components": {"collider": {"kind": "box", "auto": True}},
            "behaviours": list(config), "behaviour_config": config}


def _floors(window: Any) -> None:
    from engine.hd2d.glb import load_glb
    from engine.hd2d.settings import parse_hd2d
    from engine.hd2d.world import World

    window.hd2d_world = World(parse_hd2d({"structures": [{"id": "crossing", "model": "c.glb", "x": 512, "y": 384}],
                                          "ground": {"to": [1024, 768]}}), {"c.glb": load_glb(CROSSING)})
    window.hd2d_renderer, window.hd2d_world.tended = MagicMock(gate_flags=(), light_ease={}), True


CHASE = {"detect_radius": 600, "lose_radius": 900, "attack_radius": 34, "speed": 120}


def _swing(sprite: Any, toward: Any) -> None:
    combat = next(b for b in sprite.mesh_behaviours_runtime if type(b).__name__ == "Combat")
    combat.attack(toward=(toward.center_x - sprite.center_x, toward.center_y - sprite.center_y))


def test_an_enemy_comes_down_the_stairs_and_both_can_hit_each_other(arena: Any) -> None:
    from tests._b01_arena import hp_of

    arena.write_room(_person("Hero", "player", 10, 3, 0, "enemy"),
                     _person("Goblin", "enemy", 10, 12, 64, "player", EnemyAI=CHASE))
    arena.enter()
    _floors(arena.window)
    hero, goblin = arena.by_id("Hero"), arena.by_id("Goblin")
    for _ in range(80):  # 4 s: 9 m, down the stairs (a 2.4 s walk), then it swings
        arena.window.on_update(0.05)
    assert goblin.mesh_entity_data["elevation"] == 0.0 and goblin.mesh_hd2d_floor == "ground"
    assert hp_of(hero) < 50, "it hits the player"
    _swing(hero, goblin)
    for _ in range(3):
        arena.window.on_update(0.05)
    assert hp_of(goblin) == 45, "and the player hits it"


def test_an_enemy_an_old_save_left_in_the_air_is_on_the_ground_when_play_goes_on(arena: Any) -> None:
    arena.write_room(_person("Hero", "player", 10, 3, 0, "enemy"),
                     _person("Goblin", "enemy", 10, 12, 64, "player", EnemyAI={**CHASE, "detect_radius": 10}))
    arena.enter()
    _floors(arena.window)
    goblin = arena.by_id("Goblin")
    goblin.center_x, goblin.center_y = 14 * 32, 3 * 32 + 8  # (walked off the hill at its height, as before)
    arena.save()
    assert arena.load()
    _floors(arena.window)
    goblin = arena.by_id("Goblin")
    assert (goblin.center_x, goblin.mesh_entity_data["elevation"]) == (448, 64), "the save has it 2 m up over the grass"
    for _ in range(12):
        arena.window.on_update(0.05)
    assert (goblin.center_x, goblin.center_y, goblin.mesh_entity_data["elevation"]) == (448, 104, 0.0)


def _cutscene(arena: Any, who: str, x: float, y: float) -> None:
    scenes = arena.window.cutscene_controller
    scenes.register_cutscenes([{"id": "carry", "steps": [{"type": "move_entity", "entity": who, "x": x * 32, "y": y * 32 + 8,
                                                          "duration": 0.5}]}])
    assert scenes.play_cutscene("carry")
    for _ in range(40):
        arena.window.on_update(0.05)
        if not scenes.is_running:
            return
    raise AssertionError("the cutscene never ended")


def test_an_enemy_and_a_companion_a_cutscene_slid_off_the_hill_go_on_from_the_grass(arena: Any) -> None:
    from tests._b01_arena import hp_of

    hero = _person("Hero", "player", 16, 3, 0, "enemy")
    pal = _person("Pal", "friend", 12, 14, 64, "enemy", FollowTarget={"follow_target": "Hero", "follow_speed": 0.01})
    arena.write_room(hero, _person("Goblin", "enemy", 11, 12, 64, "player", EnemyAI={**CHASE, "detect_radius": 200}), pal)
    arena.enter()
    _floors(arena.window)
    goblin, companion = arena.by_id("Goblin"), arena.by_id("Pal")
    arena.window.on_update(0.05)
    for name, x in (("Goblin", 16), ("Pal", 18)):
        _cutscene(arena, name, x, 7)
    follow = next(b for b in companion.mesh_behaviours_runtime if type(b).__name__ == "FollowBehaviour")
    follow.speed = 120.0
    for _ in range(60):
        arena.window.on_update(0.05)
    assert goblin.mesh_entity_data["elevation"] == companion.mesh_entity_data["elevation"] == 0.0
    assert hp_of(arena.by_id("Hero")) < 50, "the enemy came and hit"
    hero_sprite = arena.by_id("Hero")
    assert abs(companion.center_x - hero_sprite.center_x) + abs(companion.center_y - hero_sprite.center_y) < 4, "beside the player"


def test_an_enemy_a_condition_brings_back_in_the_air_goes_on_from_the_ground(arena: Any) -> None:
    arena.write_room(_person("Hero", "player", 16, 3, 0, "enemy"),
                     {**_person("Goblin", "enemy", 11, 12, 64, "player", EnemyAI={**CHASE, "detect_radius": 10}),
                      "forbid_flags": ["asleep"]})
    arena.enter()
    _floors(arena.window)
    arena.window.on_update(0.05)
    goblin = arena.by_id("Goblin")
    arena.window.set_flag("asleep", True)
    arena.window.on_update(0.05)
    assert not goblin.sprite_lists, "gone"
    arena.window.set_flag("asleep", False)
    arena.window.on_update(0.05)
    goblin = arena.by_id("Goblin")
    goblin.center_x, goblin.center_y = 16 * 32, 8 * 32 + 8  # (a script sets it down as it comes back)
    for _ in range(14):
        arena.window.on_update(0.05)
    assert (goblin.center_x, goblin.center_y, goblin.mesh_entity_data["elevation"]) == (512, 264, 0.0)


# ------------------------------------------------------------------ the starter village, drawn by its own renderer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tooling"))


@pytest.fixture()
def village(tmp_path: Path) -> Iterator[Any]:
    """The village's room, played after ``people`` joined it: ``enter(*people)``."""
    import hd2d_visual_study as study

    root = study.new_project(tmp_path, "project", stage6a=False)
    game = study.HiddenGame(root, size=(320, 180))
    room = root / study.SCENES / "start.json"

    def enter(*people: dict[str, Any], player: tuple[float, float, float], size: float = 1.0, river: bool = False) -> Any:
        scene = json.loads(room.read_text(encoding="utf-8"))
        if size != 1.0:
            scene["settings"]["hd2d"]["body_scale"] = size
        if river:  # (along y 33 m, 1.1 m deep)
            scene = ops.add_river(scene, "stream", [[x * 32.0, 33 * 32.0, 70.4, -6.0] for x in (0.25, 20.0, 39.75)])
            scene = ops.carve_river_bed(scene, "stream", depths=[1.1, 1.1, 1.1])
        hero = next(e for e in scene["entities"] if e.get("prefab_id") == "player")
        hero.update(x=player[0] * 32, y=player[1] * 32 + 18, elevation=player[2] * 32)
        scene["entities"] += people
        room.write_text(json.dumps(scene), encoding="utf-8")
        game.load(f"{study.SCENES}/start.json")
        assert game.window.hd2d_world is not None
        return game

    try:
        yield enter
    finally:
        game.close()


def _carry(game: Any, *steps: dict[str, Any]) -> None:
    scenes = game.window.cutscene_controller
    scenes.register_cutscenes([{"id": "carry", "steps": list(steps)}])
    assert scenes.play_cutscene("carry")


def _height(sprite: Any) -> float:
    return sprite.mesh_entity_data["elevation"] / 32


def _to(who: str, x: float, y: float, seconds: float) -> dict[str, Any]:
    return {"type": "move_entity", "entity": who, "x": x * 32, "y": y * 32 + 18, "duration": seconds}


FLYERS = {"Goblin": {"EnemyAI": CHASE}, "Pal": {"FollowTarget": {"follow_target": "Player", "follow_speed": 60}},
          "Shield": {"PatternAttacker": {"patterns": []}}, "Stroller": {"Wander": {"idle_time_min": 30, "idle_time_max": 30}}}


def test_a_cutscene_that_begins_with_the_room_holds_them_in_the_air_and_they_stand_when_it_is_over(village: Any) -> None:
    people = [_person(name, "enemy", 8 + i * 2, 34, 96, "player", **config) for i, (name, config) in enumerate(FLYERS.items())]
    game = village(*people, player=(20, 6, 0))
    _carry(game, _to("Goblin", 8, 32, 0.5), {"type": "wait", "duration": 2.0}, _to("Goblin", 8, 34, 0.5))
    frames = 0
    while game.window.cutscene_controller.is_running:
        game.step(1)
        frames += 1
        if game.window.cutscene_controller.is_running:
            assert {name: _height(game.sprite(name)) for name in FLYERS} == dict.fromkeys(FLYERS, 3.0), frames
    game.step(1)
    assert frames > 170 and {name: _height(game.sprite(name)) for name in FLYERS} == dict.fromkeys(FLYERS, 0.0)


@pytest.mark.parametrize(("start", "goal", "height"), [
    ((14, 24, 2), (20, 20), 0.0), ((20, 20, 0), (11, 24), 2.0)], ids=["off the hill", "onto the hill"])
def test_a_player_a_cutscene_moved_can_walk(village: Any, start: Any, goal: Any, height: float) -> None:
    game = village(player=start)
    game.step(5)
    player = game.player()
    _carry(game, _to(player.mesh_name, *goal, 0.0), {"type": "wait", "duration": 0.3})
    game.step(5)
    assert _height(player) == start[2], "not in the middle of it"
    game.step(30)
    x = player.center_x
    assert _height(player) == pytest.approx(height)
    game.hold(game.arcade.key.D, 20)
    assert player.center_x > x + 10, "and the keys move them"


def test_a_save_made_while_the_player_was_stuck_in_the_air_loads_on_the_ground(village: Any) -> None:
    from engine.scene_lifecycle_controller import handle_pending_scene_load

    game = village(player=(14, 24, 2))
    game.step(5)
    player = game.player()
    player.center_x, player.center_y = 20 * 32, 20 * 32 + 18  # (as the game before this left them: nothing put them down)
    game.step(30)
    assert _height(player) == 2.0, "a game's own script may set the player's height: only a cutscene's end or a load looks"
    assert game.window.save_manager.save_game("stuck") and game.window.save_manager.load_game("stuck")
    handle_pending_scene_load(game.window.scene_controller)
    game.step(40)
    player = game.player()
    assert _height(player) == 0.0 and player.center_x == 640
    game.hold(game.arcade.key.D, 20)
    assert player.center_x > 650


def test_a_script_that_lifts_the_player_soon_after_a_load_keeps_them_up(village: Any) -> None:
    from engine.scene_lifecycle_controller import handle_pending_scene_load

    game = village(player=(20, 34, 0))
    game.step(5)
    assert game.window.save_manager.save_game("ride") and game.window.save_manager.load_game("ride")
    handle_pending_scene_load(game.window.scene_controller)
    player = game.player()
    game.hold(game.arcade.key.D, 90)  # (they walk without a stop)
    assert player.center_x > 700
    player.mesh_entity_data["elevation"] = 32.0  # (a ladder, a ride)
    for _ in range(90):
        game.step(1)
        assert _height(player) == 1.0


@pytest.mark.parametrize(("size", "start", "goal"), [
    (1.0, (24, 24, 2), (24.8, 10.8)), (0.5, (28, 25, 2), (30.3, 34.4)), (0.5, (16, 24, 2), (17.5, 9.1)),
    (1.65, (12, 24, 2), (13.6, 19.8)), (1.65, (15, 14, 0), (16.2, 17.4))],
    ids=["against the lamp", "size 0.5, over the grass", "size 0.5, by the path", "size 1.65, by the hill", "size 1.65, the stairs' side"])
def test_a_player_set_down_far_from_any_free_spot_gets_a_floor_and_can_walk(village: Any, size: float, start: Any,
                                                                            goal: Any) -> None:
    """The search takes many frames here; it was dropped after the first."""
    game = village(player=start, size=size)
    game.step(5)
    player, world = game.player(), game.window.hd2d_world
    _carry(game, _to(player.mesh_name, *goal, 1.0))
    game.step(61)
    game.step(120)
    assert not game.window.cutscene_controller.is_running and world.stands(player), _height(player)
    x, y = player.center_x, player.center_y
    game.hold(game.arcade.key.D, 15)
    game.hold(game.arcade.key.S, 15)
    assert abs(player.center_x - x) + abs(player.center_y - y) > 8, "and the keys move them"


def test_a_save_made_under_the_bed_of_a_deep_river_loads_on_a_floor(village: Any) -> None:
    from engine.scene_lifecycle_controller import handle_pending_scene_load

    game = village(player=(28, 33, 0), river=True)
    player = game.player()
    player.center_x, player.center_y, player.mesh_entity_data["elevation"] = 28 * 32, 33 * 32 + 18, -2.0 * 32
    assert game.window.save_manager.save_game("sunk") and game.window.save_manager.load_game("sunk")
    handle_pending_scene_load(game.window.scene_controller)
    assert _height(game.player()) == -2.0
    game.step(200)
    player = game.player()
    x = player.center_x
    assert game.window.hd2d_world.stands(player)
    game.hold(game.arcade.key.D, 20)
    assert player.center_x > x + 8
