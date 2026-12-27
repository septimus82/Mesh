"""A new game session drops what the last one had started or asked for (TD4 X-d follow-up): a monster battle, and a
room change that hadn't run yet. Before, a play-test stopped in a battle left the next one in it, with no screen and no
way to start another; and a door taken in the frame Stop or New Game came took the new game to that door's room.
And an older save's position is used once, in the room it was loaded for.

Real hidden windows, GL-gated (MESH_GL_SMOKE=1, the gpu lane), as tests/test_session_reset_studio_real_window.py."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

import pytest

import engine.game_state_controller as gsc
from engine import optional_arcade
from engine.monster.battle_audio import BATTLE_MUSIC_PATH
from tests.test_new_game_events_real_window import START
from tests.test_new_game_events_real_window import window as window  # (a pytest fixture)
from tests.test_session_reset_studio_real_window import studio as studio  # (a pytest fixture)

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens real hidden windows: the gpu lane runs this on MESH_GL_SMOKE=1"),
              pytest.mark.filterwarnings("ignore:UIInputText is now a UIStyledWidget:DeprecationWarning")]

SECOND = START.replace("start.json", "second.json")
ROOM_MUSIC = "assets/music/forest_theme.wav"
REPO = Path(__file__).resolve().parents[1]


def _second_room() -> str:
    Path(SECOND).write_text(Path(START).read_text(encoding="utf-8"), encoding="utf-8")
    return SECOND


def _frames(window: Any, count: int = 4) -> None:
    for _ in range(count):
        window.on_update(1 / 60)


def _room(window: Any) -> str:
    return str(window.scene_controller.current_scene_path).replace("\\", "/")


def _room_music(window: Any) -> None:
    """The room's track plays, on the test run's silent driver. (A blank project has no music: it gets Mesh's two.)"""
    from pyglet.media import get_audio_driver

    assert type(get_audio_driver()).__name__ == "SilentDriver"
    Path("assets/music").mkdir(parents=True, exist_ok=True)
    for track in (ROOM_MUSIC, BATTLE_MUSIC_PATH):
        shutil.copyfile(REPO / track, track)
    window.audio.play_music(ROOM_MUSIC)
    assert window.audio.music_path == ROOM_MUSIC


def _battle(window: Any) -> list[str]:
    """A battle starts, over the room's track. Returns the battle events from now on."""
    _room_music(window)
    window.engine_config._mesh_launch_mode = "play"  # (a developer launch: the debug battle is allowed)
    window.start_debug_monster_battle()
    assert window.monster_battle_mode.active and window.monster_battle_mode_active
    assert window.audio.music_path == BATTLE_MUSIC_PATH
    events: list[str] = []
    window.event_bus.subscribe("monster_battle_ended", lambda event: events.append(event.type))
    return events


def _assert_abandoned(window: Any, events: list[str]) -> None:
    assert not window.monster_battle_mode.active and not window.monster_battle_mode_active
    assert [key for key in window.game_state_controller.state.values if "battle" in key] == []  # (no result)
    assert events == [] and "monster_battle_ended" not in [event.type for event in window._mesh_event_queue]


def test_a_play_test_stopped_in_a_monster_battle_leaves_none_for_the_next(studio: Any) -> None:
    window = studio.window
    studio.play()
    _frames(window)
    events = _battle(window)
    studio.stop()
    _assert_abandoned(window, events)
    assert window.paused and window.audio.music_path is None  # (the editor is silent)
    _frames(window)
    assert window.audio.music_path is None
    studio.play()
    _frames(window)
    _assert_abandoned(window, events)
    assert not window.paused and window.audio.music_path is None
    window.start_debug_monster_battle()
    assert window.monster_battle_mode.active
    studio.stop()


@pytest.mark.parametrize("in_battle", [False, True])
def test_a_new_game_has_the_same_music_whether_or_not_it_began_in_a_battle(window: Any, in_battle: bool) -> None:
    """Its start room sets no music, so the track of the room left plays on; never the battle's."""
    from engine.game_runtime.scene_flow import new_game

    events: list[str] = []
    if in_battle:
        events = _battle(window)
    else:
        _room_music(window)
    assert new_game(window).started
    _assert_abandoned(window, events)
    _frames(window)
    _assert_abandoned(window, events)
    assert window.audio.music_path == ROOM_MUSIC and not window.paused


def test_a_door_taken_as_stop_came_doesnt_open_in_the_next_play_test(studio: Any) -> None:
    window = studio.window
    studio.play()
    _frames(window)
    window.queue_scene_change(_second_room())
    studio.stop()
    studio.play()
    _frames(window)
    assert _room(window).endswith(START)
    studio.stop()


def test_a_door_taken_as_new_game_came_doesnt_open_in_the_new_game(window: Any) -> None:
    from engine.game_runtime.scene_flow import new_game

    window.queue_scene_change(_second_room())
    assert new_game(window).started
    _frames(window)
    assert _room(window).endswith(START)


def test_a_reset_forgets_every_change_asked_for_and_what_it_was_to_bring(window: Any) -> None:
    scene = window.scene_controller
    scene._pending_scene_path, scene._pending_scene_change = START, {"scene_path": START, "spawn_id": None}
    scene._carry_player_hp, scene._pending_saved_entities = True, object()  # (a door's HP; a loaded slot's objects)
    gsc.reset_session(window)
    assert (scene._pending_scene_path, scene._pending_scene_change, scene._pending_saved_entities) == (None, None, None)
    assert scene._carry_player_hp is False


def test_an_older_saves_position_is_used_once_and_not_in_the_next_rooms(window: Any) -> None:
    from engine.savegame import SaveGameV1, apply_savegame_to_window

    def player() -> tuple[float, float]:
        sprite = window.scene_controller._find_player_sprite()
        return sprite.center_x, sprite.center_y

    authored = player()  # (both rooms put the player at the same spot)
    apply_savegame_to_window(window, SaveGameV1(scene_path=_second_room(), player_x=140.0, player_y=150.0, flags={}))
    _frames(window)
    assert _room(window).endswith(SECOND) and player() == (140.0, 150.0)
    for room in (START, SECOND):
        window.queue_scene_change(room)
        _frames(window)
        assert _room(window).endswith(room) and player() == authored


def _at(window: Any) -> tuple[float, float]:
    sprite = window.scene_controller._find_player_sprite()
    return sprite.center_x, sprite.center_y


def _older_save(window: Any, room: str) -> None:
    from engine.savegame import SaveGameV1, apply_savegame_to_window

    apply_savegame_to_window(window, SaveGameV1(scene_path=room, player_x=140.0, player_y=150.0, flags={}))


@pytest.mark.parametrize("fade", [False, True])
def test_an_older_save_of_the_room_the_player_is_in_puts_them_where_it_was_made(window: Any, fade: bool) -> None:
    window.engine_config.scene_fade_enabled = fade
    before = window.scene_controller._find_player_sprite()
    _older_save(window, window.scene_controller.current_scene_path)
    _frames(window, 60)
    assert window.scene_controller._find_player_sprite() is not before  # (the room was built again)
    assert _at(window) == (140.0, 150.0)


@pytest.mark.parametrize("fade", [False, True])
def test_an_older_save_overtaken_by_another_room_change_moves_nobody_there(window: Any, fade: bool) -> None:
    window.engine_config.scene_fade_enabled = fade
    authored, second = _at(window), _second_room()
    _older_save(window, second)
    window.request_scene_change(START)
    _frames(window, 60)
    assert _room(window).endswith(START) and _at(window) == authored
    window.queue_scene_change(second)  # (nor does it wait for the room it was for)
    _frames(window, 60)
    assert _room(window).endswith(SECOND) and _at(window) == authored


def test_an_older_save_whose_room_was_refused_moves_nobody_later(window: Any) -> None:
    """The room file broke since: the room that is running runs on, the player where the save was made (as before)."""
    authored, good = _at(window), Path(START).read_text(encoding="utf-8")
    _older_save(window, window.scene_controller.current_scene_path)
    Path(START).write_text("{", encoding="utf-8")
    _frames(window)
    assert _at(window) == (140.0, 150.0)
    Path(START).write_text(good, encoding="utf-8")
    window.queue_scene_change(START)
    _frames(window)
    assert _at(window) == authored


def test_a_refused_reload_of_this_room_keeps_an_older_save_that_is_on_its_way_behind_a_fade(window: Any) -> None:
    window.engine_config.scene_fade_enabled = True
    _older_save(window, _second_room())
    _frames(window, 2)
    Path(START).write_text("{", encoding="utf-8")
    window.scene_controller.request_scene_reload()
    _frames(window, 60)
    assert _room(window).endswith(SECOND) and _at(window) == (140.0, 150.0)


def test_a_start_spawn_the_start_room_doesnt_have_isnt_another_rooms(window: Any) -> None:
    """The room left the wish for a spot it doesn't have to the next one: a room with one of that name took the player there."""
    from engine.game_runtime.scene_flow import new_game

    authored, second = _at(window), _second_room()
    room = json.loads(Path(second).read_text(encoding="utf-8"))
    room["entities"].append({"id": "gate", "name": "Gate", "tag": "spawn_point", "spawn_id": "gate", "x": 200, "y": 220})
    Path(second).write_text(json.dumps(room), encoding="utf-8")
    window.world_controller._start_spawn = "gate"
    assert new_game(window).started
    _frames(window)
    assert _room(window).endswith(START) and _at(window) == authored and window.get_next_spawn_point() is None
    window.request_scene_change(second)
    _frames(window)
    assert _room(window).endswith(SECOND) and _at(window) == authored


def test_a_spot_asked_for_waits_through_a_room_without_a_player(window: Any) -> None:
    """A cutscene's room, say, between a door and the room that has the door's spot."""
    second = _second_room()
    room = json.loads(Path(second).read_text(encoding="utf-8"))
    between = START.replace("start.json", "between.json")
    Path(between).write_text(json.dumps({**room, "entities": []}), encoding="utf-8")
    room["entities"].append({"id": "gate", "name": "Gate", "tag": "spawn_point", "spawn_id": "gate", "x": 200, "y": 220})
    Path(second).write_text(json.dumps(room), encoding="utf-8")
    window.set_next_spawn_point("gate")
    window.request_scene_change(between)
    _frames(window)
    assert _room(window).endswith("between.json") and window.get_next_spawn_point() == "gate"
    window.request_scene_change(second)
    _frames(window)
    assert _at(window) == (200.0, 220.0) and window.get_next_spawn_point() is None


@pytest.mark.parametrize("older", [False, True], ids=["slot", "older save"])
def test_a_save_from_before_the_win_says_it_again_when_the_boss_falls_again(window: Any, older: bool) -> None:
    from engine.ui_overlays.hud import maybe_enqueue_boss_defeat_toast

    boss, room = {"id": "king", "name": "Slime King", "tags": ["boss"]}, window.scene_controller.current_scene_path
    assert window.save_manager.save_game("slot_1") is True
    assert maybe_enqueue_boss_defeat_toast(window, boss, room)
    window.scene_controller.request_scene_reload()  # (the same game: once is enough)
    _frames(window)
    assert not maybe_enqueue_boss_defeat_toast(window, boss, room)
    if older:
        _older_save(window, room)
    else:
        assert window.save_manager.load_game("slot_1") is True
    _frames(window)
    assert maybe_enqueue_boss_defeat_toast(window, boss, room)


def test_an_older_save_that_names_its_room_by_the_worlds_key_still_places_the_player(window: Any) -> None:
    key = window.world_controller.get_start_scene_key()
    assert key != window.world_controller.get_scene_path(key)
    _older_save(window, key)
    _frames(window)
    assert _at(window) == (140.0, 150.0)


def test_a_new_game_begins_without_the_last_ones_banner_or_camera_shake(window: Any) -> None:
    from engine.game_runtime.scene_flow import new_game

    window.demo_complete_overlay.show()
    window.start_camera_shake(duration=5.0, amplitude=10.0)
    window.camera_controller.add_camera_trauma(1.0)
    _frames(window)
    state = window.camera_controller.shake_state
    assert window.demo_complete_overlay.visible and state.trauma > 0.0 and (state.offset_x, state.offset_y) != (0.0, 0.0)
    assert new_game(window).started
    assert not window.demo_complete_overlay.visible
    _frames(window)
    assert (state.trauma, state.duration, state.offset_x, state.offset_y) == (0.0, 0.0, 0.0, 0.0)


def test_a_new_game_begins_without_the_last_ones_particles_or_zoom(window: Any) -> None:
    from engine.game_runtime.scene_flow import new_game
    from engine.particles import ParticleData

    camera = window.camera_controller
    camera.configure_from_scene({"camera": {"zoom": {"initial": 2.0}}})  # (a room of the last game)
    window.particle_manager.system.spawn([ParticleData(x=1.0, y=1.0, vx=0.0, vy=0.0, life=600.0)])
    _frames(window, 1)
    assert window.particle_manager.system.particles and camera.zoom_state.current > 1.5
    assert new_game(window).started
    _frames(window, 1)
    assert not window.particle_manager.system.particles
    assert (camera.zoom_state.current, camera.zoom_state.target) == (1.0, 1.0)


def test_new_game_starts_where_the_game_starts_the_worlds_start_spawn_included(window: Any) -> None:
    """#812: the menus' New Game took the world's room, but neither its spawn nor its name for the room."""
    from engine.game_runtime.scene_flow import new_game, start_game

    room = json.loads(Path(START).read_text(encoding="utf-8"))
    room["entities"].append({"id": "gate", "name": "Gate", "tag": "spawn_point", "spawn_id": "gate", "x": 200, "y": 220})
    Path(START).write_text(json.dumps(room), encoding="utf-8")
    world, state = window.world_controller, window.game_state_controller
    world._start_spawn = "gate"
    named = {"world_id": world.id, "world_scene_key": world.get_start_scene_key()}
    window.on_update(1 / 60)
    for begin in (lambda: start_game(window, window.engine_config), lambda: new_game(window)):
        state.replace_state({})
        window.scene_controller._find_player_sprite().center_x = 64.0
        begin()
        _frames(window)
        assert _room(window).endswith(START) and _at(window) == (200.0, 220.0)
        assert {name: state.get_var(name) for name in named} == named
