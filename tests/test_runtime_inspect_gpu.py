"""``debug_inspect`` in a real hidden Mesh Studio, 2D and HD-2D: an enemy beside the player tells its blow before it lands, the
player's Health the blow it took, a behaviour that tells nothing its plain fields; and the game waiting. GL-gated: set
MESH_GL_SMOKE=1."""

from __future__ import annotations

import os
from typing import Any

import pytest

from engine import optional_arcade
from engine.behaviours.health import Health
from engine.behaviours.pattern_attacker import PatternAttacker
from tests.test_step_mode_gpu import KINDS, open_studio, play  # noqa: F401  # (fixtures: the studio with an archer by the player)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
    pytest.mark.filterwarnings("ignore:draw_text is an extremely slow function"),
    pytest.mark.filterwarnings("ignore:UIInputText is now a UIStyledWidget:DeprecationWarning"),
]

BITE = {"name": "bite", "windup_s": 0.5, "recovery_s": 0.3, "damage": 20.0, "start_range": 1.5,
        "area": {"shape": "circle", "reach": 0.5, "radius": 2.0}}


@pytest.mark.parametrize("kind", KINDS)
def test_a_blow_is_told_before_it_lands_and_after_by_both(kind: str, play: Any) -> None:  # noqa: F811
    driver = play(kind)
    window, ai = driver.window, driver.studio.ai
    player = window.scene_controller._find_player_sprite()
    archer = next(s for s in window.scene_controller.all_sprites if s.mesh_name == "Archer")
    if not any(type(b).__name__ == "Health" for b in player.mesh_behaviours_runtime):
        player.mesh_behaviours_runtime.append(Health(player, window, max_hp=100.0))
    archer.mesh_behaviours_runtime.append(PatternAttacker(archer, window, patterns=[BITE], speed=0.0, aggro_range=900.0, leash_range=900.0))

    def told(who: Any, behaviour: str) -> dict[str, Any]:
        answer = ai.debug_inspect(who.mesh_id)
        assert answer["status"] == "playing" and answer["in_room"] is True, answer
        return {**next(row for row in answer["behaviours"] if row["type"] == behaviour), "now_s": answer["now_s"],
                "player_m": answer["player_m"]}

    driver.advance(3)
    assert told(archer, "PatternAttacker")["doing"] == f"can not walk (speed 0) to {player.mesh_name}: too far for a blow"
    archer.center_x, archer.center_y = player.center_x + 32.0, player.center_y
    for _ in range(60):
        driver.advance()
        if told(archer, "PatternAttacker")["doing"].startswith("winds up bite: lands in "):
            break
    blow = told(archer, "PatternAttacker")
    assert blow["attack"]["target_in_area"] is True and blow["last_blow"] is None and blow["player_m"] < 1.5
    for _ in range(60):
        driver.advance()
        if told(archer, "PatternAttacker")["last_blow"]:
            break
    after, health = told(archer, "PatternAttacker"), told(player, "Health")
    assert after["last_blow"]["hit"] == [player.mesh_name]
    last = health["last_blows"][0]
    assert last["from"] == "Archer" and last["came"] == 20.0 and last["at_s"] == after["last_blow"]["at_s"] <= health["now_s"]
    assert told(archer, "RangedAttackAI")["fields"]["attack_range"] == 400.0
    window.paused = True
    assert told(archer, "PatternAttacker")["doing"] == "waits: the game is paused"
    window.paused = False
