"""E42 (#806): an HD-2D room's distant backdrop (``settings.hd2d.backdrop``; engine.hd2d.backdrop), without a GPU: what
the block means and refuses (naming the key), what is stored, where a view direction meets the picture (turning
scrolls it and wraps, tilting keeps its horizon row on the world's horizon), the room edit Studio and AIs share, and
(integration) the AI's checked edit naming a picture that must exist in the project."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest

from engine import authoring
from engine import project_ops as ops
from engine.hd2d.backdrop import Backdrop, BackdropError, parse_backdrop, stored, texel, view_direction
from engine.hd2d.renderer import Camera
from engine.hd2d.settings import Hd2dSettingsError, parse_hd2d

ROOM: dict[str, Any] = {"settings": {"hd2d": {"structures": [], "camera": {"pitch": 30}}}, "entities": []}
SIZE = (256, 64)  # a picture 4:1


@pytest.mark.fast
def test_no_block_is_off_and_the_defaults_are_one_turn_the_middle_row_and_white() -> None:
    assert parse_backdrop(None) is None and parse_hd2d({}).backdrop is None
    b = parse_backdrop({"image": "assets\\backdrops\\coast.png"})
    assert b == Backdrop("assets/backdrops/coast.png", 1, 0.5, (1.0, 1.0, 1.0))
    full = parse_backdrop({"image": "a.png", "repeat": 3, "horizon": 0.7, "tint": "#ff8000"})
    assert full == Backdrop("a.png", 3, 0.7, (1.0, 128 / 255, 0.0))
    assert parse_hd2d({"backdrop": {"image": "a.png"}}).backdrop == Backdrop("a.png")


@pytest.mark.fast
@pytest.mark.parametrize("raw, key", [
    ("a.png", "must be an object"), ({"repeat": 2}, "backdrop.image"), ({"image": "/abs.png"}, "backdrop.image"),
    ({"image": "C:/x.png"}, "backdrop.image"), ({"image": "../x.png"}, "backdrop.image"),
    ({"image": "a.png", "repeat": 0}, "backdrop.repeat"), ({"image": "a.png", "repeat": 65}, "backdrop.repeat"),
    ({"image": "a.png", "repeat": 1.5}, "backdrop.repeat"), ({"image": "a.png", "repeat": True}, "backdrop.repeat"),
    ({"image": "a.png", "horizon": -0.1}, "backdrop.horizon"), ({"image": "a.png", "horizon": 1.5}, "backdrop.horizon"),
    ({"image": "a.png", "horizon": float("nan")}, "backdrop.horizon"), ({"image": "a.png", "tint": "red"}, "backdrop.tint"),
    ({"image": "a.png", "tint": 7}, "backdrop.tint"), ({"image": "a.png", "layers": []}, "unknown keys: layers"),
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
def test_only_what_differs_from_the_defaults_is_stored() -> None:
    assert stored(None) is None
    assert stored(parse_backdrop({"image": "a.png", "repeat": 1, "horizon": 0.5, "tint": "#FFFFFF"})) == {"image": "a.png"}
    raw = {"image": "a.png", "repeat": 4, "horizon": 0.65, "tint": "#203040"}
    assert stored(parse_backdrop(raw)) == raw


@pytest.mark.fast
def test_north_is_the_pictures_middle_and_turning_clockwise_scrolls_it_and_wraps() -> None:
    def u(yaw_deg: float, repeat: int = 1) -> float:
        hit = texel((math.sin(math.radians(yaw_deg)), math.cos(math.radians(yaw_deg)), 0.0), SIZE, repeat, 0.5)
        assert hit is not None
        return hit[0]

    assert u(0) == pytest.approx(0.5) and u(90) == pytest.approx(0.75) and u(-90) == pytest.approx(0.25)
    assert u(10) - u(0) == pytest.approx(10 / 360)  # (a degree of yaw: a 360th of the picture at repeat 1)
    assert u(10, 3) - u(0, 3) == pytest.approx(30 / 360)  # (three copies round: three times as fast)
    assert u(179.9) == pytest.approx(1.0, abs=1e-3) and u(-179.9) == pytest.approx(0.0, abs=1e-3)  # (the seam: south)
    assert u(90, 2) == pytest.approx(0.0) and u(45, 2) == pytest.approx(0.75)  # (repeat 2: a copy each half turn)
    assert all(0.0 <= u(a, r) < 1.0 for a in range(-720, 721, 7) for r in (1, 2, 5))


@pytest.mark.fast
def test_the_horizon_row_is_level_and_rows_go_down_as_the_view_does_square_pixels() -> None:
    def t(elevation_deg: float, horizon: float = 0.5, repeat: int = 1) -> float | None:
        e = math.radians(elevation_deg)
        hit = texel((0.0, math.cos(e), math.sin(e)), SIZE, repeat, horizon)
        return None if hit is None else hit[1]

    assert t(0) == pytest.approx(0.5) and t(0, horizon=0.8) == pytest.approx(0.8)
    # (square pixels on a cylinder of radius width x repeat / 2 pi: below the horizon by its tan, in rows)
    radius = SIZE[0] / (2 * math.pi)
    assert t(-10) == pytest.approx(0.5 + radius * math.tan(math.radians(10)) / SIZE[1])
    assert t(10) == pytest.approx(0.5 - radius * math.tan(math.radians(10)) / SIZE[1])
    assert t(-10, repeat=2) - 0.5 == pytest.approx(2 * (t(-10) - 0.5))  # (twice the copies: twice the scale)
    assert t(60) is None and t(-60) is None  # (above and below the picture: the sky colour)
    assert texel((0.0, 0.0, 1.0), SIZE, 1, 0.5) is None and texel((0.0, 0.0, -1.0), SIZE, 1, 0.5) is None


@pytest.mark.fast
@pytest.mark.parametrize("ortho", [False, True])
def test_through_the_camera_the_horizon_stays_on_the_world_s_horizon_as_it_tilts(ortho: bool) -> None:
    """The point of the picture where the world's horizon is (perspective: tan(pitch) / tan(fov / 2) above the
    middle) reads the horizon row at any pitch; its middle reads north, and a yaw turns it."""
    aspect = 16 / 9
    for pitch in (8.0, 26.0, 32.0, 55.0):
        cam = Camera(pitch, 12.0, 15.0, ortho)
        cam.target = (12.0, 8.0, 0.5)  # (where it looks never matters: the picture is infinitely far)
        half_h = math.tan(math.radians(cam.fov) / 2)
        level = math.tan(math.radians(pitch)) / half_h
        d = view_direction(cam.basis(), (half_h * aspect, half_h), (0.3, level))
        assert d[2] == pytest.approx(0.0, abs=1e-9)  # (level on screen only below 26 degrees at fov 12: the maths alike)
        hit = texel(d, SIZE, 1, 0.6)
        assert hit is not None and hit[1] == pytest.approx(0.6, abs=1e-9)
        middle = texel(view_direction(cam.basis(), (half_h * aspect, half_h), (0.0, 0.0)), SIZE, 1, 0.0)
        assert middle is not None and middle[0] == pytest.approx(0.5) and middle[1] > 0.0  # (north; below the horizon)
    turned = Camera(26.0, 12.0, 15.0, ortho, yaw=90.0)
    hit = texel(view_direction(turned.basis(), (0.2, 0.1), (0.0, 0.0)), SIZE, 1, 0.5)
    assert hit is not None and hit[0] == pytest.approx(0.75)


@pytest.mark.fast
def test_the_room_edit_turns_it_on_tunes_it_resets_and_turns_it_off() -> None:
    on = ops.set_hd2d_backdrop(ROOM, image="assets/backdrops/coast.png")
    assert on["settings"]["hd2d"]["backdrop"] == {"image": "assets/backdrops/coast.png"} and "backdrop" not in \
        ROOM["settings"]["hd2d"]
    tuned = ops.set_hd2d_backdrop(on, repeat=4, horizon=0.6, tint="#c0a080")
    assert tuned["settings"]["hd2d"]["backdrop"] == {"image": "assets/backdrops/coast.png", "repeat": 4,
                                                     "horizon": 0.6, "tint": "#c0a080"}
    moved = ops.set_hd2d_backdrop(tuned, image="assets/backdrops/dusk.png", repeat=None)
    assert moved["settings"]["hd2d"]["backdrop"] == {"image": "assets/backdrops/dusk.png", "horizon": 0.6,
                                                     "tint": "#c0a080"}
    off = ops.set_hd2d_backdrop(moved, image=None)
    assert off == ROOM


@pytest.mark.fast
@pytest.mark.parametrize("room, change, message", [
    (ROOM, {"repeat": 2}, "no backdrop: choose its image first"),
    ({"settings": {}, "entities": []}, {"image": "a.png"}, "isn't an HD-2D room"),
    (ROOM, {"image": "a.png", "repeat": 0}, "backdrop.repeat"),
    (ROOM, {"image": "../a.png"}, "backdrop.image"),
    (ROOM, {"image": None, "repeat": 2}, "nothing to set"),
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
    tuned = ops.set_hd2d_backdrop(fixed, repeat=3, tint="#808080")
    lines = authoring.summarize({"rooms": {"r": ROOM}}, {"rooms": {"r": tuned}})
    assert any("backdrop a.png (repeat 3, tint #808080)" in line for line in lines), lines
    lines = authoring.summarize({"rooms": {"r": tuned}}, {"rooms": {"r": ROOM}})
    assert any("backdrop off" in line for line in lines), lines
    described = next(d for d in authoring.describe() if d["op"] == "set_hd2d_backdrop")
    assert [p["name"] for p in described["params"]] == ["room", "image", "repeat", "horizon", "tint"]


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
