"""The 2D camera on a room change, in a real hidden GameWindow with real room files and the production CameraFollow:

* A new room's first follow puts the camera on the player at once (as HD-2D does), already in the first frame after
  the room loads: before, it stayed where the last room left it and glided over, with the player out of the picture
  for the first frames (up to 0.4 s in a wide room).
* A cutscene's camera_focus / camera_pan holds the camera where it put it until the cutscene ends (as HD-2D does),
  then the usual follow brings it back to the player.

Unit level (no window): tests/test_camera_follow_shake.py, tests/test_camera_room_change_unit.py."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Iterator

import pytest

from engine import optional_arcade
from tests._b01_arena import PIC, Arena, close_window, make_window

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="real hidden-window test is opt-in (set MESH_GL_SMOKE=1: the gpu lane)")]

DT = 1 / 60
VIEW_W = 320  # the window's width: the camera shows 160 px either side of its centre
WORLD = 3200


def _hero(x: float, **follow: float) -> dict[str, Any]:
    return {"id": "hero", "name": "Hero", "tag": "player", "x": x, "y": 100, "sprite": PIC,
            "behaviours": ["CameraFollow"], "behaviour_config": {"CameraFollow": {"lerp_factor": 5.0, **follow}}}


def _room(path: Path, *entities: dict[str, Any], settings: dict[str, Any] | None = None) -> Path:
    path.write_text(json.dumps({"name": path.stem, "schema_version": 1, "version": 1, "layers": [],
                                "settings": {"world_width": WORLD, "world_height": 400, **(settings or {})},
                                "entities": list(entities)}), encoding="utf-8")
    return path


@pytest.fixture()
def arena(tmp_path: Path) -> Iterator[Arena]:
    window = make_window()
    try:
        yield Arena(window, tmp_path)
    finally:
        close_window(window)


def _rooms(arena: Arena, **follow: float) -> tuple[Path, Path]:
    """Room A (the player far to the east) and room B (far to the west), each as wide as 10 views."""
    a = _room(arena.root / "a.json", _hero(3000, **follow))
    b = _room(arena.root / "b.json", _hero(100, **follow))
    arena.room = a
    return a, b


def _frame(arena: Arena, n: int = 1) -> None:
    for _ in range(n):
        arena.window.on_update(DT)


def _gap(arena: Arena) -> float:
    """How far (px) the camera's centre is from the player's."""
    return abs(arena.window.get_camera_center()[0] - arena.by_id("hero").center_x)


def _in_place(arena: Arena) -> None:
    """The camera is where it follows to for the player in room B (clamped to the room's west edge), the player in view."""
    assert arena.window.get_camera_center()[0] == pytest.approx(VIEW_W / 2), "the player is not in the picture"
    assert _gap(arena) < VIEW_W / 2


def _settled_in_a(arena: Arena) -> None:
    arena.enter()
    _frame(arena, 240)
    assert _gap(arena) < 1.0 and arena.window.get_camera_center()[0] > 2800  # the camera is where room A's player is


@pytest.mark.parametrize("route", ["request", "door"])
def test_a_door_puts_the_camera_on_the_player_in_the_first_frame(arena: Arena, route: str) -> None:
    _a, b = _rooms(arena)
    _settled_in_a(arena)
    if route == "request":
        arena.window.request_scene_change(str(b))
    else:  # (what SceneTransition does)
        arena.window.queue_scene_change(str(b), spawn_id=None)
    _frame(arena)  # the frame that loads room B: the picture drawn next
    assert arena.controller.current_scene_path.endswith("b.json")
    _in_place(arena)


def test_a_save_loaded_puts_the_camera_on_the_player_in_the_first_frame(arena: Arena) -> None:
    _a, b = _rooms(arena)
    arena.room = b
    arena.enter()
    _frame(arena, 5)
    arena.save()
    arena.room = _a
    _settled_in_a(arena)
    assert arena.manager.load_game("slot1")  # Continue: the load is queued, the next frame runs it
    _frame(arena)
    assert arena.by_id("hero").center_x == 100  # room B's hero, as saved
    _in_place(arena)


def test_a_new_rooms_follow_ignores_the_deadzone_and_max_speed(arena: Arena) -> None:
    _a, b = _rooms(arena, deadzone_px=40.0, max_speed=50.0)
    arena.enter()
    arena.window.camera.position = (3000.0, 200.0)  # (a camera far from room B's player: slow and deadzoned to arrive)
    arena.window.request_scene_change(str(b))
    _frame(arena)
    _in_place(arena)


def _far_camera_in_the_room_the_player_is_in(arena: Arena) -> Path:
    """Room B (the player at its west end), the camera left far east of them: the room one loads again from inside."""
    _a, b = _rooms(arena)
    arena.controller.load_scene(b.as_posix())  # (forward slashes: the room asked for again then equals the current one)
    _frame(arena, 5)
    arena.window.camera.position = (3000.0, 200.0)
    return b


def test_a_load_of_the_room_one_is_in_puts_the_camera_on_the_player(arena: Arena) -> None:
    """New Game from the start room, or any request for the room one stands in: not a hot reload."""
    b = _far_camera_in_the_room_the_player_is_in(arena)
    arena.window.request_scene_change(b.as_posix())
    _frame(arena)
    _in_place(arena)


def test_a_save_loaded_in_the_same_room_puts_the_camera_on_the_player(arena: Arena) -> None:
    b = _far_camera_in_the_room_the_player_is_in(arena)
    arena.save()
    arena.window.camera.position = (3000.0, 200.0)
    assert arena.manager.load_game("slot1")
    _frame(arena)
    assert arena.controller.current_scene_path is not None and Path(arena.controller.loaded_scene_file or b).exists()
    _in_place(arena)


def test_a_retry_after_game_over_puts_the_camera_on_the_player(arena: Arena) -> None:
    from engine.game_runtime import defeat

    _far_camera_in_the_room_the_player_is_in(arena)
    defeat.retry(arena.window)
    _frame(arena)
    _in_place(arena)


def test_a_respawn_in_the_room_the_player_fell_in_puts_the_camera_on_the_player(arena: Arena) -> None:
    from engine.game_runtime import defeat

    _far_camera_in_the_room_the_player_is_in(arena)
    arena.window.engine_config.defeat_mode = "respawn"
    assert defeat.player_defeated(arena.window)
    _frame(arena)
    _in_place(arena)


def test_a_game_that_places_the_camera_itself_before_the_first_picture_is_not_pulled(arena: Arena) -> None:
    """(What a game does on scene_loaded: the camera set after the room loaded and before it is first drawn.)"""
    _a, b = _rooms(arena)
    _settled_in_a(arena)
    arena.window.request_scene_change(str(b))
    real = arena.controller.settle_camera

    def after_the_game_moved_it(dt: float) -> None:
        arena.window.camera.position = (1500.0, 200.0)
        real(dt)

    arena.controller.settle_camera = after_the_game_moved_it
    _frame(arena)
    assert arena.window.get_camera_center() == pytest.approx((1500.0, 200.0))


def test_the_follow_inside_a_room_still_glides(arena: Arena) -> None:
    """A teleport within the room keeps today's behaviour: the camera glides, it does not cut."""
    _a, _b = _rooms(arena)
    _settled_in_a(arena)
    hero = arena.by_id("hero")
    hero.center_x -= 1000  # (a teleport)
    _frame(arena)
    assert 200 < _gap(arena) < 1000
    _frame(arena, 240)
    assert _gap(arena) < 1.0


@pytest.mark.parametrize("route", ["immediate", "queued", "disk"])
def test_a_hot_reload_keeps_the_camera_where_it_was(arena: Arena, route: str) -> None:
    _a, _b = _rooms(arena)
    _settled_in_a(arena)
    arena.by_id("hero").center_x -= 2000  # (the camera is on its way to them)
    _frame(arena, 3)
    before = arena.window.get_camera_center()
    assert 300 < _gap(arena) < 2000
    if route == "immediate":
        assert arena.controller.reload_scene()
    elif route == "disk":
        assert arena.window.reload_scene_from_disk()
    else:
        arena.window.request_scene_reload()
        _frame(arena)
    _frame(arena)
    assert abs(arena.window.get_camera_center()[0] - before[0]) < 400, "cut to the player"


def test_a_room_without_the_camera_follow_leaves_the_camera_to_the_game(arena: Arena) -> None:
    """The game's own camera on room entry wins: nothing in the engine moves it if the player has no CameraFollow."""
    _a, _b = _rooms(arena)
    _settled_in_a(arena)
    plain = {"id": "hero", "name": "Hero", "tag": "player", "x": 100, "y": 100, "sprite": PIC}
    c = _room(arena.root / "c.json", plain)
    arena.window.request_scene_change(str(c))
    _frame(arena)
    arena.window.camera.position = (777.0, 200.0)  # the game's own code
    _frame(arena, 30)
    assert arena.window.get_camera_center() == pytest.approx((777.0, 200.0))


# ---- a cutscene's camera steps in a 2D room ------------------------------------------------------------------------

ELDER = {"id": "elder", "name": "Elder", "x": 1500, "y": 100, "sprite": PIC}


def _cutscene_room(arena: Arena) -> Path:
    """The player and the Elder, 2000 px apart, the camera on the player."""
    room = _room(arena.root / "c.json", _hero(3000), ELDER)
    arena.room = room
    arena.enter()
    _frame(arena, 240)
    return room


def _play(arena: Arena, *steps: dict[str, Any], name: str = "scene") -> Any:
    cutscenes = arena.window.cutscene_controller
    cutscenes.register_cutscenes([{"id": name, "steps": list(steps)}])
    assert cutscenes.play_cutscene(name)
    return cutscenes


def _cam_x(arena: Arena) -> float:
    return arena.window.get_camera_center()[0]


def test_a_camera_focus_holds_until_the_cutscene_ends_then_glides_back(arena: Arena) -> None:
    _cutscene_room(arena)
    cutscenes = _play(arena, {"type": "camera_focus", "entity": "Elder"}, {"type": "wait", "duration": 1.0})
    _frame(arena, 30)
    assert cutscenes.is_running and _cam_x(arena) == pytest.approx(1500), "pulled back to the player"
    for _ in range(200):
        if not cutscenes.is_running:
            break
        assert _cam_x(arena) == pytest.approx(1500)
        _frame(arena)
    assert not cutscenes.is_running
    assert 1500 < _cam_x(arena) < 1700, "glides back, not cut"  # (the frame the cutscene ended: the follow's first step)
    _frame(arena, 300)
    assert _gap(arena) < 1.0


def test_a_camera_pan_holds_where_it_ended(arena: Arena) -> None:
    _cutscene_room(arena)
    cutscenes = _play(arena, {"type": "camera_pan", "x": 800, "y": 200, "duration": 0.5},
                      {"type": "wait", "duration": 1.0})
    _frame(arena, 45)  # (past the pan, into the wait)
    assert cutscenes.is_running and _cam_x(arena) == pytest.approx(800)
    _frame(arena, 20)
    assert _cam_x(arena) == pytest.approx(800)


def test_a_cutscene_that_is_stopped_or_replaced_gives_the_camera_back(arena: Arena) -> None:
    _cutscene_room(arena)
    cutscenes = _play(arena, {"type": "camera_focus", "entity": "Elder"}, {"type": "wait", "duration": 60.0})
    _frame(arena, 10)
    assert _cam_x(arena) == pytest.approx(1500)
    cutscenes.stop()  # (a defeat's)
    _frame(arena, 300)
    assert _gap(arena) < 1.0
    _play(arena, {"type": "camera_focus", "entity": "Elder"}, {"type": "wait", "duration": 60.0}, name="one")
    _frame(arena, 10)
    assert _cam_x(arena) == pytest.approx(1500)
    _play(arena, {"type": "wait", "duration": 60.0}, name="two")  # two in a row: the second has no camera step
    _frame(arena, 300)
    assert _gap(arena) < 1.0, "left stuck by the first"


def test_a_cutscene_cut_off_by_a_room_change_leaves_the_camera_on_the_player(arena: Arena) -> None:
    _cutscene_room(arena)
    other = _room(arena.root / "d.json", _hero(100))
    _play(arena, {"type": "camera_focus", "entity": "Elder"}, {"type": "wait", "duration": 60.0})
    _frame(arena, 10)
    arena.window.request_scene_change(str(other))
    _frame(arena)
    _in_place(arena)
    _frame(arena, 30)
    assert _cam_x(arena) == pytest.approx(VIEW_W / 2)


def test_a_save_made_in_a_cutscene_loads_with_the_camera_on_the_player(arena: Arena) -> None:
    _cutscene_room(arena)
    _play(arena, {"type": "camera_focus", "entity": "Elder"}, {"type": "wait", "duration": 60.0})
    _frame(arena, 10)
    assert _cam_x(arena) == pytest.approx(1500)
    arena.save()
    arena.window.cutscene_controller.stop()
    arena.enter()
    _frame(arena, 5)
    assert arena.manager.load_game("slot1")
    _frame(arena)  # (the room loads, the cutscene plays on from its saved step: the wait)
    assert arena.window.cutscene_controller.is_running
    assert _gap(arena) < 1.0, "the camera is stuck where the cutscene had it"


def test_a_held_camera_stays_inside_the_room(arena: Arena) -> None:
    room = _room(arena.root / "c.json", _hero(100), {**ELDER, "x": 20, "y": 30})
    arena.room = room
    arena.enter()
    _frame(arena, 60)
    cutscenes = _play(arena, {"type": "camera_focus", "entity": "Elder"}, {"type": "wait", "duration": 1.0})
    _frame(arena, 10)
    assert cutscenes.is_running
    assert arena.window.get_camera_center() == pytest.approx((VIEW_W / 2, 100.0)), "shows the void outside the room"


def test_a_held_camera_in_a_room_smaller_than_the_view_stays_centred(arena: Arena) -> None:
    small = {"world_width": 160, "world_height": 120}
    room = _room(arena.root / "c.json", {**_hero(100), "y": 60}, {**ELDER, "x": 10, "y": 10}, settings=small)
    arena.room = room
    arena.enter()
    _frame(arena, 60)
    _play(arena, {"type": "camera_focus", "entity": "Elder"}, {"type": "wait", "duration": 1.0})
    _frame(arena, 10)
    assert arena.window.get_camera_center() == pytest.approx((80.0, 60.0))


@pytest.mark.parametrize("way", ["door", "retry", "save"])
def test_a_pan_still_running_at_a_room_change_does_not_hold_the_new_room(arena: Arena, way: str) -> None:
    from engine.game_runtime import defeat

    room = _cutscene_room(arena)
    other = _room(arena.root / "d.json", _hero(100))
    if way == "retry":  # (the room one is in again: forward slashes, so it equals the current one)
        arena.controller.load_scene(room.as_posix())
        _frame(arena, 240)
    if way == "save":
        arena.save()
    cutscenes = _play(arena, {"type": "camera_pan", "x": 800, "y": 200, "duration": 1.0},
                      {"type": "wait", "duration": 5.0})
    _frame(arena, 20)
    assert cutscenes.is_running and _cam_x(arena) < 3000
    if way == "door":
        arena.window.queue_scene_change(str(other), spawn_id=None)
    elif way == "retry":
        defeat.retry(arena.window)
    else:
        assert arena.manager.load_game("slot1")
    _frame(arena)
    assert cutscenes.is_running or way == "retry"
    for _ in range(150):  # (the pan runs out, as on trunk, then the wait goes on: the camera is the player's again)
        assert arena.window.camera_controller.hold is None, "the pan holds the new room"
        _frame(arena)
    assert cutscenes.is_running
    assert _gap(arena) < VIEW_W / 2 - 16, "the player is out of the picture"


def test_a_door_with_no_fade_in_settles_the_camera_before_the_picture(arena: Arena) -> None:
    _a, b = _rooms(arena)
    config = arena.window.engine_config
    config.scene_fade_enabled, config.scene_fade_out_s, config.scene_fade_in_s = True, 0.05, 0.0
    _settled_in_a(arena)
    arena.window.queue_scene_change(str(b), spawn_id=None)
    for _ in range(60):
        _frame(arena)
        if arena.controller.current_scene_path.endswith("b.json"):
            break
    assert arena.controller.current_scene_path.endswith("b.json")
    _in_place(arena)


def test_a_frozen_follower_is_not_run_by_the_settle(arena: Arena) -> None:
    _a, _b = _rooms(arena)
    _settled_in_a(arena)
    arena.by_id("hero").frozen = True
    arena.by_id("hero").center_x -= 2000  # (a follow that ran would move the camera towards them)
    arena.window.camera_controller.arrival_at = arena.window.get_camera_center()
    before = arena.window.get_camera_center()
    arena.controller.settle_camera(DT)
    assert arena.window.get_camera_center() == before
