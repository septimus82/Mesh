"""Grave and Insert open the console through layer 1 (input_dispatch) only, and Esc opens the settings through no router
route: the router's own Grave, Insert and settings-on-Esc routes were never reached (layer 1 returned first)."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

import engine.optional_arcade as optional_arcade
from engine.game_runtime import input_dispatch
from engine.input_runtime.capture_key_router_model import build_route_table
from tests.test_capture_router_editor_input import _window as _stand_in_window

pytestmark = pytest.mark.fast
KEY = optional_arcade.arcade.key


@pytest.mark.parametrize("key", [KEY.GRAVE, KEY.INSERT], ids=["Grave", "Insert"])
def test_one_press_toggles_the_console_once(key: int) -> None:
    window = _stand_in_window()
    window.console_controller.toggle = MagicMock()
    input_dispatch.on_key_press(window, key, 0)
    window.console_controller.toggle.assert_called_once_with()


def test_the_router_has_no_second_console_route_and_no_settings_route() -> None:
    routes = build_route_table()
    assert not [r for r in routes if r.combo.key in (KEY.GRAVE, KEY.INSERT)]
    assert not [r for r in routes if r.action_id == "capture.settings.toggle"]
