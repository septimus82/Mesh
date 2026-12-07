"""settings.hd2d.camera.view_scale (C3): "window" makes a taller window show more of an HD-2D room at the pixel density a
720-line one shows the authored camera; "fixed" (the default) is every room as before. Headless: the lens maths
(engine.hd2d.renderer.window_fov), the picking ray, the follow camera's probes, the depth of field's blur and the
backdrop's default span on stand-ins, the setting and its room edit. The drawn picture: test_hd2d_view_scale_gpu."""

from __future__ import annotations

import contextlib
import math
from types import SimpleNamespace
from typing import Any

import pytest

import engine.project_ops as ops
from engine.hd2d.dof import DepthOfField, blur_radius
from engine.hd2d.renderer import (
    VIEW_SCALE_LINES,
    Camera,
    Hd2dRenderer,
    fit_view,
    keep_shown,
    window_fov,
)
from engine.hd2d.settings import Hd2dSettingsError, parse_hd2d

pytestmark = pytest.mark.fast

ASPECT = 16 / 9
OUTDOOR = (30.0, 12.0, 53.518)  # the HD-2D room recipe's outdoor camera: pitch, fov, distance (11.25 m tall at 720)


def _scaled(pitch: float, fov: float, distance: float, ortho: bool, height: int) -> Camera:
    return Camera(pitch, window_fov(fov, height), distance, ortho)


def _floor_hit(camera: Camera, nx: float, ny: float, floor: float = 0.0) -> tuple[float, float, float]:
    origin, d = camera.ray(nx, ny, ASPECT)
    t = (floor - origin[2]) / d[2]
    return origin[0] + d[0] * t, origin[1] + d[1] * t, floor


def _ndc(camera: Camera, p: tuple[float, float, float]) -> tuple[float, float]:
    vp = camera.view_projection(ASPECT)
    c = [vp[i][0] * p[0] + vp[i][1] * p[1] + vp[i][2] * p[2] + vp[i][3] for i in range(4)]
    return c[0] / c[3], c[1] / c[3]


def test_at_the_reference_height_the_lens_is_the_authored_one() -> None:
    for fov in (5.0, 12.0, 30.0, 120.0):
        assert window_fov(fov, VIEW_SCALE_LINES) == pytest.approx(fov, abs=1e-9)


@pytest.mark.parametrize("height", [360, 1080, 1440, 2160])
def test_the_picture_at_the_target_grows_with_the_window(height: int) -> None:
    """Perspective: the picture's height at the target's distance; orthographic: its half-height. Both scale by
    height / 720, so a pixel covers as much of the world there as at 720."""
    s = height / VIEW_SCALE_LINES
    pitch, fov, distance = OUTDOOR
    for ortho in (False, True):
        before, after = Camera(pitch, fov, distance, ortho), _scaled(pitch, fov, distance, ortho, height)
        span = [2 * c.distance * math.tan(math.radians(c.fov) / 2) for c in (before, after)]
        assert span[1] / span[0] == pytest.approx(s, rel=1e-9)
        assert span[1] / height == pytest.approx(span[0] / VIEW_SCALE_LINES, rel=1e-9), "metres per pixel kept"


@pytest.mark.parametrize("ortho", [False, True], ids=["perspective", "ortho"])
def test_the_picking_ray_agrees_with_the_drawn_picture(ortho: bool) -> None:
    """ray() (mouse picking, the follow's floor fit) and view_projection() (what is drawn, screen_pick's last_vp) read
    the same scaled lens: a point picked at an NDC projects back to it, and at 1080 lines the ray through the picture's
    edge meets the target's plane 1.5x as far from the centre as at 720."""
    pitch, fov, distance = OUTDOOR
    small, big = _scaled(pitch, fov, distance, ortho, 720), _scaled(pitch, fov, distance, ortho, 1080)
    for cam in (small, big):
        cam.target = (20.0, 16.0, 0.0)
        for nx, ny in ((-0.9, -0.7), (0.0, 0.0), (0.6, 0.95), (1.0, -1.0)):
            assert _ndc(cam, _floor_hit(cam, nx, ny)) == pytest.approx((nx, ny), abs=1e-6)
    # Along the picture's horizontal middle, the target's plane is the floor: the half-width there scales exactly.
    reach = [abs(_floor_hit(c, 1.0, 0.0)[0] - c.target[0]) for c in (small, big)]
    assert reach[1] / reach[0] == pytest.approx(1.5, rel=1e-9)


def test_the_follow_cameras_probes_see_the_scaled_picture() -> None:
    """fit_view (_fit_floor's rays, keep_shown, _shows) copy the camera's lens: with the 1080-line lens the picture of
    a bounded room's floor is 1.5x as wide across its middle and still kept inside the room, and a player at its edge still kept in it."""
    pitch, fov, distance = OUTDOOR
    bounds = (0.0, 0.0, 64.0, 48.0)
    head = 1.5 / math.cos(math.radians(pitch))
    widths = []
    for height in (720, 1080):
        cam = _scaled(pitch, fov, distance, False, height)
        goal = fit_view(cam, (2.0, 2.0, 0.8), 0.0, bounds, ASPECT)
        cam.target = goal
        corners = [_floor_hit(cam, nx, ny) for nx in (-1.0, 1.0) for ny in (-1.0, 1.0)]
        assert min(p[0] for p in corners) >= -1e-6 and min(p[1] for p in corners) >= -1e-6, (height, goal)
        widths.append(_floor_hit(cam, 1.0, 0.0)[0] - _floor_hit(cam, -1.0, 0.0)[0])  # (across its middle row)
        body = [(0.4 + dx, 24.0, z) for dx in (-0.5, 0.5) for z in (0.0, head)]
        kept = fit_view(cam, (0.4, 24.0, 0.8), 0.0, bounds, ASPECT, keep=body)
        cam.target = kept
        assert all(max(map(abs, _ndc(cam, p))) <= 0.9 + 1e-6 for p in body), height
        assert keep_shown(cam, kept, kept, body, ASPECT) == kept
    assert widths[1] / widths[0] == pytest.approx(1.5, rel=1e-6)
    # The fitted target differs: the 720 lens's answer would leave the bigger picture past the room's west edge.
    small, big = (_scaled(pitch, fov, distance, False, h) for h in (720, 1080))
    assert fit_view(big, (2.0, 2.0, 0.8), 0.0, bounds, ASPECT)[0] > fit_view(small, (2.0, 2.0, 0.8), 0.0, bounds,
                                                                              ASPECT)[0]


def test_the_setting_is_validated_and_off_by_default() -> None:
    assert parse_hd2d({}).camera.view_scale == "fixed"
    assert parse_hd2d({"camera": {"view_scale": "window"}}).camera.view_scale == "window"
    for bad in ("Window", "scaled", 1.5, True, None):
        with pytest.raises(Hd2dSettingsError, match="camera.view_scale"):
            parse_hd2d({"camera": {"view_scale": bad}})
    with pytest.raises(Hd2dSettingsError, match="camera.view_scale"):
        parse_hd2d({"camera": {"view_scale": "zoom"}}, lenient=True)


def test_the_room_edit_sets_it_and_presets_keep_it() -> None:
    scene, _map, _skeleton = ops.make_hd2d_room({"name": "Field", "entities": []}, "packs/p/scenes/field.json", 40, 30)
    assert ops.hd2d_camera_of(scene)["view_scale"] == "fixed"
    assert "view_scale" not in scene["settings"]["hd2d"]["camera"], "new rooms are written as before"
    on = ops.set_hd2d_camera(scene, view_scale="window")
    assert on["settings"]["hd2d"]["camera"]["view_scale"] == "window"
    assert ops.hd2d_camera_of(ops.set_hd2d_camera(on, preset="wide"))["view_scale"] == "window"
    assert ops.hd2d_camera_of(ops.set_hd2d_camera(on, view_scale="fixed"))["view_scale"] == "fixed"
    with pytest.raises(ops.OpError, match="view_scale"):
        ops.set_hd2d_camera(scene, view_scale="big")


def _dof_stand_in(view_scale: str) -> Any:
    dof = DepthOfField(enabled=True)
    stand_in = SimpleNamespace(settings=SimpleNamespace(depth_of_field=dof, camera=SimpleNamespace(view_scale=view_scale)),
                               dof_preview=False, dof_status=lambda: ("on", None), _dof_pass=object(),
                               dof_focus=lambda cam, game: (10.0, 0.5), last_dof=None)
    return stand_in


def test_the_depth_of_field_blurs_the_worlds_pixels_alike_at_any_window_height() -> None:
    """Its most blur is in pixels of a 720-line picture; with view_scale "window" a 1080-line window's world pixels are
    a 720-line picture's, so the blur stays that many pixels. "fixed": scaled with the picture, as before."""
    cam = Camera(*OUTDOOR, False)
    on = Hd2dRenderer._dof_frame(_dof_stand_in("window"), cam, True, (1920, 1080))
    off = Hd2dRenderer._dof_frame(_dof_stand_in("fixed"), cam, True, (1920, 1080))
    dof = DepthOfField(enabled=True)
    assert on is not None and off is not None
    assert on["radius"] == pytest.approx(blur_radius(dof, 720))
    assert off["radius"] == pytest.approx(blur_radius(dof, 1080))


def _backdrop_span(view_scale: str, game_fov: float) -> float:
    program: dict[str, Any] = {}
    texture = SimpleNamespace(width=1280, height=720, use=lambda unit: None)
    camera = Camera(30.0, game_fov, 53.5, False)
    stand_in = SimpleNamespace(
        settings=SimpleNamespace(backdrop=SimpleNamespace(span=None, horizon=None, tint=(1.0, 1.0, 1.0)),
                                 camera=SimpleNamespace(pitch=30.0, fov=12.0, view_scale=view_scale), sky=(0, 0, 0)),
        camera=camera, _backdrop_frame=lambda: (program, texture), _blit=SimpleNamespace(render=lambda p: None),
        ctx=SimpleNamespace(enabled_only=contextlib.nullcontext), draw_calls=0)
    Hd2dRenderer._draw_backdrop(stand_in, camera, ASPECT)
    return math.degrees(program["u_span"])


def test_a_default_backdrop_fills_the_window_it_is_drawn_in() -> None:
    """A backdrop without a span spans the game camera's view: with view_scale "window", the view at this window's
    height (its picture still fills the screen); "fixed", the authored camera's, as before."""
    from engine.hd2d.backdrop import default_span

    wide = window_fov(12.0, 1080)
    assert _backdrop_span("window", wide) == pytest.approx(default_span(30.0, wide))
    assert _backdrop_span("fixed", wide) == pytest.approx(default_span(30.0, 12.0))
    assert _backdrop_span("window", wide) > _backdrop_span("fixed", wide) * 1.4
