"""A companion that wins after the first one fainted: the XP goes to the winner's own row, and the first one's row and
every row's training are kept."""

from __future__ import annotations

import pytest

from engine.monster.collection import COMPANION_MIND_INSTANCE_KEY, MONSTER_INSTANCES_KEY
from tests.test_monster_companion_faint_switch import _drain_presentations, _start_companion_party_battle, _window

pytestmark = pytest.mark.fast


def test_the_winner_after_a_faint_keeps_its_own_row_and_its_memory() -> None:
    window = _window()
    mode = _start_companion_party_battle(window)
    values = window.game_state_controller.state.values
    _drain_presentations(mode)
    assert mode.controller is not None and mode.controller.active_index == 1
    lead_before = dict(values[MONSTER_INSTANCES_KEY]["lead_0001"])
    bench_mind = dict(values[MONSTER_INSTANCES_KEY]["bench_0001"][COMPANION_MIND_INSTANCE_KEY])

    mode._apply_victory_progression_steps(5, 5)
    mode._persist_party_to_instances()

    rows = values[MONSTER_INSTANCES_KEY]
    assert rows["lead_0001"]["species_id"] == lead_before["species_id"] == "lead"  # (not written over by the winner)
    assert rows["lead_0001"][COMPANION_MIND_INSTANCE_KEY] == lead_before[COMPANION_MIND_INSTANCE_KEY]
    assert rows["bench_0001"]["species_id"] == "bench"
    assert rows["bench_0001"][COMPANION_MIND_INSTANCE_KEY] == bench_mind
    assert mode.return_context["player_instance_id"] == "bench_0001"
