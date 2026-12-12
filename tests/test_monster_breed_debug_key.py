"""TD2-S8 (owner, F10): the debug breeding shortcut is gone. Layer 1 no longer takes F10, even in a debug developer
launch: a plain F10 goes on to the key router (the scene inspector) and the input bindings, as in any other launch."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

import engine.optional_arcade as optional_arcade
from engine.config import load_config
from engine.game_runtime import input_dispatch
from tests._typing import as_any
from tests.test_monster_companion_battle import _window

pytestmark = pytest.mark.fast


def test_f10_goes_on_past_layer_one_in_a_debug_developer_launch() -> None:
    window = _window()
    window.engine_config = load_config("config.json")
    window.engine_config.debug_mode = True
    setattr(window.engine_config, "_mesh_launch_mode", "play")  # (a developer launch, mesh play: S1 D4)
    window.input_controller.on_key_press = MagicMock()

    input_dispatch.on_key_press(as_any(window), optional_arcade.arcade.key.F10, 0)

    window.input_controller.on_key_press.assert_called_once_with(optional_arcade.arcade.key.F10, 0)


def test_the_window_has_no_debug_breeding_action() -> None:
    from engine.game import GameWindow

    assert not hasattr(GameWindow, "debug_breed_first_party_pair")
