"""E27: an HD-2D billboard with a ``mesh_flash`` (colour and amount, what engine.ui_overlays.hit_flash sets) is drawn
tinted toward that colour in the same draw as the other billboards; none, nothing changes. Hidden window only. Set
MESH_GL_SMOKE=1."""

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


def _green(picture: Any, strict: bool) -> int:
    """Pixels that are the flash's pure green (``strict``: near-pure; else any clearly greener-than-it-was)."""
    import numpy as np

    a = np.asarray(picture.convert("RGB")).astype(int)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    return int(((g > 230) & (r < 40) & (b < 40)).sum()) if strict else int(((g > 150) & (r < 90) & (b < 90)).sum())


def test_a_flashing_billboard_is_tinted_in_the_same_draws(tmp_path: Path) -> None:
    import hd2d_demo

    project = hd2d_demo.build(tmp_path / "HD-2D hit flash")
    game = hd2d_demo.HiddenGame(project)
    try:
        game.load(f"{hd2d_demo.SCENES}/start.json")
        game.step(90)
        hd = game.window.hd2d_renderer
        assert getattr(game.window, "hd2d_error", None) is None
        keeper = game.sprite("Keeper")
        plain = game.draw()
        calls = hd.draw_calls
        keeper.mesh_flash = (0, 255, 0, 1.0)
        full = game.draw()
        full_calls = hd.draw_calls
        keeper.mesh_flash = (0, 255, 0, 0.5)
        half = game.draw()
        keeper.mesh_flash = None
        after = game.draw()
    finally:
        game.close()
    assert _green(plain, False) == 0
    assert _green(full, True) > 100  # (the whole picture of him: his opaque texels, unlit by the flash)
    assert _green(half, True) == 0 and _green(half, False) > 0  # (half way: green, not pure)
    assert full_calls == calls  # one draw per texture still: the flash rides the vertices
    assert _green(after, False) == 0


def test_a_combat_event_in_a_loaded_room_flashes_the_sprite_and_a_room_change_clears_it(tmp_path: Path) -> None:
    import hd2d_demo

    project = hd2d_demo.build(tmp_path / "HD-2D hit flash event")
    game = hd2d_demo.HiddenGame(project)
    try:
        game.window.engine_config.hit_flash = True
        game.load(f"{hd2d_demo.SCENES}/start.json")
        game.step(60)
        keeper = game.sprite("Keeper")
        game.window.event_bus.emit("combat_damage", target="Keeper", amount=2, target_id=keeper.mesh_id)
        game.step(1)
        flashing = getattr(keeper, "mesh_flash", None)
        game.step(30)  # (well past its life)
        ended = getattr(keeper, "mesh_flash", None)
    finally:
        game.close()
    assert flashing is not None and flashing[3] > 0.0
    assert ended is None
