"""A room with ``background_planes`` and the old editor's light settings (``color_rgba``, the ``cookie_*`` keys): the game
opens it and draws them, in a real hidden window (GL-gated: set MESH_GL_SMOKE=1). 2D rooms draw both; an HD-2D room draws
neither (see docs/mesh_scene_spec.md)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Iterator

import pytest

from engine import optional_arcade
from tests._b01_arena import PIC, Arena, close_window, make_window

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)")]

HERO = {"id": "hero", "name": "Hero", "tag": "player", "x": 50, "y": 50, "sprite": PIC}
MAGENTA = (255, 0, 255)


@pytest.fixture()
def arena(tmp_path: Path) -> Iterator[Arena]:
    window = make_window()
    try:
        yield Arena(window, tmp_path)
    finally:
        close_window(window)


def _picture(path: Path, colour: tuple[int, int, int] = MAGENTA, size: int = 400) -> str:
    from PIL import Image

    Image.new("RGBA", (size, size), (*colour, 255)).save(path)
    return str(path)


def _frame(arena: Arena) -> Any:
    window = arena.window
    window.main_menu_overlay.close()
    window.on_update(1 / 60)
    window.on_draw()
    width, height = window.get_framebuffer_size()
    return optional_arcade.arcade.get_image(0, 0, width, height).convert("RGB")


def _room(arena: Arena, **extra: Any) -> None:
    arena.room.write_text(json.dumps({"name": "Arena", "schema_version": 1, "version": 1, "layers": [],
                                      "entities": [HERO], **extra}), encoding="utf-8")
    arena.enter()


def test_a_room_with_a_background_plane_opens_and_draws_it(arena: Arena) -> None:
    bare = {"settings": {"lighting_enabled": False}}
    _room(arena, **bare)
    plain = _frame(arena).getpixel((160, 100))
    picture = _picture(arena.root / "sky.png")
    _room(arena, background_planes=[{"id": "sky", "asset_path": picture, "parallax": 0.0}], **bare)
    assert [p.id for p in arena.controller._background_planes] == ["sky"]
    assert _frame(arena).getpixel((160, 100)) == MAGENTA != plain


def _lit(arena: Arena, **light: Any) -> tuple[int, int, int]:
    """The pixel at the lamp (right of the hero) of a dark room with a white picture behind it."""
    white = _picture(arena.root / "wall.png", (255, 255, 255))
    lamp = {"id": "lamp", "type": "point", "x": 200, "y": 100, "radius": 120, "mode": "soft", "intensity": 1.0, **light}
    _room(arena, background_planes=[{"id": "wall", "asset_path": white, "parallax": 0.0}], lights=[lamp],
          settings={"lighting_ambient_color": [0, 0, 0]})
    _frame(arena)  # (the first frame of a room is drawn before its light layer exists)
    return _frame(arena).getpixel((200, 100))


def test_a_lights_color_rgba_colours_it_and_null_leaves_color_alone(arena: Arena) -> None:
    red = _lit(arena, color="#00ff00", color_rgba=[255, 0, 0, 255])
    assert red[0] > red[1] + 40, red  # (the old editor's colour wins over color)
    green = _lit(arena, color="#00ff00", color_rgba=None)  # (what the old editor writes for "none chosen")
    assert green[1] > green[0] + 40, green


def test_a_cookie_is_laid_over_the_lights_circle(arena: Arena) -> None:
    plain = _lit(arena, color="#ffffff")
    cookie = _picture(arena.root / "shade.png", (0, 0, 0))
    shaded = _lit(arena, color="#ffffff", cookie_id=cookie, cookie_scale=1.0, cookie_rotation_deg=0.0,
                  cookie_offset_px=[0.0, 0.0])
    assert sum(shaded) < sum(plain) - 60, (plain, shaded)  # (a black cookie darkens the lamp)


def _lit_zoomed(arena: Arena, zoom: float, **light: Any) -> tuple[int, int, int]:
    """A small lamp at world (200, 100) seen at ``zoom`` (camera on (160, 100)): the pixel 60 screen pixels right of where it is."""
    white = _picture(arena.root / "wall.png", (255, 255, 255))
    lamp = {"id": "lamp", "type": "point", "x": 200, "y": 100, "radius": 40, "mode": "soft", "intensity": 1.0, **light}
    _room(arena, background_planes=[{"id": "wall", "asset_path": white, "parallax": 0.0}], lights=[lamp],
          settings={"lighting_ambient_color": [0, 0, 0]})
    arena.window.camera.zoom = zoom
    _frame(arena)
    _frame(arena)
    return _frame(arena).getpixel((int(160 + 40 * zoom) + 60, 100))


def test_a_cookie_is_laid_over_the_lights_circle_when_zoomed(arena: Arena) -> None:
    plain = _lit_zoomed(arena, 2.0, color="#ffffff")
    cookie = _picture(arena.root / "shade.png", (0, 0, 0))
    shaded = _lit_zoomed(arena, 2.0, color="#ffffff", cookie_id=cookie, cookie_scale=1.0, cookie_rotation_deg=0.0,
                         cookie_offset_px=[0.0, 0.0])
    assert sum(plain) > 60 and sum(shaded) < sum(plain) - 30, (plain, shaded)  # (the circle is twice as wide on screen)
