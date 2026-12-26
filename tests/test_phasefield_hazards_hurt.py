"""Act 3 Chapter 5 (the Phase Field): its two phase-gated hazard strips name no target, so they take the default, "player"
in any case: the player by the one-player rule. They were inert ("Player" is not the exact name "player"); now crossing the
live strip costs health, and the chapter can still be finished (the player reaches the exit door alive) in either phase.

The scene is the shipped one, loaded in a hidden window; the player is walked along its path a frame at a time (the strips
are gated by a flag at the room's load, so the flag is set first)."""

from __future__ import annotations

import os
from typing import Any

import pytest

from engine import optional_arcade
from engine.player_identity import find_player_sprite
from tests._b01_arena import close_window, make_window

SCENE = "packs/core_regions/scenes/Act3_Chapter5_PhaseField.json"
EXIT_X = 1000.0
pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="real-window test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)")]


def _walk(phase: str) -> tuple[float, float, list[str]]:
    previous = os.getcwd()
    os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # (the shipped scene is the repo's)
    window = make_window()
    try:
        window._allow_dispatch_event = True
        window.game_state_controller.set_flag(f"act3_ch5_phase_{phase}", True)
        window.load_scene(SCENE)
        for _ in range(10):
            window.dispatch_event("on_update", 1 / 60)
        hero = find_player_sprite(window.scene_controller)
        health: Any = next(b for b in hero.mesh_behaviours_runtime if type(b).__name__ == "Health")
        strips = sorted(s.mesh_name for s in window.scene_controller.all_sprites if "HazardStrip" in s.mesh_name)
        start = health.hp
        for _ in range(2000):  # (150 px a second, along the room)
            hero.center_x += 2.5
            window.dispatch_event("on_update", 1 / 60)
            if hero.center_x > EXIT_X:
                break
        assert hero.center_x > EXIT_X
        return start, health.hp, strips
    finally:
        close_window(window)
        os.chdir(previous)


@pytest.mark.parametrize("phase", ["a", "b"])
def test_the_live_strip_hurts_and_the_chapter_can_be_finished(phase: str) -> None:
    start, end, strips = _walk(phase)
    assert strips == [f"Act3Ch5Phase{phase.upper()}HazardStrip"], "only the phase's own strip is in the room"
    assert 0 < end < start, (start, end)
    assert start - end <= 12, "crossing it takes a few hits (6 each, less the player's defence), not the player's life"
