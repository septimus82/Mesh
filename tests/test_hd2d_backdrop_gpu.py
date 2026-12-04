"""E42 (#806): an HD-2D room's distant backdrop in real frames (a hidden window): past the room's edge at a low pitch
every pixel shows the texel the maths (engine.hd2d.backdrop.texel) says, as the camera turns (across the seam too);
its transparent pixels, and above it, show the sky colour; without it the frame is the sky colour as before and the
room itself is drawn the same either way; the haze leaves it as it is while the depth stays the far plane; a picture
that can't be read leaves the sky colour, said; and its GPU objects go with it. GL-gated: MESH_GL_SMOKE=1."""

from __future__ import annotations

import math
import os
import sys
from pathlib import Path
from typing import Any, Iterator

import pytest

from engine import optional_arcade

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
]

REPO = Path(__file__).resolve().parents[1]
SKY = (255, 0, 255)
IMAGE = (64, 16)  # texel (x, y) is (4x, 16y, 200): each pixel of the frame says which texel it shows
CLEAR_ROWS = 2  # its top rows are transparent: the sky colour through them
GROUND_M = 8.0  # the room: 8 m square, the camera looking at its middle


@pytest.fixture(scope="module")
def window() -> Iterator[Any]:
    sys.path.insert(0, str(REPO / "tooling"))
    with pytest.MonkeyPatch.context() as env:  # (no_activate marks the process as automation: for this module only)
        env.setenv("MESH_AUTOMATION", "1")
        from hidden_windows import no_activate

        no_activate()  # hidden and never activated: no focus or keys taken from the person
        win = optional_arcade.arcade.Window(192, 108, "Mesh backdrop check", visible=False, vsync=False)
        try:
            yield win
        finally:
            win.close()


@pytest.fixture(scope="module")
def picture(tmp_path_factory: pytest.TempPathFactory) -> Path:
    from PIL import Image

    root = tmp_path_factory.mktemp("backdrop")
    img = Image.new("RGBA", IMAGE)
    img.putdata([(4 * x, 16 * y, 200, 0 if y < CLEAR_ROWS else 255) for y in range(IMAGE[1]) for x in range(IMAGE[0])])
    (root / "assets").mkdir()
    img.save(root / "assets" / "far.png")
    return root


def _renderer(window: Any, root: Path, **extra: Any) -> Any:
    from engine.hd2d.renderer import Hd2dRenderer
    from engine.hd2d.settings import parse_hd2d

    side = GROUND_M * 32
    raw = {"ground": {"from": [0, 0], "to": [side, side]}, "shadows": False, "sky": "#ff00ff", **extra}
    return Hd2dRenderer(window, parse_hd2d(raw), lambda rel: root / rel)


def _camera(yaw: float, pitch: float = 10.0) -> Any:
    from engine.hd2d.renderer import Camera

    cam = Camera(pitch, 30.0, 10.0, False, yaw=yaw)
    cam.target = (GROUND_M / 2, GROUND_M / 2, 0.0)
    return cam


def _expected(cam: Any, size: tuple[int, int], repeat: int, horizon: float) -> dict[tuple[int, int], Any]:
    """Per pixel (x, y bottom-up): "ground" (the room, or too near its edge to call), "sky", or the texel (col, row)."""
    from engine.hd2d.backdrop import texel, view_direction

    w, h = size
    half_h = math.tan(math.radians(cam.fov) / 2)
    eye, basis = cam.eye(), cam.basis()
    out: dict[tuple[int, int], Any] = {}
    for y in range(h):
        for x in range(w):
            d = view_direction(basis, (half_h * w / h, half_h), ((x + 0.5) / w * 2 - 1, (y + 0.5) / h * 2 - 1))
            if d[2] < 0:
                k = -eye[2] / d[2]
                gx, gy = eye[0] + d[0] * k, eye[1] + d[1] * k
                if -0.5 <= gx <= GROUND_M + 0.5 and -0.5 <= gy <= GROUND_M + 0.5:
                    out[(x, y)] = "ground"
                    continue
            hit = texel(d, IMAGE, repeat, horizon)
            if hit is None:
                out[(x, y)] = "sky"
                continue
            col, row = min(int(hit[0] * IMAGE[0]), IMAGE[0] - 1), min(int(hit[1] * IMAGE[1]), IMAGE[1] - 1)
            out[(x, y)] = "sky" if row < CLEAR_ROWS else (col, row)
    return out


def _pixels(data: bytes, size: tuple[int, int]) -> dict[tuple[int, int], tuple[int, int, int]]:
    w, h = size
    return {(x, y): tuple(data[(y * w + x) * 3:(y * w + x) * 3 + 3]) for y in range(h) for x in range(w)}


def _shown(px: tuple[int, int, int]) -> Any:
    if px == SKY:
        return "sky"
    return (round(px[0] / 4), round(px[1] / 16)) if px[2] == 200 else None


def _size(window: Any) -> tuple[int, int]:
    return tuple(int(v) for v in window.ctx.screen.size)  # type: ignore[return-value]


@pytest.mark.parametrize("yaw, repeat, horizon", [(0.0, 1, 0.5), (40.0, 1, 0.5), (180.0, 1, 0.5), (0.0, 3, 0.7),
                                                  (-75.0, 2, 0.3)])
def test_past_the_room_s_edge_each_pixel_shows_the_texel_the_maths_says(window: Any, picture: Path, yaw: float,
                                                                         repeat: int, horizon: float) -> None:
    renderer = _renderer(window, picture, backdrop={"image": "assets/far.png", "repeat": repeat, "horizon": horizon})
    try:
        size = _size(window)
        cam = _camera(yaw)
        got = _pixels(renderer.draw(read=True, camera=cam), size)
        want = _expected(cam, size, repeat, horizon)
        far = [p for p, e in want.items() if e != "ground"]
        texels = [p for p in far if want[p] != "sky"]
        assert len(texels) > 0.15 * len(got) and renderer.backdrop_error is None, (len(texels), renderer.backdrop_error)
        exact = sum(_shown(got[p]) == want[p] for p in far)
        near = sum(_shown(got[p]) == want[p] or (isinstance(_shown(got[p]), tuple) and isinstance(want[p], tuple)
                                                 and all(abs(a - b) <= 1 or abs(a - b) == IMAGE[0] - 1
                                                         for a, b in zip(_shown(got[p]), want[p]))) for p in far)
        assert exact >= 0.98 * len(far) and near == len(far), (exact, near, len(far))  # (a texel's edge: either side)
    finally:
        renderer.release()


def test_turning_the_camera_scrolls_it(window: Any, picture: Path) -> None:
    renderer = _renderer(window, picture, backdrop={"image": "assets/far.png"})
    try:
        size = _size(window)
        top = [(x, size[1] - 20) for x in range(size[0])]
        rows = []
        for yaw in (0.0, 10.0):
            got = _pixels(renderer.draw(read=True, camera=_camera(yaw)), size)
            rows.append([_shown(got[p]) for p in top])
        assert all(isinstance(c, tuple) for row in rows for c in row), rows
        # (10 degrees clockwise: the picture moves left by 10/360 of its 64 columns, about 1.8 texels)
        assert rows[1][0][0] - rows[0][0][0] in (1, 2) and rows[1][-1][0] - rows[0][-1][0] in (1, 2), rows
    finally:
        renderer.release()


def test_without_it_the_sky_colour_shows_and_the_room_is_drawn_the_same(window: Any, picture: Path) -> None:
    size, cam = _size(window), _camera(25.0)
    want = _expected(cam, size, 1, 0.5)
    frames = {}
    for label, extra in (("off", {}), ("on", {"backdrop": {"image": "assets/far.png"}})):
        renderer = _renderer(window, picture, **extra)
        try:
            frames[label] = _pixels(renderer.draw(read=True, camera=cam), size)
        finally:
            renderer.release()
    far = [p for p, e in want.items() if e != "ground"]
    assert all(frames["off"][p] == SKY for p in far)
    assert sum(frames["on"][p] != SKY for p in far) > 0.3 * len(far)
    room = [p for p, e in want.items() if e == "ground" and frames["off"][p] != SKY]
    assert len(room) > 0.2 * len(want) and all(frames["on"][p] == frames["off"][p] for p in room)


def test_the_haze_leaves_it_and_its_depth_is_the_far_plane(window: Any, picture: Path) -> None:
    renderer = _renderer(window, picture, backdrop={"image": "assets/far.png"},
                         haze={"preset": "daytime", "strength": 0.5, "start": 0, "falloff": 1})
    try:
        size, cam = _size(window), _camera(0.0)
        want = _expected(cam, size, 1, 0.5)
        world = _pixels(renderer.draw(read=True, camera=cam), size)
        final = _pixels(renderer.draw(read_final=True, camera=cam), size)
        assert renderer.last_stage == "composite"
        texels = [p for p, e in want.items() if isinstance(e, tuple)]
        assert texels and all(final[p] == world[p] for p in texels)  # (the backdrop: not hazed)
        assert sum(final[p] != world[p] for p, e in want.items() if e == "ground") > 0  # (the room: hazed)
        x, y = texels[len(texels) // 2]
        assert renderer.depth_at(x, y) == 1.0
    finally:
        renderer.release()


def test_a_picture_that_can_t_be_read_leaves_the_sky_colour_and_its_gpu_objects_go_with_it(
        window: Any, picture: Path) -> None:
    import dataclasses

    from engine.hd2d.backdrop import Backdrop

    renderer = _renderer(window, picture)
    try:
        size, cam = _size(window), _camera(0.0)
        renderer.draw(read=True, camera=cam)
        bare = len(renderer.gl_objects())
        renderer.settings = dataclasses.replace(renderer.settings, backdrop=Backdrop("assets/gone.png"))
        got = _pixels(renderer.draw(read=True, camera=cam), size)
        assert "assets/gone.png" in (renderer.backdrop_error or "") and len(renderer.gl_objects()) == bare
        assert got[(size[0] // 2, size[1] - 2)] == SKY
        renderer.settings = dataclasses.replace(renderer.settings, backdrop=Backdrop("assets/far.png"))
        got = _pixels(renderer.draw(read=True, camera=cam), size)
        assert renderer.backdrop_error is None and len(renderer.gl_objects()) == bare + 2  # (its program and picture)
        assert isinstance(_shown(got[(size[0] // 2, size[1] - 20)]), tuple)
        renderer.settings = dataclasses.replace(renderer.settings, backdrop=None)
        renderer.draw(read=True, camera=cam)
        assert len(renderer.gl_objects()) == bare  # (gone with it, the first frame without it)
    finally:
        renderer.release()
