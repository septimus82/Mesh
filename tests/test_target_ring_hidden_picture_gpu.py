"""HD-2D: the ring under the player's target is drawn also when the target's own picture is hidden (a real hidden
window; set MESH_GL_SMOKE=1)."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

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


@pytest.fixture(scope="module")
def game(tmp_path_factory: pytest.TempPathFactory) -> Any:
    from hd2d_demo import HiddenGame

    from engine.project_scaffold import create_project
    root = tmp_path_factory.mktemp("ring") / "Ring"
    create_project(root, "Ring", template_id="hd2d_rpg")
    hidden = HiddenGame(root, size=(640, 360))
    hidden.window.audio.set_muted(True)
    hidden.load("packs/core_regions/scenes/start.json")
    hidden.step(90)
    try:
        yield hidden
    finally:
        hidden.close()


def test_a_targeted_character_with_a_hidden_picture_has_its_ring(game: Any) -> None:
    target, hd = game.player(), game.window.hd2d_renderer
    target.mesh_target_mark = True
    try:
        game.draw()
        assert hd.telegraphs.draw_calls == 1  # (the ring)
        target.mesh_drawn = False  # (its own picture hidden: the ring stays)
        game.draw()
        assert hd.telegraphs.draw_calls == 1
    finally:
        target.mesh_drawn = True
        target.mesh_target_mark = False
