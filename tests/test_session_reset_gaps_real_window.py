"""A new game session drops what the last one had started or asked for (TD4 X-d follow-up): a monster battle, and a
room change that hadn't run yet. Before, a play-test stopped in a battle left the next one in it, with no screen and no
way to start another; and a door taken in the frame Stop or New Game came took the new game to that door's room.
And an older save's position is used once, in the room it was loaded for.

Real hidden windows, GL-gated (MESH_GL_SMOKE=1, the gpu lane), as tests/test_session_reset_studio_real_window.py."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

import engine.game_state_controller as gsc
from engine import optional_arcade
from tests.test_new_game_events_real_window import START
from tests.test_new_game_events_real_window import window as window  # (a pytest fixture)
from tests.test_session_reset_studio_real_window import studio as studio  # (a pytest fixture)

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens real hidden windows: the gpu lane runs this on MESH_GL_SMOKE=1"),
              pytest.mark.filterwarnings("ignore:UIInputText is now a UIStyledWidget:DeprecationWarning")]

SECOND = START.replace("start.json", "second.json")


def _second_room() -> str:
    Path(SECOND).write_text(Path(START).read_text(encoding="utf-8"), encoding="utf-8")
    return SECOND


def _frames(window: Any, count: int = 4) -> None:
    for _ in range(count):
        window.on_update(1 / 60)


def _room(window: Any) -> str:
    return str(window.scene_controller.current_scene_path).replace("\\", "/")


def test_a_play_test_stopped_in_a_monster_battle_leaves_none_for_the_next(studio: Any) -> None:
    window = studio.window
    window.engine_config._mesh_launch_mode = "play"  # (a developer launch: the debug battle is allowed)
    studio.play()
    _frames(window)
    window.start_debug_monster_battle()
    assert window.monster_battle_mode.active and window.monster_battle_mode_active
    studio.stop()
    assert not window.monster_battle_mode.active and not window.monster_battle_mode_active and window.paused
    studio.play()
    _frames(window)
    assert not window.monster_battle_mode.active and not window.paused
    values = window.game_state_controller.state.values
    assert [key for key in values if "battle" in key] == []  # (abandoned: no result in the new game)
    window.start_debug_monster_battle()
    assert window.monster_battle_mode.active
    studio.stop()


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
