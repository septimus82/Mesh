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
    HORIZON_MARGIN,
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
        assert window_fov(fov, VIEW_SCALE_LINES) == fov  # (exactly: a window room at 720 is the fixed one)
        assert window_fov(fov, VIEW_SCALE_LINES, pitch=30.0) == fov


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


def _stand_in(view_scale: str, height: int, **more: Any) -> Any:
    """What Hd2dRenderer.view_spread reads: the room's camera (the outdoor recipe) and the game camera after a frame
    ``height`` lines tall (draw() sets its lens), plus ``more``."""
    pitch, fov, distance = OUTDOOR
    lens = window_fov(fov, height, pitch) if view_scale == "window" else fov
    stand_in = SimpleNamespace(camera=Camera(pitch, lens, distance, False),
                               settings=SimpleNamespace(camera=SimpleNamespace(view_scale=view_scale, fov=fov, pitch=pitch,
                                                                               ortho=False)), **more)
    stand_in.view_spread = lambda game: Hd2dRenderer.view_spread(stand_in, game)
    return stand_in


def _dof_stand_in(view_scale: str) -> Any:
    stand_in = _stand_in(view_scale, 1080, dof_preview=False, dof_status=lambda: ("on", None), _dof_pass=object(),
                         dof_focus=lambda cam, game: (10.0, 0.5), last_dof=None)
    stand_in.settings.depth_of_field = DepthOfField(enabled=True)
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


def test_the_depth_of_field_in_studios_view_is_the_authored_one() -> None:
    """Studio's camera (game False): the blur scales with its canvas, as before, whatever the room's view_scale."""
    stand_in = _dof_stand_in("window")
    stand_in.dof_preview = True
    frame = Hd2dRenderer._dof_frame(stand_in, Camera(*OUTDOOR, False), False, (1920, 1080))
    assert frame is not None and frame["radius"] == pytest.approx(blur_radius(DepthOfField(enabled=True), 1080))


def test_a_widened_perspective_lens_stops_short_of_the_horizon() -> None:
    """Past the horizon the floor has no far edge (the top rays never meet it) and _fit_floor can't keep the room's
    bounds: the lens widens until its top edge is HORIZON_MARGIN below the horizon, then stops. Orthographic: no
    horizon, no limit. A lens already past it as authored is never narrowed."""
    for height in (1800, 2160, 4320):
        assert window_fov(30.0, height, pitch=32.0) == pytest.approx(2 * (32.0 - HORIZON_MARGIN))
    assert window_fov(30.0, 1440, pitch=32.0) == pytest.approx(window_fov(30.0, 1440))  # (below the limit: as before)
    assert window_fov(30.0, 2160) > 2 * 32.0  # orthographic
    assert window_fov(30.0, 1080, pitch=10.0) == pytest.approx(30.0)  # (authored past the horizon: kept, not widened)


@pytest.mark.parametrize("height", [720, 1440, 1800, 2160])
def test_a_bounded_room_holds_at_every_window_height(height: int) -> None:
    """Mesh's default lens (pitch 32, fov 30) in a 24 x 16 m bounded room, the player in its south-west corner: the
    picture is wider than the room at every height here, so it is centred across the room (before the limit, at 1800
    and 2160 lines the top rays passed the horizon and the bounds were dropped: the goal came back unchanged)."""
    camera = Camera(32.0, window_fov(30.0, height, pitch=32.0), 15.0, False)
    bounds, goal = (0.0, 0.0, 24.0, 16.0), (1.0, 1.0, 0.8)
    fitted = fit_view(camera, goal, 0.0, bounds, ASPECT)
    assert fitted != goal
    assert fitted[0] == pytest.approx(12.0), "centred across the room"
    camera.target = fitted
    assert all(_floor_hit(camera, nx, ny)[2] == 0.0 for nx in (-1.0, 1.0) for ny in (-1.0, 1.0))
    assert all(camera.ray(nx, 1.0, ASPECT)[1][2] < 0.0 for nx in (-1.0, 1.0)), "the top corners meet the floor"


def _rain_covers(camera: Camera, area: tuple[float, float, float], tiles: int, nx: float, ny: float) -> bool:
    """Whether the weather's box (box_for_3d about the camera's target, as ParticleLayer.draw_3d places it), drawn as
    ``tiles`` x ``tiles`` copies, holds some of the ray through (nx, ny) between the ground and the box's top."""
    from engine.scene_particles import box_for_3d

    (x0, y0, z0), (w, d, h) = box_for_3d(camera.target, camera.pitch, area, 0.0)
    x0, y0, w, d = x0 - (tiles - 1) / 2 * w, y0 - (tiles - 1) / 2 * d, w * tiles, d * tiles
    origin, ray = camera.ray(nx, ny, ASPECT)
    for i in range(41):
        z = z0 + h * i / 40
        t = (z - origin[2]) / ray[2]
        x, y = origin[0] + ray[0] * t, origin[1] + ray[1] * t
        if x0 + 1.5 <= x <= x0 + w - 1.5 and y0 + 1.5 <= y <= y0 + d - 1.5:  # (inside its faded 1.5 m edge)
            return True
    return False


@pytest.mark.parametrize("height", [1080, 1440, 2160])
def test_weather_fills_a_bigger_window(height: int) -> None:
    """The outdoor recipe's camera in a window room, rain's 30 x 34 x 12 m box: drawn once it leaves the picture's top
    corners bare from 1440 lines (the whole top row at 2160); drawn as box_tiles(view spread) copies a side, every
    point of the picture has rain."""
    from engine.scene_particles import PRESETS, box_tiles

    stand_in = _stand_in("window", height)
    camera, spread = stand_in.camera, stand_in.view_spread(True)
    assert spread == pytest.approx(height / VIEW_SCALE_LINES)
    camera.target = (40.0, 40.0, 0.8)
    area = PRESETS["rain"].area
    grid = [(nx / 4, ny / 4) for nx in range(-4, 5) for ny in range(-4, 5)]
    assert all(_rain_covers(camera, area, box_tiles(spread), nx, ny) for nx, ny in grid)
    if height >= 1440:
        assert not all(_rain_covers(camera, area, 1, nx, ny) for nx, ny in grid), "one box falls short"
    assert box_tiles(Hd2dRenderer.view_spread(_stand_in("fixed", height), True)) == 1, "fixed rooms: one box"
    assert box_tiles(_stand_in("window", height).view_spread(False)) == 1, "Studio's camera: one box"
    assert [box_tiles(s) for s in (1.0, 1.0 + 1e-9, 1.01, 2.0, 2.5, 3.0)] == [1, 1, 2, 2, 3, 3]


def test_tiled_boxes_are_one_seamless_pattern() -> None:
    """ParticleLayer._draw draws an effect's box as tiles x tiles copies a box apart, centred on it; each fades only at
    the sides on the outside (where they meet, the copies continue one another's repeating pattern)."""
    from engine.scene_particles import ParticleLayer

    calls: list[dict[str, Any]] = []
    prog: dict[str, Any] = {}

    class _Geometry:
        def render(self, program: Any, instances: int) -> None:
            calls.append({"min": program["u_box_min"], "fade": program["u_fade"], "n": instances})

    layer = SimpleNamespace(program=prog, time=0.0, texture=SimpleNamespace(use=lambda unit: None), probe=False,
                            effects=[SimpleNamespace(count=7)], enabled=[True], geometries=[_Geometry()],
                            uniforms=[{}], shelter=True, draw_calls=0)
    box = ((10.0, 20.0, 0.0), (30.0, 40.0, 12.0))
    for tiles in (1, 2, 3):
        calls.clear()
        ParticleLayer._draw(layer, (0.0,) * 16, [box], (1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (1.0, 1.0, 1.0), flat=False,
                            tiles=tiles)
        assert layer.draw_calls == len(calls) == tiles * tiles and all(c["n"] == 7 for c in calls)
        xs, ys = sorted({c["min"][0] for c in calls}), sorted({c["min"][1] for c in calls})
        assert [x1 - x0 for x0, x1 in zip(xs, xs[1:])] == [30.0] * (tiles - 1)  # side by side
        assert (xs[0] + xs[-1] + 30.0) / 2 == pytest.approx(25.0) and (ys[0] + ys[-1] + 40.0) / 2 == pytest.approx(40.0)
        for c in calls:
            west, south = c["min"][0] == xs[0], c["min"][1] == ys[0]
            east, north = c["min"][0] == xs[-1], c["min"][1] == ys[-1]
            assert c["fade"] == (float(west), float(south), float(east), float(north)), (tiles, c)
        assert calls[0]["min"][2] == 0.0


def test_bloom_glows_keep_their_size_in_the_world() -> None:
    """The bloom chain is BASE_HEIGHT x the view spread tall in a window room (as many texels to the metre as the
    authored view's at any height), BASE_HEIGHT in a fixed room or Studio's view (a share of the picture, as before)."""
    from engine.hd2d.bloom import BASE_HEIGHT, LEVELS, level_sizes

    seen: list[int] = []
    bloom_pass = SimpleNamespace(render=lambda *a, base_height, **k: seen.append(base_height) or SimpleNamespace(size=(1, 1)),
                                 passes=0)
    for scale, game, expect in (("window", True, 540), ("fixed", True, BASE_HEIGHT), ("window", False, BASE_HEIGHT)):
        stand_in = _stand_in(scale, 1080, last_haze=None, _blit=None, _fbo_parts=[None, None])
        stand_in.settings.bloom = None
        Hd2dRenderer._bloom_render(stand_in, (bloom_pass, None), stand_in.camera, game)
        assert seen[-1] == expect, (scale, game)
    wide, small = level_sizes((1920, 1080), 540), level_sizes((1280, 720))
    assert len(wide) == len(small) == LEVELS
    # every level: as many texels to the picture's pixel x the view spread, i.e. the same texels to the metre
    assert [h * 1.5 for _w, h in small][:3] == [h for _w, h in wide][:3]
