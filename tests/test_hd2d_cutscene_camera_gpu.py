"""A cutscene's camera steps in a real HD-2D room (the HD-2D RPG template's village, a hidden window): the camera shows
the Elder over on the terrace, then is back on the player and follows them as before. GL-gated: MESH_GL_SMOKE=1."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from engine import optional_arcade

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
    pytest.mark.filterwarnings("ignore:draw_text is an extremely slow function"),
]

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tooling"))


def test_the_cutscene_shows_the_elder_and_gives_the_camera_back(tmp_path: Path) -> None:
    import hd2d_visual_study as study

    game = study.HiddenGame(study.new_project(tmp_path, "project", stage6a=False), size=(640, 360))
    try:
        game.load(f"{study.SCENES}/start.json")
        game.step(90)
        hd, player, elder = game.window.hd2d_renderer, game.player(), game.sprite("Elder")

        def seen() -> tuple[bool, bool]:
            game.draw()
            return hd.visible_pixels(player) > 0, hd.visible_pixels(elder) > 0

        assert seen() == (True, False)
        home = hd.camera.target
        cutscenes = game.window.cutscene_controller
        cutscenes.register_cutscenes([{"id": "elder", "steps": [
            {"type": "camera_focus", "entity": "Elder"}, {"type": "wait", "duration": 0.5},
            {"type": "camera_pan", "x": home[0] * 32, "y": home[1] * 32, "duration": 0.5}, {"type": "wait", "duration": 0.5}]}])
        cutscenes.play_cutscene("elder")
        game.step(20)
        assert seen() == (False, True)
        assert hd.camera.target[2] == pytest.approx(hd.elevation_of(elder) / 32 + hd.settings.camera.height), "at his height"
        game.step(20)
        assert cutscenes.is_running and seen()[1], "still on the way back"
        game.step(120)
        assert not cutscenes.is_running and seen() == (True, False)
        assert hd.camera.target == pytest.approx(home, abs=0.02)
        game.hold(game.arcade.key.RIGHT, 60)
        assert hd.camera.target[0] > home[0] + 0.5, "following the player again"
    finally:
        game.close()
