import time
import unittest
from unittest.mock import MagicMock, patch

import pytest

from engine.behaviours.ranged_attack_ai import RangedAttackAI


class TestRangedAttackAI(unittest.TestCase):
    def setUp(self):
        self.entity = MagicMock()
        self.entity.x = 0
        self.entity.y = 0
        self.entity.name = "Enemy"

        self.window = MagicMock()
        self.window.event_bus = MagicMock()

        self.player = MagicMock()
        self.player.tag = "player"
        self.player.x = 100
        self.player.y = 0

        self.window.scene_controller._find_player_sprite.return_value = self.player

        self.ai = RangedAttackAI(self.entity, self.window, attack_range=200.0, attack_cooldown=1.0)

    def test_attack_in_range(self):
        # Player is at 100, range is 200. Should attack.
        self.ai.update(0.1)

        sent = {c.args[0]: c.kwargs for c in self.window.event_bus.emit.call_args_list}  # (the event record also names its source)
        fired = {"source": "Enemy", "x": 0, "y": 0, "dir_x": 1.0, "dir_y": 0.0, "speed": 300.0}
        attack = {"attacker": "Enemy", "target": "Player", "type": "ranged"}
        assert fired.items() <= sent["projectile_fired"].items()
        assert attack.items() <= sent["combat_attack"].items()
        assert sent["projectile_fired"]["source_behaviour"] == "RangedAttackAI"
        assert sent["combat_attack"]["source_behaviour"] == "RangedAttackAI"

    def test_no_attack_out_of_range(self):
        self.player.x = 300 # Out of range
        self.ai.update(0.1)

        self.window.event_bus.emit.assert_not_called()

    def test_cooldown(self):
        # First attack
        self.ai.update(0.1)
        self.window.event_bus.emit.reset_mock()

        # Immediate update - should be on cooldown
        self.ai.update(0.5)
        self.window.event_bus.emit.assert_not_called()

        # After cooldown
        self.ai.update(0.6)
        self.window.event_bus.emit.assert_called()

    def _shots(self, frames, dt):
        """The frames of ``frames`` updates of ``dt`` in which the archer shot; the wall clock runs along with them."""
        shots = []
        for frame in range(frames):
            self.window.event_bus.emit.reset_mock()
            self.clock += dt
            with patch.object(time, "time", lambda: self.clock):
                self.ai.update(dt)
            if self.window.event_bus.emit.called:
                shots.append(frame)
        return shots

    clock = 1_800_000_000.0

    @pytest.mark.fast
    def test_the_cooldown_stands_still_while_the_game_does(self):
        """The pause menu, or Studio's window held: a minute goes by on the wall clock, and no update comes."""
        assert self._shots(17, 1 / 64) == [0]  # (a quarter of the 1 s cooldown gone)
        self.clock += 60.0
        assert self._shots(64, 1 / 64) == [47]  # (not at once: when the other three quarters have passed in the game)

    @pytest.mark.fast
    def test_it_shoots_once_a_cooldown(self):
        assert self._shots(200, 1 / 64) == [0, 64, 128, 192]

    @pytest.mark.fast
    def test_the_cooldown_runs_on_while_the_player_is_out_of_range(self):
        assert self._shots(1, 1 / 64) == [0]
        self.player.x = 300
        assert self._shots(40, 1 / 64) == []
        self.player.x = 100
        assert self._shots(64, 1 / 64) == [23]
        self.player.x = 300
        assert self._shots(100, 1 / 64) == []
        self.player.x = 100
        assert self._shots(1, 1 / 64) == [0]  # (long enough away: at once)
