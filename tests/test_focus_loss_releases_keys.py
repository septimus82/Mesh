"""#855: a game window that loses focus (Alt+Tab) lets go of every key and action. The key-ups that follow go to
another window, so without this the player kept walking. A key that is still physically down when focus returns sends
no new press: it stays up. Nothing pauses; a gamepad is read afresh every frame and the game holds no mouse button."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator

import pytest

import engine.optional_arcade as optional_arcade
from engine.game import GameWindow
from engine.game_runtime import input_dispatch
from engine.input_controller import InputController
from tests._typing import as_any
from tests.test_session_reset_studio_real_window import studio as studio  # (a pytest fixture)

KEY = optional_arcade.arcade.key
real_window = pytest.mark.skipif(
    os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
    reason="real-GPU window test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)")


@pytest.mark.fast
def test_losing_focus_lets_go_of_every_held_key_and_action() -> None:
    window = SimpleNamespace(engine_config=SimpleNamespace(debug_mode=False))
    controller = InputController(as_any(window))
    window.input_controller = controller
    manager = controller.manager
    manager.bind("attack", KEY.SPACE)
    for key in (KEY.D, KEY.SPACE):
        manager.press(key)
        controller._keys.add(key)
    assert manager.is_action_down("move_right") and manager.is_action_down("attack")

    GameWindow.on_deactivate(as_any(window))  # the method the window's focus event reaches

    assert manager.get_keys_down() == set() and controller._keys == set()
    assert not manager.is_action_down("move_right") and not manager.is_action_down("attack")
    # The key is still physically down when focus returns and sends no press: it stays up. Its release is harmless.
    input_dispatch.on_key_release(as_any(window), KEY.D, 0)
    assert not manager.is_key_down(KEY.D)
    manager.press(KEY.D)  # a fresh press holds again
    assert manager.is_action_down("move_right")


@pytest.fixture()
def village(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Any]:
    from engine.config import load_config
    from engine.game_runtime.scene_flow import start_game
    from engine.project_scaffold import create_project
    from tests._game_window_live import dispose_game_window

    root = tmp_path / "game"
    create_project(root, "Game", template_id="adventure")
    monkeypatch.chdir(root)
    monkeypatch.delenv("MESH_REPO_ROOT", raising=False)
    config = load_config("config.json")
    config.vsync = False
    window = GameWindow(width=640, height=360, title="Village", vsync=False, config=config)
    try:
        window._allow_dispatch_event = True
        start_game(window, config)
        window.switch_to()
        window.on_update(1 / 60)
        yield window
    finally:
        dispose_game_window(window)


@pytest.mark.integration
@real_window
@pytest.mark.parametrize("menu", [False, True], ids=["walking", "pause menu open"])
def test_a_real_window_that_loses_focus_stops_the_player(village: Any, menu: bool) -> None:
    window = village
    if getattr(window, "main_menu_overlay", None) is not None and window.main_menu_overlay.visible:
        window.main_menu_overlay.close()
    window.dispatch_event("on_key_press", KEY.D, 0)
    assert window.input_controller.manager.is_action_down("move_right")
    if menu:  # (the key stays held while the menu opens over it)
        window.dispatch_event("on_key_press", KEY.ESCAPE, 0)
        window.dispatch_event("on_key_release", KEY.ESCAPE, 0)
        assert window.pause_menu.visible is True

    window.dispatch_event("on_deactivate")

    assert not window.input_controller.manager.is_action_down("move_right") and window.input_controller.manager.get_keys_down() == set()
    assert window.pause_menu.visible is menu  # (nothing pauses or closes by itself)
    player = window.player
    at = (player.center_x, player.center_y)
    for _ in range(10):
        window.switch_to()
        window.on_update(1 / 60)
    assert (player.center_x, player.center_y) == at


@pytest.mark.integration
@real_window
def test_a_person_clicking_away_leaves_an_ais_tap_done(studio: Any) -> None:
    """What a tap does, it does as the key goes down: letting go a frame early changes nothing."""
    studio.play()
    studio.ai.gameplay_control = True
    started = studio.ai.debug_act({"action": "interact"})
    studio.window.dispatch_event("on_update", 1 / 60)
    assert studio.window.input_controller.manager.get_keys_down()
    studio.window.dispatch_event("on_deactivate")
    for _ in range(8):
        studio.window.dispatch_event("on_update", 1 / 60)
    assert studio.ai.debug_act_status(started["action_id"])["status"] == "done"
    studio.stop()


@pytest.mark.integration
@real_window
@pytest.mark.parametrize("still_held", [True, False], ids=["while it moves", "once its key is up"])
def test_a_person_clicking_away_ends_an_ais_move_and_it_is_told(studio: Any, still_held: bool) -> None:
    """Found in #1058's review: the move was cut short and reported as done."""
    window = studio.window
    studio.play()
    studio.ai.gameplay_control = True
    started = studio.ai.debug_act({"action": "move", "direction": "right", "frames": 60 if still_held else 5})
    for _ in range(6):
        window.dispatch_event("on_update", 1 / 60)  # (Studio's, then the game's)
    assert bool(window.input_controller.manager.get_keys_down()) is still_held
    window.dispatch_event("on_deactivate")
    for _ in range(6):
        window.dispatch_event("on_update", 1 / 60)
    result = studio.ai.debug_act_status(started["action_id"])
    if still_held:
        assert (result["ok"], result["status"], result["frames"]) == (False, "cancelled", 6)
        assert "lost focus" in result["message"] and "6 of its 60 frames" in result["message"]
    else:
        assert (result["ok"], result["status"]) == (True, "done")
    assert window.input_controller.manager.get_keys_down() == set()
    studio.stop()
