"""#789: a cutscene's lock_player_input stops the player in a real window. The window answers both questions, "is a
menu or a conversation in the way" (player_input_blocked) and "has something taken the controls" (is_input_locked);
the first answering no used to end the check, so the lock was never asked and a held key kept walking."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.behaviours.player_controller import PlayerController

pytestmark = [pytest.mark.fast]


def _controller(*, blocked: bool, locked: bool) -> PlayerController:
    controller = PlayerController.__new__(PlayerController)
    controller.window = SimpleNamespace(player_input_blocked=lambda: blocked, is_input_locked=lambda: locked,
                                        dialogue_controller=None)
    return controller


@pytest.mark.parametrize("blocked, locked, disabled", [
    (False, True, True),  # a cutscene's lock, nothing on screen: the bug
    (True, False, True),  # a menu or a conversation
    (False, False, False),  # free to walk
])
def test_a_lock_or_a_menu_stops_the_player(blocked: bool, locked: bool, disabled: bool) -> None:
    assert _controller(blocked=blocked, locked=locked)._player_input_disabled() is disabled
