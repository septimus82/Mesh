"""TD4-G1 (owner decision D5, plan Q7a): the monster game hooks into a GameWindow through one install call.

The egg incubation that game_state_controller used to run itself is now a walk listener the monster extension
registers; a real GameWindow must still count walked distance toward its eggs. A real (hidden) window: GL-gated, so it
runs in the gpu lane (TD0 D-05). The stub-window egg tests cover the listener in every lane.
"""
from __future__ import annotations

import os
from typing import Any

import pytest

from engine import optional_arcade
from engine.monster.overworld_egg_steps import MONSTER_EGG_WALK_ACCUMULATOR_KEY
from tests._b01_arena import close_window, make_window

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="real-window test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)")]


def test_a_game_window_counts_walked_distance_toward_monster_eggs() -> None:
    window: Any = make_window()
    try:
        controller = window.game_state_controller
        assert len(controller.walk_listeners) == 1  # installed once, by GameWindow.__init__
        controller.record_overworld_walk_distance(30.0)
        assert controller.state.values[MONSTER_EGG_WALK_ACCUMULATOR_KEY] == pytest.approx(30.0)
    finally:
        close_window(window)
