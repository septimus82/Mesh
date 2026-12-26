"""#485: an HD-2D billboard stands 1 / cos(pitch) tall for the camera drawing the frame (handed to it as ``stretch``),
never for the renderer's own (game) camera; the depth-of-field focus measures the character the same way. No GL:
the renderer's methods on stand-ins (tests/test_hd2d_billboard_camera_gpu.py checks the pictures)."""

from __future__ import annotations

import math
from types import SimpleNamespace

import pytest

from engine.hd2d import dof as d
from engine.hd2d.camera import Camera
from engine.hd2d.placement import PIXELS_PER_METRE
from engine.hd2d.renderer import Hd2dRenderer

pytestmark = pytest.mark.fast


def _stretch(pitch: float) -> float:
    return 1.0 / max(0.5, math.cos(math.radians(pitch)))


def _renderer(game_pitch: float) -> SimpleNamespace:
    return SimpleNamespace(camera=Camera(game_pitch, 12.0, 53.5, False), _sprite_texture=lambda texture: texture,
                           elevation_of=Hd2dRenderer.elevation_of, _quad=Hd2dRenderer._quad)


def _sprite(texture: str, height: float, elevation: float = 0.0) -> SimpleNamespace:
    return SimpleNamespace(texture=texture, center_x=320.0, bottom=96.0, width=32.0, height=height, scale_x=1.0,
                           mesh_entity_data={"elevation": elevation})


@pytest.mark.parametrize("drawing_pitch", [15.0, 30.0, 40.0, 55.0, 85.0])
def test_a_billboard_is_as_tall_as_the_drawing_camera_s_pitch_needs_whatever_the_game_camera(drawing_pitch: float) -> None:
    sprites = [_sprite("door", 96.0), _sprite("elder", 48.0, elevation=32.0)]
    for game_pitch in (30.0, 55.0, 89.0):  # (the room's pitches, and one far off: it must not matter)
        verts, idx, ranges = Hd2dRenderer._sprite_quads(_renderer(game_pitch), sprites, False,
                                                        stretch=_stretch(drawing_pitch))
        heights = []
        for _texture, first, count in ranges:
            for q in range(first, first + count, 6):
                i = idx[q] * 9  # (its first corner, at its feet; its third, at its head)
                heights.append((verts[i + 2], verts[i + 20] - verts[i + 2]))
        assert heights == [pytest.approx((0.0, 96.0 / PIXELS_PER_METRE * _stretch(drawing_pitch))),
                           pytest.approx((32.0 / PIXELS_PER_METRE, 48.0 / PIXELS_PER_METRE * _stretch(drawing_pitch)))]


def test_the_stretch_is_the_drawing_camera_s_not_a_default() -> None:
    with pytest.raises(TypeError):  # (no fallback to the renderer's own camera: the caller says which camera draws)
        Hd2dRenderer._sprite_quads(_renderer(30.0), [_sprite("elder", 48.0)], False)


def test_the_depth_of_field_focus_measures_the_character_for_the_camera_it_is_given() -> None:
    sprite = SimpleNamespace(mesh_tag="player", center_x=320.0, bottom=96.0, height=48.0, width=32.0)
    cam = Camera(55.0, 12.0, 53.5, False)
    cam.target = (10.0, 1.0, 0.8)
    fake = SimpleNamespace(camera=Camera(30.0, 12.0, 53.5, False), followed=lambda: sprite, elevation_of=lambda s: 0.0)
    focus, need = Hd2dRenderer.dof_focus(fake, cam, True)
    h = 1.5 * _stretch(55.0)
    assert focus == pytest.approx(d.view_depth(cam.eye(), cam.target, (10.0, 3.0, h / 2)))
    assert need == pytest.approx(d.character_band(h, 55.0))


def _feet_of_quad(sprite: SimpleNamespace) -> float:
    verts, idx, ranges = Hd2dRenderer._sprite_quads(_renderer(30.0), [sprite], False, stretch=1.0)
    return verts[idx[ranges[0][1]] * 9 + 1]  # (the first corner's y: the feet line, m)


def _hovering(feet: str | None) -> SimpleNamespace:
    """A 48 px frame centred at y=120 (frame bottom 96) whose lowest opaque pixel is 40 px up: arcade's bottom is 136."""
    data = {} if feet is None else {"feet": feet}
    return SimpleNamespace(texture="embers", center_x=320.0, center_y=120.0, bottom=136.0, width=32.0, height=48.0,
                           scale_x=1.0, mesh_entity_data=data)


def test_a_frame_with_empty_rows_under_its_feet_stands_on_its_frame_when_it_says_so() -> None:
    assert _feet_of_quad(_hovering("frame")) == pytest.approx(96.0 / PIXELS_PER_METRE)


@pytest.mark.parametrize("feet", [None, "pixels", "other", 3])
def test_every_other_character_still_stands_on_its_lowest_pixel(feet: str | None) -> None:
    assert _feet_of_quad(_hovering(feet)) == pytest.approx(136.0 / PIXELS_PER_METRE)


def test_screen_pick_follows_the_drawn_quad_for_a_frame_footed_sprite() -> None:
    """E40 review: damage numbers, picking and hover targets (screen_rect, _nearness) use the drawn feet."""
    from engine import screen_pick

    cam = Camera(30.0, 12.0, 53.5, False)
    cam.target = (10.0, 3.0, 0.0)
    window = SimpleNamespace(width=960, height=540, hd2d_renderer=SimpleNamespace(camera=cam, last_vp=cam.view_projection(16 / 9)))
    opted = _hovering("frame")  # frame bottom 96, lowest pixel 136
    standing = _hovering(None)
    standing.bottom = 96.0  # (an ordinary sprite whose pixels reach its frame's bottom: the same quad)
    assert screen_pick.screen_rect(window, opted) == pytest.approx(screen_pick.screen_rect(window, standing))
    assert screen_pick.screen_rect(window, opted) != pytest.approx(screen_pick.screen_rect(window, _hovering(None)))
    assert screen_pick._nearness(window, opted) == pytest.approx(screen_pick._nearness(window, standing))


def test_a_runtime_spawned_entity_keeps_its_feet_through_a_save() -> None:
    from engine.scene_runtime import persistence

    target: dict = {}
    persistence._merge_authored_entity_fields(target, {"feet": "frame", "junk": 1})
    persistence._remove_runtime_only_entity_fields(target)
    assert target == {"feet": "frame"}


def test_no_hd2d_code_reads_a_sprite_s_bottom_as_its_standing_point() -> None:
    """Standing points come from feet_y; the only direct reads are screen_pick's 2D branches."""
    from pathlib import Path

    import engine

    root = Path(engine.__file__).parent
    reads = [f"{p.relative_to(root).as_posix()}:{i}" for p in [*(root / "hd2d").rglob("*.py"), root / "screen_pick.py"]
             for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if ".bottom" in line]
    assert [r.split(":")[0] for r in reads] == ["screen_pick.py", "screen_pick.py"], reads  # (the two 2D branches)


def test_feet_default_path_fails_loudly_without_a_bottom() -> None:
    from engine.physics_model import feet_y

    with pytest.raises(AttributeError):
        feet_y(SimpleNamespace(mesh_entity_data={}))


@pytest.mark.parametrize("flipped, width, mirrored", [(False, 1.0, False), (True, 1.0, True), (False, -1.0, True),
                                                      (True, -1.0, False)])
def test_a_flipped_texture_or_a_negative_width_mirrors_the_billboard_and_both_leave_it(
        flipped: bool, width: float, mirrored: bool) -> None:
    """#881: arcade's flip only notes the turned corners, and HD-2D drew the picture's own pixels."""
    from PIL import Image

    from engine.optional_arcade import arcade

    texture = arcade.Texture(Image.new("RGBA", (8, 8), (255, 0, 0, 255)))
    sprite = _sprite("", 48.0)
    sprite.texture, sprite.scale_x = texture.flip_left_right() if flipped else texture, width
    verts, _idx, _ranges = Hd2dRenderer._sprite_quads(_renderer(30.0), [sprite], False, stretch=1.0)
    assert [verts[corner * 9 + 3] for corner in range(4)] == ([1.0, 0.0, 1.0, 0.0] if mirrored else [0.0, 1.0, 0.0, 1.0])
