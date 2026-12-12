"""TD2-S8 (B-02, owner decisions 2026-12-09): one key press does one thing, through layer 1 (input_dispatch) and the
key router together. F3 is the read-only debug HUD, Shift+F3 debug mode, Ctrl+F3 palette mode in the editor; plain F12
starts the debug battle and Ctrl+F12 locks the selection; Ctrl+F7 quickloads the last save, never the trainer battle;
Ctrl+Shift+F9 toggles render batching (a debug developer launch only), and plain F9 no longer does it as well."""

from __future__ import annotations

import types
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

import engine.optional_arcade as optional_arcade
from engine.config import load_config
from engine.game_runtime import input_dispatch
from engine.input_controller import InputController
from engine.input_runtime import capture_key_router_handlers_global as global_handlers
from tests._typing import as_any

pytestmark = pytest.mark.fast

KEY = optional_arcade.arcade.key


def _window(*, dev: bool = True, debug_mode: bool = True, show_debug: bool = False,
            editor_active: bool = False) -> Any:
    window = types.SimpleNamespace()
    window.engine_config = load_config("config.json")
    window.engine_config.debug_mode = debug_mode
    if dev:
        setattr(window.engine_config, "_mesh_launch_mode", "play")  # (a developer launch, mesh play: S1 D4)
    window.show_debug = show_debug
    window.game_over = False
    window.console_controller = types.SimpleNamespace(active=False, process_key=lambda _k, _m: False)
    window.editor_controller = types.SimpleNamespace(active=editor_active, handle_input=lambda _k, _m: False)
    window.ui_controller = types.SimpleNamespace(on_key_press=lambda _key, _mods: False, input_blocked=False)
    window.input_controller = InputController(as_any(window))
    window.console_log = MagicMock()
    window.save_manager = MagicMock()
    window.render_batching_enabled = window.render_culling_enabled = window.tilemap_batching_enabled = True
    window.start_debug_monster_battle = MagicMock(return_value=True)
    window.start_debug_trainer_monster_battle = MagicMock(return_value=True)
    return window


def _press(window: Any, key: int, mods: int = 0) -> None:
    input_dispatch.on_key_press(as_any(window), key, mods)


def _batching(window: Any) -> tuple[bool, bool, bool]:
    return window.render_batching_enabled, window.render_culling_enabled, window.tilemap_batching_enabled


def test_f3_toggles_only_the_hud_and_shift_f3_only_debug_mode() -> None:
    window = _window(debug_mode=False, show_debug=True)  # (debug_on_start: debug mode on, the HUD off)
    _press(window, KEY.F3)
    assert (window.engine_config.debug_mode, window.show_debug) == (True, True)
    _press(window, KEY.F3, KEY.MOD_SHIFT)
    assert (window.engine_config.debug_mode, window.show_debug) == (True, False)
    _press(window, KEY.F3, KEY.MOD_CTRL)  # (palette mode, an editor key: nothing outside the editor)
    assert (window.engine_config.debug_mode, window.show_debug) == (True, False)


def test_ctrl_f3_in_the_editor_toggles_only_palette_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    window = _window(debug_mode=False, show_debug=True, editor_active=True)
    palette = MagicMock(return_value=True)
    monkeypatch.setattr(global_handlers, "_handle_palette_toggle", palette)
    _press(window, KEY.F3)
    palette.assert_not_called()
    assert window.engine_config.debug_mode is True
    _press(window, KEY.F3, KEY.MOD_CTRL)
    palette.assert_called_once()
    assert (window.engine_config.debug_mode, window.show_debug) == (True, True)


def test_plain_f12_starts_the_debug_battle_and_ctrl_f12_locks_the_selection(monkeypatch: pytest.MonkeyPatch) -> None:
    window = _window(show_debug=True)
    lock = MagicMock(return_value=True)
    monkeypatch.setattr(global_handlers, "_handle_toggle_selection_lock", lock)
    _press(window, KEY.F12, KEY.MOD_CTRL)
    lock.assert_called_once()
    window.start_debug_monster_battle.assert_not_called()
    _press(window, KEY.F12)
    window.start_debug_monster_battle.assert_called_once_with()
    lock.assert_called_once()


def test_ctrl_f7_quickloads_the_last_save_instead_of_the_trainer_battle() -> None:
    window = _window()
    with patch("engine.actions.dispatch_action", return_value=True) as dispatch:
        _press(window, KEY.F7, KEY.MOD_CTRL)
    dispatch.assert_called_once_with(window, "quickload_last_save")
    window.start_debug_trainer_monster_battle.assert_not_called()
    _press(window, KEY.F7)
    window.start_debug_trainer_monster_battle.assert_called_once_with()


def test_ctrl_shift_f9_toggles_batching_and_plain_f9_does_not() -> None:
    window = _window()
    _press(window, KEY.F9)
    assert _batching(window) == (True, True, True)
    window.save_manager.load_game.assert_called_once()  # (plain F9 is still the quick load, and only that)
    _press(window, KEY.F9, KEY.MOD_CTRL | KEY.MOD_SHIFT)
    assert _batching(window) == (False, False, False)
    window.save_manager.load_game.assert_called_once()


@pytest.mark.parametrize("dev,debug_mode", [(False, True), (True, False)], ids=["game launch", "HUD off"])
def test_ctrl_shift_f9_changes_nothing_outside_a_debug_dev_launch(dev: bool, debug_mode: bool) -> None:
    window = _window(dev=dev, debug_mode=debug_mode)
    _press(window, KEY.F9, KEY.MOD_CTRL | KEY.MOD_SHIFT)
    assert _batching(window) == (True, True, True)


# TD2-S6 (D2 Q4; S8-DEF-1): the save/load bindings (layer 3, the input bindings, after the frame's update) ignore a
# press with a modifier held, in every launch. Before, Shift/Ctrl/Alt+F10 ran quickload_last_save there, and
# modifier+F9 the quick load, on top of what the router did with the press.
_LAUNCHES = {
    "game launch": {"dev": False, "debug_mode": False},
    "game launch, debug_mode set": {"dev": False, "debug_mode": True},
    "developer launch": {"dev": True, "debug_mode": True},
    "legacy editor launch": {"dev": True, "debug_mode": True, "mode": "editor"},
    "legacy editor open": {"dev": True, "debug_mode": True, "mode": "editor", "editor_active": True},
}
_SAVE_AND_LOAD = {"quick_save", "quick_load", "quickload_last_save", "save_game"}


def _launch(name: str) -> Any:
    spec = dict(_LAUNCHES[name])
    mode = spec.pop("mode", None)
    window = _window(**spec)
    if mode is not None:
        setattr(window.engine_config, "_mesh_launch_mode", mode)
    return window


def _press_and_update(window: Any, key: int, mods: int = 0) -> list[str]:
    """One press through every key system (layer 1, the router, the input bindings), the frame's update, the release
    and the next update: every action it ran, by either dispatch path."""
    ran: list[str] = []
    record = lambda _w, action: ran.append(str(action)) or True  # noqa: E731
    with patch("engine.actions.dispatch_action", side_effect=record), \
            patch("engine.input_controller.dispatch_action", side_effect=record):
        _press(window, key, mods)
        window.input_controller.update(1 / 60)
        window.input_controller.on_key_release(key, mods)
        window.input_controller.update(1 / 60)
    return ran


_MODS = {"Shift": KEY.MOD_SHIFT, "Ctrl": KEY.MOD_CTRL, "Alt": KEY.MOD_ALT, "Ctrl+Shift": KEY.MOD_CTRL | KEY.MOD_SHIFT}


@pytest.mark.parametrize("launch", list(_LAUNCHES))
@pytest.mark.parametrize("key", ["F9", "F10"])
@pytest.mark.parametrize("mod", list(_MODS))
def test_modifier_f9_and_f10_load_nothing_in_any_launch(launch: str, key: str, mod: str) -> None:
    window = _launch(launch)
    ran = _press_and_update(window, getattr(KEY, key), _MODS[mod])
    assert _SAVE_AND_LOAD.isdisjoint(ran), ran
    window.save_manager.load_game.assert_not_called()
    window.save_manager.save_game.assert_not_called()


@pytest.mark.parametrize("launch", list(_LAUNCHES))
def test_ctrl_f7_loads_the_last_save_once_in_every_launch(launch: str) -> None:
    window = _launch(launch)
    ran = _press_and_update(window, KEY.F7, KEY.MOD_CTRL)
    assert ran == ["quickload_last_save"]
    window.start_debug_trainer_monster_battle.assert_not_called()


@pytest.mark.parametrize("launch", list(_LAUNCHES))
def test_ctrl_shift_f9_toggles_batching_only_in_a_debug_dev_launch_and_never_loads(launch: str) -> None:
    window = _launch(launch)
    ran = _press_and_update(window, KEY.F9, KEY.MOD_CTRL | KEY.MOD_SHIFT)
    toggled = _LAUNCHES[launch]["dev"] and _LAUNCHES[launch]["debug_mode"]
    assert _batching(window) == ((False, False, False) if toggled else (True, True, True))
    assert _SAVE_AND_LOAD.isdisjoint(ran), ran
    window.save_manager.load_game.assert_not_called()


@pytest.mark.parametrize("launch", list(_LAUNCHES))
def test_plain_f9_and_f10_still_load_once(launch: str) -> None:
    window = _launch(launch)
    _press_and_update(window, KEY.F9)
    window.save_manager.load_game.assert_called_once_with("quicksave")
    assert _press_and_update(window, KEY.F10).count("quickload_last_save") == 1
