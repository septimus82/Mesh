"""#789: a cutscene's lock_player_input stops the player in a real window. The window answers both questions, "is a
menu or a conversation in the way" (player_input_blocked) and "has something taken the controls" (is_input_locked);
the first answering no used to end the check, so the lock was never asked and a held key kept walking."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.behaviours.player_controller import PlayerController
from engine.behaviours.sequence_player import SequencePlayer

pytestmark = [pytest.mark.fast]


def _controller(*, blocked: bool, locked: bool) -> PlayerController:
    controller = PlayerController.__new__(PlayerController)
    controller.window = SimpleNamespace(player_input_blocked=lambda: blocked, is_input_locked=lambda: locked,
                                        dialogue_controller=None, dialogue_blocks_input=None)
    return controller


@pytest.mark.parametrize("blocked, locked, disabled", [
    (False, True, True),  # a cutscene's lock, nothing on screen: the bug
    (True, False, True),  # a menu or a conversation
    (False, False, False),  # free to walk
])
def test_a_lock_or_a_menu_stops_the_player(blocked: bool, locked: bool, disabled: bool) -> None:
    assert _controller(blocked=blocked, locked=locked)._player_input_disabled() is disabled


def test_a_sequence_removed_mid_cutscene_gives_the_controls_back() -> None:
    released: list[str] = []
    sequence = SequencePlayer.__new__(SequencePlayer)
    sequence.window = SimpleNamespace(unlock_player_input=lambda owner: released.append(owner),
                                      is_dialogue_active=lambda owner: False)
    sequence._lock_applied, sequence._lock_owner, sequence._dialogue_owner = True, "sequence:guide", "sequence:guide"
    sequence.on_destroy()  # (the NPC playing it was killed, or despawned)
    assert released == ["sequence:guide"] and sequence._lock_applied is False
