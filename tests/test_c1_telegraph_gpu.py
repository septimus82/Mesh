"""Combat prototype C1: an attack's ground telegraph (engine.hd2d.telegraph) is drawn on the floor of an HD-2D room,
in a real hidden window: red where the area lies while it winds up, brighter once it lands, nothing without one, and
its GPU objects are freed with the renderer. Hidden windows only. Set MESH_GL_SMOKE=1."""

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
sys.path.insert(0, str(REPO / "tooling"))  # (hd2d_demo's HiddenGame and its hidden_windows, as the other GPU tests)
SIZE = (640, 360)


@pytest.fixture(scope="module")
def game(tmp_path_factory: pytest.TempPathFactory) -> Any:
    from hd2d_demo import HiddenGame

    from engine.project_scaffold import create_project
    root = tmp_path_factory.mktemp("telegraph") / "Marks"
    create_project(root, "Marks", template_id="hd2d_rpg")
    hidden = HiddenGame(root, size=SIZE)
    hidden.window.audio.set_muted(True)
    hidden.load("packs/core_regions/scenes/start.json")
    hidden.step(90)
    try:
        yield hidden
    finally:
        hidden.close()


def _screen(hd: Any, point: tuple[float, float, float]) -> tuple[int, int]:
    """A world point (m) through the game camera: its pixel in the picture (y down)."""
    vp = hd.camera.view_projection(hd._aspect)
    c = [sum(vp[i][j] * v for j, v in enumerate((*point, 1.0))) for i in range(4)]
    return round((c[0] / c[3] * 0.5 + 0.5) * SIZE[0]), round((1 - (c[1] / c[3] * 0.5 + 0.5)) * SIZE[1])


def _redness(picture: Any, at: tuple[int, int], r: int = 3) -> float:
    rgb = picture.convert("RGB")
    vals = [rgb.getpixel((x, y)) for x in range(at[0] - r, at[0] + r + 1) for y in range(at[1] - r, at[1] + r + 1)]
    return sum(p[0] - (p[1] + p[2]) / 2 for p in vals) / len(vals)


def _mark(player: Any, **over: Any) -> dict[str, Any]:
    from engine.hd2d.world import elevation_of

    x, y = player.center_x / 32, player.bottom / 32
    return {"shape": "box", "x": x + 0.6, "y": y, "z": elevation_of(player), "fx": 1.0, "fy": 0.0, "reach": 2.4,
            "radius": 0.6, "progress": 0.5, "locked": False, "landed": False, **over}


def test_a_telegraph_lies_on_the_ground_ahead(game: Any) -> None:
    player = game.player()
    hd = game.window.hd2d_renderer
    player.mesh_telegraph = None
    game.step(2)
    plain = game.draw()
    mark = _mark(player)
    rim = _screen(hd, (mark["x"] + 2.35, mark["y"], mark["z"]))  # its far edge (the rim), east of the player
    inside = _screen(hd, (mark["x"] + 0.6, mark["y"], mark["z"]))  # within the filled half (progress 0.5)
    player.mesh_telegraph = mark
    told = game.draw()
    assert hd.telegraphs is not None and hd.telegraphs.draw_calls == 1
    assert _redness(told, rim) > _redness(plain, rim) + 40  # a solid red rim
    assert _redness(told, inside) > _redness(plain, inside) + 8  # a see-through red fill
    player.mesh_telegraph = {**mark, "landed": True}
    landed = game.draw()
    bright = landed.convert("RGB").getpixel(inside)
    assert sum(bright) > sum(told.convert("RGB").getpixel(inside))  # landing flashes it pale
    player.mesh_telegraph = None
    again = game.draw()
    assert hd.telegraphs.draw_calls == 0 and abs(_redness(again, rim) - _redness(plain, rim)) < 4


def test_the_telegraph_pass_is_freed_with_the_renderer(game: Any) -> None:
    hd = game.window.hd2d_renderer
    game.player().mesh_telegraph = _mark(game.player())
    game.draw()
    objects = hd.telegraphs.gl_objects()
    assert objects and all(o in hd.gl_objects() for o in objects)
    game.player().mesh_telegraph = None


def test_a_hidden_picture_still_shows_its_telegraph(game: Any) -> None:
    player, hd = game.player(), game.window.hd2d_renderer
    player.mesh_telegraph = _mark(player)
    player.mesh_drawn = False  # (its picture hidden: not a billboard, still shown)
    try:
        game.draw()
        assert hd.telegraphs.draw_calls == 1
    finally:
        player.mesh_drawn = True
        player.mesh_telegraph = None


def test_floors_are_wired_for_telegraphs(game: Any) -> None:
    hd = game.window.hd2d_renderer
    player = game.player()
    assert hd.floor_at is not None
    z = hd.floor_at(player.center_x / 32, player.bottom / 32, 0.0)
    assert isinstance(z, float) and abs(z - (player.mesh_entity_data or {}).get("elevation", 0.0) / 32) < 0.5


def test_release_frees_the_telegraph_pass(game: Any) -> None:
    """(Last in this module: it releases the renderer, then loads the room again for anything after.)"""
    hd = game.window.hd2d_renderer
    game.player().mesh_telegraph = _mark(game.player())
    game.draw()
    game.player().mesh_telegraph = None
    telegraphs = hd.telegraphs
    assert telegraphs is not None and telegraphs.gl_objects()
    hd.release()
    assert hd.telegraphs is None and telegraphs.gl_objects() == []
    game.load("packs/core_regions/scenes/start.json")
    game.step(10)
