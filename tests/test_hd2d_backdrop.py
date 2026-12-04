"""E42 (#806): an HD-2D room's distant backdrop (``settings.hd2d.backdrop``; engine.hd2d.backdrop), without a GPU: what
the block means and refuses (naming the key), what is stored, where a view direction meets the picture (by default
its width the game camera's view across and its middle row at the view's centre, so a 16:9 picture fills the game's
screen; square texels on screen; turning scrolls it and wraps; an own horizon row on the world's horizon; a camera
tilted at run time leaves it in place), the room edit Studio and AIs share, and
(integration) the AI's checked edit naming a picture that must exist in the project."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest

from engine import authoring
from engine import project_ops as ops
from engine.hd2d.backdrop import Backdrop, BackdropError, default_span, layout, parse_backdrop, stored, texel, view_direction
from engine.hd2d.renderer import Camera
from engine.hd2d.settings import Hd2dSettingsError, parse_hd2d

ROOM: dict[str, Any] = {"settings": {"hd2d": {"structures": [], "camera": {"pitch": 30}}}, "entities": []}
SIZE = (256, 144)  # a picture 16:9
GAME = 16 / 9
CAMERAS = ((30.0, 12.0), (55.0, 12.0), (35.0, 12.0), (40.0, 12.0), (10.0, 30.0), (26.0, 12.0))  # presets, Studio's


def _half(fov: float) -> tuple[float, float]:
    h = math.tan(math.radians(fov) / 2)
    return h * GAME, h


def _at(pitch: float, fov: float, ndc: tuple[float, float], yaw: float = 0.0, ortho: bool = False
        ) -> tuple[float, float, float]:
    cam = Camera(pitch, fov, 15.0, ortho, yaw=yaw)
    cam.target = (12.0, 8.0, 0.5)  # (where it looks never matters: the picture is infinitely far)
    return view_direction(cam.basis(), _half(fov), ndc)


@pytest.mark.fast
def test_no_block_is_off_and_the_defaults_follow_the_game_camera() -> None:
    assert parse_backdrop(None) is None and parse_hd2d({}).backdrop is None
    b = parse_backdrop({"image": "assets\\backdrops\\coast.png"})
    assert b == Backdrop("assets/backdrops/coast.png", None, None, (1.0, 1.0, 1.0))
    full = parse_backdrop({"image": "a.png", "span": 90, "horizon": -0.3, "tint": "#ff8000"})
    assert full == Backdrop("a.png", 90.0, -0.3, (1.0, 128 / 255, 0.0)) and isinstance(full.span, float)
    assert parse_backdrop({"image": "a.png", "span": 2}) == parse_backdrop({"image": "a.png", "span": 2.0})
    assert parse_backdrop({"image": "a.png", "span": 360})  # (a full turn: allowed)
    assert parse_hd2d({"backdrop": {"image": "a.png"}}).backdrop == Backdrop("a.png")


@pytest.mark.fast
@pytest.mark.parametrize("raw, key", [
    ("a.png", "must be an object"), ({"span": 20}, "backdrop.image"), ({"image": "/abs.png"}, "backdrop.image"),
    ({"image": "C:/x.png"}, "backdrop.image"), ({"image": "../x.png"}, "backdrop.image"),
    ({"image": "a.png", "span": 0}, "backdrop.span"), ({"image": "a.png", "span": -5}, "backdrop.span"),
    ({"image": "a.png", "span": 360.5}, "backdrop.span"), ({"image": "a.png", "span": True}, "backdrop.span"),
    ({"image": "a.png", "span": "wide"}, "backdrop.span"), ({"image": "a.png", "span": float("inf")}, "backdrop.span"),
    ({"image": "a.png", "horizon": 11}, "backdrop.horizon"), ({"image": "a.png", "horizon": -10.5}, "backdrop.horizon"),
    ({"image": "a.png", "horizon": float("nan")}, "backdrop.horizon"), ({"image": "a.png", "tint": "red"}, "backdrop.tint"),
    ({"image": "a.png", "tint": 7}, "backdrop.tint"), ({"image": "a.png", "repeat": 2}, "unknown keys: repeat"),
])
def test_a_bad_block_is_refused_naming_the_key_and_set_aside_when_playing(raw: Any, key: str) -> None:
    with pytest.raises(BackdropError, match=key.replace(".", r"\.")):
        parse_backdrop(raw)
    with pytest.raises(Hd2dSettingsError, match="settings.hd2d.backdrop"):
        parse_hd2d({"backdrop": raw})
    played = parse_hd2d({"backdrop": raw, "sky": "#102030"}, lenient=True)  # (the room stands, the sky colour shown)
    assert played.backdrop is None and "settings.hd2d.backdrop" in (played.backdrop_error or "")
    assert played.sky == (0x10 / 255, 0x20 / 255, 0x30 / 255)


@pytest.mark.fast
def test_only_what_the_room_sets_is_stored() -> None:
    assert stored(None) is None
    assert stored(parse_backdrop({"image": "a.png", "tint": "#FFFFFF"})) == {"image": "a.png"}
    raw = {"image": "a.png", "span": 40.0, "horizon": 0.65, "tint": "#203040"}
    assert stored(parse_backdrop(raw)) == raw


@pytest.mark.fast
@pytest.mark.parametrize("pitch, fov", CAMERAS)
def test_the_default_span_is_the_game_view_across_so_the_width_fills_the_screen(pitch: float, fov: float) -> None:
    span, horizon = layout(Backdrop("a.png"), SIZE, pitch, fov)
    assert span == pytest.approx(default_span(pitch, fov))
    for edge in (-1.0, 1.0):  # (the middle row's ends: the picture's left and right edges, where they meet)
        d = _at(pitch, fov, (edge, 0.0))
        assert 2 * abs(math.degrees(math.atan2(d[0], d[1]))) == pytest.approx(span)
        hit = texel(d, SIZE, span, horizon)
        assert hit is not None and min(hit[0], 1.0 - hit[0]) == pytest.approx(0.0, abs=1e-9), (edge, hit)
    assert default_span(30.0, 12.0) == pytest.approx(24.35, abs=0.01)  # (the outdoor preset: about 24 degrees)
    assert layout(Backdrop("a.png", span=50.0), SIZE, pitch, fov)[0] == 50.0  # (the room's own)


@pytest.mark.fast
@pytest.mark.parametrize("pitch, fov", CAMERAS)
def test_by_default_the_middle_row_is_the_view_s_centre_and_a_16_9_picture_fills_the_game_screen(
        pitch: float, fov: float) -> None:
    span, horizon = layout(Backdrop("a.png"), SIZE, pitch, fov)
    centre = texel(_at(pitch, fov, (0.0, 0.0)), SIZE, span, horizon)
    assert centre is not None and centre == pytest.approx((0.5, 0.5))  # (north; the middle row)
    # (the screen's middle column, top to bottom: on the picture but for a sliver at an edge, Mercator rows growing
    # away from the horizon: 2% at the bottom at the outdoor preset, 5% at the indoor one; the top's row is 0 to 2%)
    rows = [texel(_at(pitch, fov, (0.0, (i + 0.5) / 500 * 2 - 1)), SIZE, span, horizon) for i in range(500)]
    shown = [r is not None for r in rows]
    assert sum(shown) >= 0.94 * len(rows) and all(shown[len(rows) // 10:-len(rows) // 10]), sum(shown)
    ends = [r[1] for r in (rows[0], rows[-1]) if r is not None]
    assert all(t > 0.96 or t < 0.04 for t in ends), ends  # (where an edge is on it, it is the picture's edge row)
    level = texel((0.0, 1.0, 0.0), SIZE, span, horizon)  # (the world's horizon: above the picture's middle)
    assert level is None or level[1] < 0.5
    own = layout(Backdrop("a.png", horizon=0.2), SIZE, pitch, fov)
    hit = texel((0.3, 1.0, 0.0), SIZE, *own)
    assert own[1] == 0.2 and hit is not None and hit[1] == pytest.approx(0.2)  # (an own horizon: on the horizon)


@pytest.mark.fast
@pytest.mark.parametrize("pitch, fov", CAMERAS)
def test_texels_are_square_on_screen_at_the_view_s_centre(pitch: float, fov: float) -> None:
    """Mercator rows (asinh of the slope): one screen pixel right and one up move as many texel widths as heights."""
    span, horizon = layout(Backdrop("a.png"), SIZE, pitch, fov)
    eps = 1e-4
    c = texel(_at(pitch, fov, (0.0, 0.0)), SIZE, span, horizon)
    r = texel(_at(pitch, fov, (eps, 0.0)), SIZE, span, horizon)
    up = texel(_at(pitch, fov, (0.0, eps * GAME)), SIZE, span, horizon)  # (the same screen distance: the aspect)
    assert c is not None and r is not None and up is not None
    across, down = (r[0] - c[0]) * SIZE[0], (c[1] - up[1]) * SIZE[1]
    assert down / across == pytest.approx(1.0, abs=2e-3), (across, down)


@pytest.mark.fast
def test_turning_scrolls_it_one_span_a_picture_and_it_wraps() -> None:
    def u(yaw_deg: float, span: float) -> float:
        hit = texel((math.sin(math.radians(yaw_deg)), math.cos(math.radians(yaw_deg)), 0.0), (64, 16), span, 0.5)
        assert hit is not None
        return hit[0]

    assert u(0, 360) == pytest.approx(0.5) and u(90, 360) == pytest.approx(0.75) and u(-90, 360) == pytest.approx(0.25)
    assert u(10, 360) - u(0, 360) == pytest.approx(10 / 360) and u(10, 40) - u(0, 40) == pytest.approx(10 / 40)
    assert u(179.9, 360) == pytest.approx(1.0, abs=1e-3) and u(-179.9, 360) == pytest.approx(0.0, abs=1e-3)
    assert u(45, 90) == pytest.approx(0.0) and u(90, 90) == pytest.approx(0.5)  # (every span round: the picture again)
    assert all(0.0 <= u(a, s) < 1.0 for a in range(-720, 721, 7) for s in (24.3, 90.0, 360.0))


@pytest.mark.fast
@pytest.mark.parametrize("ortho", [False, True])
def test_the_world_s_horizon_reads_the_horizon_row_at_any_pitch_and_a_yaw_turns_it(ortho: bool) -> None:
    for pitch in (8.0, 26.0, 32.0, 55.0):
        level = math.tan(math.radians(pitch)) / _half(12.0)[1]  # (where the horizon is on screen, perhaps off it)
        d = _at(pitch, 12.0, (0.3, level), ortho=ortho)
        assert d[2] == pytest.approx(0.0, abs=1e-9)
        hit = texel(d, SIZE, 30.0, 0.6)
        assert hit is not None and hit[1] == pytest.approx(0.6, abs=1e-9)
    hit = texel(_at(26.0, 12.0, (0.0, 0.0), yaw=90.0, ortho=ortho), SIZE, 360.0, 0.0)
    assert hit is not None and hit[0] == pytest.approx(0.75)
    assert texel((0.0, 0.0, 1.0), SIZE, 30.0, 0.5) is None and texel((0.0, 0.0, -1.0), SIZE, 30.0, 0.5) is None


@pytest.mark.fast
def test_it_stays_where_the_authored_camera_put_it_when_the_game_tilts_the_camera_up() -> None:
    """Saltwake's reveal: the room's camera is authored at 30 degrees, the game lowers it to 26 at run time. The
    picture keeps its place in the world: the view's centre now reads a row nearer its top, still on the picture."""
    span, horizon = layout(Backdrop("a.png"), SIZE, 30.0, 12.0)
    authored = texel(_at(30.0, 12.0, (0.0, 0.0)), SIZE, span, horizon)
    reveal = texel(_at(26.0, 12.0, (0.0, 0.0)), SIZE, span, horizon)
    assert authored is not None and reveal is not None and 0.0 < reveal[1] < authored[1] == pytest.approx(0.5)
    assert horizon != layout(Backdrop("a.png"), SIZE, 26.0, 12.0)[1]  # (placed by the authored pitch, not the live one)


@pytest.mark.fast
def test_the_room_edit_turns_it_on_tunes_it_resets_and_turns_it_off() -> None:
    on = ops.set_hd2d_backdrop(ROOM, image="assets/backdrops/coast.png")
    assert on["settings"]["hd2d"]["backdrop"] == {"image": "assets/backdrops/coast.png"} and "backdrop" not in \
        ROOM["settings"]["hd2d"]
    tuned = ops.set_hd2d_backdrop(on, span=40, horizon=0.6, tint="#c0a080")
    assert tuned["settings"]["hd2d"]["backdrop"] == {"image": "assets/backdrops/coast.png", "span": 40.0,
                                                     "horizon": 0.6, "tint": "#c0a080"}
    moved = ops.set_hd2d_backdrop(tuned, image="assets/backdrops/dusk.png", span=None)
    assert moved["settings"]["hd2d"]["backdrop"] == {"image": "assets/backdrops/dusk.png", "horizon": 0.6,
                                                     "tint": "#c0a080"}
    off = ops.set_hd2d_backdrop(moved, image=None)
    assert off == ROOM


@pytest.mark.fast
@pytest.mark.parametrize("room, change, message", [
    (ROOM, {"span": 20}, "no backdrop: choose its image first"),
    ({"settings": {}, "entities": []}, {"image": "a.png"}, "isn't an HD-2D room"),
    (ROOM, {"image": "a.png", "span": 0}, "backdrop.span"),
    (ROOM, {"image": "../a.png"}, "backdrop.image"),
    (ROOM, {"image": None, "span": 20}, "nothing to set"),
])
def test_the_room_edit_refuses_what_can_t_be_used(room: Any, change: dict, message: str) -> None:
    with pytest.raises(ops.OpError, match=message):
        ops.set_hd2d_backdrop(room, **change)


@pytest.mark.fast
def test_a_broken_block_can_be_repaired_and_the_review_says_what_changed() -> None:
    broken = json.loads(json.dumps(ROOM))
    broken["settings"]["hd2d"]["backdrop"] = {"image": 5}
    fixed = ops.set_hd2d_backdrop(broken, image="a.png")
    assert fixed["settings"]["hd2d"]["backdrop"] == {"image": "a.png"}
    tuned = ops.set_hd2d_backdrop(fixed, span=30, tint="#808080")
    lines = authoring.summarize({"rooms": {"r": ROOM}}, {"rooms": {"r": tuned}})
    assert any("backdrop a.png (span 30, tint #808080)" in line for line in lines), lines
    lines = authoring.summarize({"rooms": {"r": tuned}}, {"rooms": {"r": ROOM}})
    assert any("backdrop off" in line for line in lines), lines
    described = next(d for d in authoring.describe() if d["op"] == "set_hd2d_backdrop")
    assert [p["name"] for p in described["params"]] == ["room", "image", "span", "horizon", "tint"]


@pytest.mark.integration
def test_an_ai_sets_a_backdrop_only_from_a_picture_in_the_project(tmp_path: Path) -> None:
    from PIL import Image

    from engine.project_scaffold import create_project
    from engine.studio_project import Project

    root = tmp_path / "game"
    create_project(root, "Game", template_id="hd2d_rpg")
    (root / "assets" / "backdrops").mkdir(parents=True)
    Image.new("RGBA", (64, 16), (40, 80, 120, 255)).save(root / "assets" / "backdrops" / "coast.png")
    (root / "assets" / "backdrops" / "notes.png").write_text("not a picture", encoding="utf-8")
    project = Project(root, json.loads((root / "config.json").read_text(encoding="utf-8"))["world_file"])
    room = project.current
    before = project.scene(room)
    for image, message in (("assets/backdrops/gone.png", "There is no image"),
                           ("assets/backdrops/notes.png", "can't be read as a picture"),
                           ("../outside.png", "must stay inside the project")):
        with pytest.raises(authoring.ChangeError, match=message):
            authoring.apply(project, [{"op": "set_hd2d_backdrop", "room": room, "image": image}])
    assert project.scene(room) == before
    authoring.apply(project, [{"op": "set_hd2d_backdrop", "room": room, "image": "assets/backdrops/coast.png",
                               "horizon": 0.6}])
    assert project.scene(room)["settings"]["hd2d"]["backdrop"] == {"image": "assets/backdrops/coast.png",
                                                                   "horizon": 0.6}
    authoring.apply(project, [{"op": "set_hd2d_backdrop", "room": room, "image": None}])
    assert project.scene(room) == before
