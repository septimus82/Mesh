"""RF-1: in a real HD-2D room, a sprite Texture that dies takes its GL copy with it (Hd2dRenderer._sprite_texture).

Short-lived Textures (a blended animation frame each frame) are uploaded once each while alive; once dropped, their GL
copies go to arcade's context_gc queue and are freed when the frame ends (``ctx.gc()``, what ``Window.flip()`` runs),
so live GL textures come back to what they were. A Texture that lives on keeps its one upload. The headless cases:
tests/test_render_cache_identity.py. GL-gated: MESH_GL_SMOKE=1."""

from __future__ import annotations

import gc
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
    pytest.mark.filterwarnings("ignore:UIInputText is now a UIStyledWidget:DeprecationWarning"),
]

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tooling"))


def test_dropped_sprite_textures_free_their_gl_copies(tmp_path: Path) -> None:
    from arcade import Texture
    from hd2d_demo import HiddenGame
    from PIL import Image

    from engine.project_scaffold import create_project

    project = tmp_path / "game"
    create_project(project, "Game", template_id="hd2d_rpg")
    game = HiddenGame(project, size=(480, 270))
    try:
        game.window.audio.set_muted(True)
        w, ctx = game.window, game.window.ctx
        game.load("packs/core_regions/scenes/start.json")
        game.step(5)
        game.draw()
        hd = w.hd2d_renderer
        assert hd is not None, getattr(w, "hd2d_error", None)
        gc.collect()
        ctx.gc()

        def textures() -> int:
            return ctx.stats.texture[0] - ctx.stats.texture[1]

        before, cached = textures(), len(hd._sprite_textures)
        keep = Texture(Image.new("RGBA", (8, 8), (255, 0, 0, 255)))
        kept = hd._sprite_texture(keep)
        for i in range(120):  # a new Texture each "frame", dropped the next
            frame = Texture(Image.new("RGBA", (8, 8), (i, 0, 255 - i, 255)))
            hd._sprite_texture(frame)
            del frame
        gc.collect()
        assert ctx.gc() >= 120  # every dropped copy went to arcade's context_gc queue, freed at the frame's end
        assert len(hd._sprite_textures) == cached + 1
        assert textures() == before + 1  # only the kept Texture's copy is still live
        assert hd._sprite_texture(keep) is kept
    finally:
        game.close()
