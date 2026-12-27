"""E18 (reported by a game built on Mesh, Saltwake) in a real hidden window: arriving through a door into an HD-2D room,
the player stands on the floor at the arrival spot, walks on from there and uses the door again; a save made there loads
in a fresh window standing and facing the same way.

The HD-2D room is the floors demo's crossing (tooling/hd2d_floors_demo.py: ground, west stairs, a solid platform 2 m
up, a bridge deck over an open underpass), linked to a 2D Cottage by ``link_rooms`` (its door on the platform), the
room's saved player on the ground at the far end. Each arrival moves the crossing's arrival spot (``move_entity``,
``set_entity_fields``: Studio's own operations) and comes through the Cottage's door. The player is moved only by held
keys. Hidden window only. GL-gated: set MESH_GL_SMOKE=1. The floor rule's every case: tests/test_arrival_spot_floor_facing.py.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from engine import optional_arcade
from engine.hd2d.placement import PIXELS_PER_METRE as M

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
    # the game's own interaction prompt (not HD-2D) draws with arcade.draw_text, which warns about its speed
    pytest.mark.filterwarnings("ignore:draw_text is an extremely slow function"),
]

REPO = Path(__file__).resolve().parents[1]
FEET = 18.0  # px: the template's 48 px player's feet (its movement box) are this far below its centre
DOOR = (11.0, 14.5)  # m: the crossing's door to the Cottage, on the platform
SLOT = "e18_terrace"


def _project(root: Path) -> Any:
    from engine import authoring
    from engine.studio_project import Project

    sys.path.insert(0, str(REPO / "tooling"))
    try:
        import hd2d_floors_demo
    finally:
        sys.path.remove(str(REPO / "tooling"))
    hd2d_floors_demo.build(root)
    config = json.loads((root / "config.json").read_text(encoding="utf-8"))
    config.update(width=320, height=200, vsync=False, master_volume=0.0, tour_completed=True)
    (root / "config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    project = Project(root, config["world_file"])
    cottage = project.add_room("Cottage")
    authoring.apply(project, [{"op": "link_rooms", "key_a": project.start_key(), "at_a": [DOOR[0] * M, DOOR[1] * M],
                               "key_b": cottage, "at_b": [320.0, 224.0]}])
    project.save()
    return project


class Play:
    def __init__(self, game: Any) -> None:
        self.game, self.project = game, game.project
        self.start = self.project.start_key()
        self.cottage = next(key for key, name, _path in self.project.rooms() if name == "Cottage")

    def in_room(self, key: str) -> bool:
        return str(self.game.sc.current_scene_path).replace("\\", "/").endswith(self.game.path(key).replace("\\", "/"))

    def spot(self) -> dict[str, Any]:
        return next(e for e in self.project.scene(self.start)["entities"] if e.get("tag") == "spawn_point")

    def arrive(self, feet: tuple[float, float], fields: dict[str, Any]) -> Any:
        """Put the crossing's arrival spot where the player's feet are to land (m) with ``fields``, then come through
        the Cottage's door. The player, arrived."""
        from engine import authoring

        spot = self.spot()
        authoring.apply(self.project, [
            {"op": "move_entity", "room": self.start, "entity_id": spot["id"], "x": feet[0] * M,
             "y": feet[1] * M + FEET},
            {"op": "set_entity_fields", "room": self.start, "entity_id": spot["id"],
             "fields": {"elevation": 0.0, **fields}}])
        self.project.save()
        self.game.enter(self.cottage)
        door = next(s for s in self.game.sc.all_sprites if getattr(s, "mesh_tag", "") == "door")
        hero = self.game.player()
        hero.center_x, hero.center_y = door.center_x, door.center_y
        assert self.frames_until(lambda: self.in_room(self.start), 120), "the Cottage's door didn't lead back"
        hero = self.game.player()
        assert (hero.center_x, hero.center_y) == (feet[0] * M, feet[1] * M + FEET), "at the arrival spot"
        return hero

    def frames_until(self, done: Callable[[], bool], limit: int) -> bool:
        for _ in range(limit):
            if done():
                return True
            self.game.frames(1)
        return done()

    def hold(self, key: str, done: Callable[[], bool], limit: int = 600) -> bool:
        """Hold ``key`` (the OS's press and release events) until ``done`` or the player stops moving."""
        code = getattr(optional_arcade.arcade.key, key)
        self.game.window.dispatch_event("on_key_press", code, 0)
        reached, stalled = False, 0
        try:
            for _ in range(limit):
                if done():
                    reached = True
                    break
                hero = self.game.player()
                before = (hero.center_x, hero.center_y)
                self.game.frames(1)
                stalled = stalled + 1 if (hero.center_x, hero.center_y) == before else 0
                if stalled > 12:
                    break
        finally:
            self.game.window.dispatch_event("on_key_release", code, 0)
            self.game.frames(2)
        return reached or done()


def _where(hero: Any) -> dict[str, Any]:
    from engine.physics_runtime import _sprite_to_aabb

    box = _sprite_to_aabb(hero)
    controller = next(b for b in hero.mesh_behaviours_runtime if type(b).__name__ == "PlayerController")
    animator = next(b for b in hero.mesh_behaviours_runtime if type(b).__name__ == "SpriteAnimatorBehaviour")
    return {"feet_m": (round(box.x / M, 2), round(box.y / M, 2)), "at": (hero.center_x, hero.center_y),
            "elevation_m": round(float(hero.mesh_entity_data.get("elevation", 0.0)) / M, 3),
            "floor": getattr(hero, "mesh_hd2d_floor", None),
            "facing": (controller._facing, hero.mesh_entity_data.get("facing"), animator._facing)}


def _settled(play: Play, frames: int = 10) -> list[dict[str, Any]]:
    out = []
    for _ in range(frames):
        play.game.frames(1)
        out.append(_where(play.game.player()))
    return out


@pytest.fixture(scope="module")
def run(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """Every arrival in one window, then the save loaded in a fresh one (one window open at a time)."""
    from engine.scene_lifecycle_controller import handle_pending_scene_load
    from tests._real_game import real_game

    base = tmp_path_factory.mktemp("e18")
    project = _project(base / "game")
    launch = base / "elsewhere"
    launch.mkdir()
    report: dict[str, Any] = {}
    with real_game(project, launch) as game:
        play = Play(game)
        assert type(game.window.hd2d_world).__name__ == "World", "the crossing plays HD-2D"
        saved_player = next(e for e in project.scene(play.start)["entities"] if e.get("tag") == "player")
        report["room_player_elevation"] = float(saved_player.get("elevation", 0.0))

        # The terrace (E18): the spot on the platform, saved at 0 as Studio saves it; walk to the door and through it.
        play.arrive((11.0, 12.0), {"facing": "left"})
        report["terrace"] = _settled(play)
        report["terrace_door"] = play.hold("UP", lambda: play.in_room(play.cottage))

        # The stairs: the top (on the platform at their head), down them to the ground, back up and through the door.
        play.arrive((10.0, 9.5), {})
        report["stairs_top"] = _where(game.player())
        heights: list[float] = []
        report["stairs_down"] = play.hold("DOWN", lambda: (heights.append(_where(game.player())["elevation_m"])
                                                           or _where(game.player())["feet_m"][1] <= 4.0))
        report["stairs_heights"], report["stairs_bottom"] = heights, _where(game.player())
        report["stairs_up"] = play.hold("UP", lambda: _where(game.player())["feet_m"][1] >= 12.0)
        report["stairs_up_at"] = _where(game.player())
        play.hold("RIGHT", lambda: _where(game.player())["feet_m"][0] >= DOOR[0])
        report["stairs_door"] = play.hold("UP", lambda: play.in_room(play.cottage))

        # The foot of the stairs: the ground.
        play.arrive((10.0, 4.0), {})
        report["stairs_foot"] = _settled(play, 2)[-1]

        # Under the open bridge deck: the floor nearest the spot's saved elevation, either way; then walk west.
        for name, saved in (("deck_ground", 0.0), ("deck_top", 64.0)):
            play.arrive((16.0, 12.0), {"elevation": saved})
            report[name] = _settled(play, 2)[-1]
            play.hold("LEFT", lambda: _where(game.player())["feet_m"][0] <= 14.5)
            report[f"{name}_walked"] = _where(game.player())

        # The save: just arrived on the terrace, facing left.
        play.arrive((11.0, 12.0), {"facing": "left"})
        game.frames(2)
        report["saved"] = _where(game.player())
        assert game.window.save_manager.save_game(SLOT), "the save was refused"
    with real_game(project, launch) as fresh:
        play = Play(fresh)
        assert fresh.window.save_manager.load_game(SLOT), "the load was refused"
        handle_pending_scene_load(fresh.sc)
        fresh.frames(2)
        report["loaded_room"] = str(fresh.sc.room_path).replace("\\", "/")  # (the scene itself is the save slot)
        report["loaded_pending_spawn"] = fresh.window.get_next_spawn_point()
        report["loaded"] = _settled(play)
        report["loaded_door"] = play.hold("UP", lambda: play.in_room(play.cottage))
    return report


def test_arriving_on_a_terrace_whose_spot_saved_no_elevation_stands_on_it_and_uses_the_door(run: dict) -> None:
    assert run["room_player_elevation"] == 0.0, "precondition: the room's saved player stands on the ground"
    for frame in run["terrace"]:
        assert frame["elevation_m"] == 2.0 and frame["floor"] == "crossing/col_platform_west", frame
    assert run["terrace_door"], "walked to the door on the terrace and through it"


def test_arriving_at_the_head_of_the_stairs_walks_down_them_and_back_up_to_the_door(run: dict) -> None:
    assert run["stairs_top"]["elevation_m"] == 2.0
    assert run["stairs_down"], "walked down the stairs"
    heights = run["stairs_heights"]
    assert heights == sorted(heights, reverse=True) and 0.0 in heights and 1.0 < max(heights), "down step by step"
    assert run["stairs_bottom"]["elevation_m"] == 0.0 and run["stairs_bottom"]["floor"] == "ground"
    assert run["stairs_up"] and run["stairs_up_at"]["elevation_m"] == 2.0, "and back up onto the platform"
    assert run["stairs_door"], "then through the door"


def test_arriving_at_the_foot_of_the_stairs_stands_on_the_ground(run: dict) -> None:
    assert run["stairs_foot"]["elevation_m"] == 0.0 and run["stairs_foot"]["floor"] == "ground"


def test_arriving_under_an_open_deck_takes_the_floor_nearest_the_spots_elevation(run: dict) -> None:
    assert run["deck_ground"]["elevation_m"] == 0.0 and run["deck_ground"]["floor"] == "ground"
    assert run["deck_ground_walked"]["elevation_m"] == 0.0 and run["deck_ground_walked"]["feet_m"][0] <= 14.5, \
        "walks on under the deck"
    assert run["deck_top"]["elevation_m"] == 2.0 and run["deck_top"]["floor"] == "crossing/col_bridge_deck"
    assert run["deck_top_walked"]["elevation_m"] == 2.0 and run["deck_top_walked"]["feet_m"][0] <= 14.5, \
        "walks on along the deck"


def test_an_arrival_facing_holds_frame_after_frame(run: dict) -> None:
    assert [frame["facing"] for frame in run["terrace"]] == [("left", "left", "left")] * 10


def test_a_save_made_on_the_terrace_loads_in_a_fresh_window_standing_and_facing_the_same_way(run: dict) -> None:
    saved = run["saved"]
    assert saved["elevation_m"] == 2.0 and saved["facing"] == ("left", "left", "left")
    assert run["loaded_room"].endswith("/scenes/start.json") and run["loaded_pending_spawn"] is None
    for frame in run["loaded"]:
        assert frame["at"] == saved["at"], "where it was saved: no arrival applied again"
        assert frame["elevation_m"] == 2.0 and frame["floor"] == "crossing/col_platform_west", frame
        assert frame["facing"] == ("left", "left", "left"), frame
    assert run["loaded_door"], "walks on from there and through the door"


def test_an_older_save_which_knows_no_height_stands_on_the_floor_where_it_was_made(tmp_path: Path) -> None:
    """saves/save_1.json holds only where the player was (x, y): on the terrace they'd stand inside it, at the height of
    the room's saved player. From the room itself and from another one."""
    from engine.savegame import SaveGameV1, apply_savegame_to_window
    from tests._real_game import real_game

    project = _project(tmp_path / "game")
    with real_game(project, tmp_path) as game:
        play = Play(game)
        feet = (11.0, 12.0)
        save = SaveGameV1(scene_path=game.path(play.start), player_x=feet[0] * M, player_y=feet[1] * M + FEET, flags={})
        for came_from in (play.start, play.cottage):
            game.enter(came_from)
            apply_savegame_to_window(game.window, save)
            game.frames(2)
            assert play.in_room(play.start)
            at = _settled(play, 3)[-1]
            assert (at["feet_m"], at["elevation_m"]) == (feet, 2.0), (came_from, at)
            assert play.hold("DOWN", lambda: _where(game.player())["feet_m"][1] <= 11.0), "and walks on from there"


@pytest.mark.parametrize("height", [float("nan"), float("inf"), 10**400, None], ids=["nan", "inf", "400 digits", "null"])
def test_a_slot_whose_height_is_damaged_stands_on_the_floor_where_it_was_made(tmp_path: Path, height: Any) -> None:
    from tests._real_game import real_game

    project = _project(tmp_path / "game")
    with real_game(project, tmp_path) as game:
        play = Play(game)
        play.arrive((11.0, 12.0), {})
        game.frames(2)
        assert _where(game.player())["elevation_m"] == 2.0 and game.window.save_manager.save_game(SLOT)
        path = Path(game.window.save_manager.get_save_path(SLOT))
        save = json.loads(path.read_text(encoding="utf-8"))
        hero = next(e for e in save["entities"] if e.get("id") == game.player().mesh_id)
        hero["elevation"] = height
        path.write_text(json.dumps(save), encoding="utf-8")
        game.enter(play.cottage)
        assert game.window.save_manager.load_game(SLOT)
        game.frames(2)
        at = _settled(play, 3)[-1]
        assert (at["feet_m"], at["elevation_m"]) == ((11.0, 12.0), 2.0), at
        assert play.hold("DOWN", lambda: _where(game.player())["feet_m"][1] <= 11.0), "and walks on from there"
