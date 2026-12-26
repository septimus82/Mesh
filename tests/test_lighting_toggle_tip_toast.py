"""The lighting toggles show their own state toast and no key tip: the "Tip: F6 Shadow mask" they used to add named a
key that never toggled anything (F6 quick-loaded; owner decision 2026-12-25: it does nothing in a finished game)."""
from unittest.mock import MagicMock

import pytest

from engine.actions import _toggle_shadowcast_debug, _toggle_shadowmask

pytestmark = pytest.mark.fast


@pytest.fixture
def mock_window():
    window = MagicMock()
    window.player_hud = MagicMock()
    window.lighting = MagicMock()
    window.lighting.toggle_shadowmask.return_value = True
    window.lighting.toggle_shadowcast_debug.return_value = True
    return window


def test_shadowmask_toggle_shows_its_state_and_no_key_tip(mock_window):
    _toggle_shadowmask(mock_window)
    mock_window.player_hud.enqueue_toast.assert_called_once_with("Lighting: Shadow mask ON")

    mock_window.player_hud.enqueue_toast.reset_mock()
    mock_window.lighting.toggle_shadowmask.return_value = False
    _toggle_shadowmask(mock_window)
    mock_window.player_hud.enqueue_toast.assert_called_once_with("Lighting: Shadow mask OFF")


def test_debug_rays_toggle_shows_its_state_and_no_key_tip(mock_window):
    _toggle_shadowcast_debug(mock_window)
    mock_window.player_hud.enqueue_toast.assert_called_once_with("Lighting: Debug rays ON")

    mock_window.player_hud.enqueue_toast.reset_mock()
    mock_window.lighting.toggle_shadowcast_debug.return_value = False
    _toggle_shadowcast_debug(mock_window)
    mock_window.player_hud.enqueue_toast.assert_called_once_with("Lighting: Debug rays OFF")


def test_no_toast_in_either_toggle_names_a_key(mock_window):
    _toggle_shadowmask(mock_window)
    _toggle_shadowcast_debug(mock_window)
    for toast in mock_window.player_hud.enqueue_toast.call_args_list:
        assert "F6" not in str(toast)
