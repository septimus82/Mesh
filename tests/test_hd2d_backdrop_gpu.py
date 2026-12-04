"""E42 (#806): an HD-2D room's distant backdrop in real frames (a hidden 16:9 window). Through the game's own camera
(``draw()`` with no camera) at the outdoor and indoor presets: the default backdrop fills everything past the room's
edge, a 16:9 picture's width spans the screen with its middle row at the view's centre, and its texels are square
there. Through a Studio-like camera: every pixel shows the texel the maths (engine.hd2d.backdrop) says, for own spans
and horizons, as the camera turns (across the seam too); transparent pixels and above it show the sky colour; without
it the frame is the sky colour as before and the room is drawn the same either way; the haze leaves it while its depth
stays the far plane; a picture that can't be read, or a texture the GPU refuses, leaves the sky colour (said once,
nothing leaked); its GPU objects go with it. GL-gated: MESH_GL_SMOKE=1."""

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
# Each picture's texel (x, y) is (step_x * x, step_y * y, 200): each pixel of the frame says which texel it shows.
FAR = ("assets/far.png", (64, 16), (4, 16))  # a panorama strip; its top CLEAR_ROWS rows are transparent
WIDE = ("assets/wide.png", (32, 18), (8, 14))  # a 16:9 picture
TALL = ("assets/tall.png", (30, 20), (8, 12))  # a 3:2 picture: a little taller than the screen, so it covers it all
CLEAR_ROWS = 2
GROUND_M = 8.0  # the room: 8 m square
PRESETS = {"outdoor": (30.0, 12.0, 11.25), "indoor": (55.0, 12.0, 7.5)}  # (pitch, fov, view): project_ops' presets
STUDIO = {"pitch": 10.0, "fov": 30.0}  # the room's camera in the Studio-camera tests: as low as the view they draw


@pytest.fixture(scope="module")
def window() -> Iterator[Any]:
    sys.path.insert(0, str(REPO / "tooling"))
    with pytest.MonkeyPatch.context() as env:  # (no_activate marks the process as automation: for this module only)
        env.setenv("MESH_AUTOMATION", "1")
        from hidden_windows import no_activate

        no_activate()  # hidden and never activated: no focus or keys taken from the person
        win = optional_arcade.arcade.Window(384, 216, "Mesh backdrop check", visible=False, vsync=False)
        try:
            yield win
        finally:
            win.close()


@pytest.fixture(scope="module")
def pictures(tmp_path_factory: pytest.TempPathFactory) -> Path:
    from PIL import Image

    root = tmp_path_factory.mktemp("backdrop")
    (root / "assets").mkdir()
    for rel, (w, h), (sx, sy) in (FAR, WIDE, TALL):
        img = Image.new("RGBA", (w, h))
        clear = CLEAR_ROWS if rel == FAR[0] else 0
        img.putdata([(sx * x, sy * y, 200, 0 if y < clear else 255) for y in range(h) for x in range(w)])
        img.save(root / rel)
    return root


def _renderer(window: Any, root: Path, *, ground: bool = True, **extra: Any) -> Any:
    from engine.hd2d.renderer import Hd2dRenderer
    from engine.hd2d.settings import parse_hd2d

    side = GROUND_M * 32
    raw = {"shadows": False, "sky": "#ff00ff", **extra}
    if ground:
        raw["ground"] = {"from": [0, 0], "to": [side, side]}
    return Hd2dRenderer(window, parse_hd2d(raw), lambda rel: root / rel)


def _game_camera(name: str) -> dict:
    pitch, fov, view = PRESETS[name]
    return {"pitch": pitch, "fov": fov, "height": 0.8, "distance": view / 2 / math.tan(math.radians(fov) / 2)}


def _studio_camera(yaw: float, pitch: float = 10.0) -> Any:
    from engine.hd2d.renderer import Camera

    cam = Camera(pitch, 30.0, 10.0, False, yaw=yaw)
    cam.target = (GROUND_M / 2, GROUND_M / 2, 0.0)
    return cam


def _expected(renderer: Any, cam: Any, size: tuple[int, int], picture: tuple, ground: bool = True,
              north: set | None = None) -> dict[tuple[int, int], Any]:
    """Per pixel (x, y bottom-up): "ground" (the room, or too near its edge to call), "sky", or the texel (col, row),
    placed as the renderer places it (the room's game camera as authored). ``north`` collects the pixels beyond the
    room's far (north) edge."""
    from engine.hd2d.backdrop import layout, texel, view_direction

    w, h = size
    rel, image, _steps = picture
    span, horizon = layout(renderer.settings.backdrop, image, renderer.settings.camera.pitch,
                           renderer.settings.camera.fov)
    half_h = math.tan(math.radians(cam.fov) / 2)
    eye, basis = cam.eye(), cam.basis()
    clear = CLEAR_ROWS if rel == FAR[0] else 0
    out: dict[tuple[int, int], Any] = {}
    for y in range(h):
        for x in range(w):
            d = view_direction(basis, (half_h * w / h, half_h), ((x + 0.5) / w * 2 - 1, (y + 0.5) / h * 2 - 1))
            gy = math.inf
            if ground and d[2] < 0:
                k = -eye[2] / d[2]
                gx, gy = eye[0] + d[0] * k, eye[1] + d[1] * k
                if -0.5 <= gx <= GROUND_M + 0.5 and -0.5 <= gy <= GROUND_M + 0.5:
                    out[(x, y)] = "ground"
                    continue
            if north is not None and gy > GROUND_M + 0.5:
                north.add((x, y))
            hit = texel(d, image, span, horizon)
            if hit is None:
                out[(x, y)] = "sky"
                continue
            col, row = min(int(hit[0] * image[0]), image[0] - 1), min(int(hit[1] * image[1]), image[1] - 1)
            out[(x, y)] = "sky" if row < clear else (col, row)
    return out


def _pixels(data: bytes, size: tuple[int, int]) -> dict[tuple[int, int], tuple[int, int, int]]:
    w, h = size
    return {(x, y): tuple(data[(y * w + x) * 3:(y * w + x) * 3 + 3]) for y in range(h) for x in range(w)}


def _shown(px: tuple[int, int, int], picture: tuple) -> Any:
    if px == SKY:
        return "sky"
    sx, sy = picture[2]
    return (round(px[0] / sx), round(px[1] / sy)) if px[2] == 200 else None


def _size(window: Any) -> tuple[int, int]:
    return tuple(int(v) for v in window.ctx.screen.size)  # type: ignore[return-value]


def _matches(got: dict, want: dict, picture: tuple) -> tuple[int, int, int]:
    """(exact, within a texel's edge, of) the pixels the room doesn't cover."""
    far = [p for p, e in want.items() if e != "ground"]
    cols = picture[1][0]

    def close(shown: Any, wanted: Any) -> bool:
        return shown == wanted or (isinstance(shown, tuple) and isinstance(wanted, tuple) and all(
            abs(a - b) <= 1 or abs(a - b) == cols - 1 for a, b in zip(shown, wanted)))

    return (sum(_shown(got[p], picture) == want[p] for p in far), sum(close(_shown(got[p], picture), want[p]) for p in far),
            len(far))


def _game_frame(renderer: Any, target: tuple[float, float, float]) -> bytes:
    """A frame through the game's own camera (no camera given: the game's path), looking at ``target``."""
    renderer.camera.target, renderer._camera_ready = target, True  # (nobody to follow in this room: placed by hand)
    return renderer.draw(read=True)


# ---------------------------------------------------------------------- the game's camera
@pytest.mark.parametrize("preset", sorted(PRESETS))
def test_through_the_game_camera_the_default_backdrop_fills_everything_past_the_room_s_edge(
        window: Any, pictures: Path, preset: str) -> None:
    """(A 3:2 picture: a 16:9 one leaves slivers of sky colour at the top corners and the bottom edge, 1-4% of the
    screen at the presets; see test_through_the_game_camera_a_16_9_picture_spans_the_screen_with_square_texels.)"""
    renderer = _renderer(window, pictures, camera=_game_camera(preset), backdrop={"image": TALL[0]})
    try:
        size = _size(window)
        got = _pixels(_game_frame(renderer, (GROUND_M / 2, GROUND_M - 1.0, 0.8)), size)
        north: set = set()
        want = _expected(renderer, renderer.camera, size, TALL, north=north)
        assert len(north) > 0.2 * len(got), len(north)  # (the room's far edge in view: a good part of the frame past it)
        assert all(want[p] != "sky" for p in north) and not any(got[p] == SKY for p in north)  # (no sky colour there)
        exact, near, total = _matches(got, want, TALL)
        assert exact >= 0.98 * total and near == total, (exact, near, total)
    finally:
        renderer.release()


@pytest.mark.parametrize("preset", sorted(PRESETS))
def test_through_the_game_camera_a_16_9_picture_spans_the_screen_with_square_texels(
        window: Any, pictures: Path, preset: str) -> None:
    renderer = _renderer(window, pictures, ground=False, camera=_game_camera(preset), backdrop={"image": WIDE[0]})
    try:
        (w, h), (cols, rows) = _size(window), WIDE[1]
        got = _pixels(_game_frame(renderer, (4.0, 4.0, 0.8)), (w, h))
        want = _expected(renderer, renderer.camera, (w, h), WIDE, ground=False)
        exact, near, total = _matches(got, want, WIDE)
        assert exact >= 0.98 * total and near == total, (exact, near, total)
        middle = [_shown(got[(x, h // 2)], WIDE) for x in range(w)]
        assert middle[0][0] == 0 and middle[-1][0] == cols - 1  # (the screen's ends: the picture's ends)
        assert sorted({c[0] for c in middle}) == list(range(cols))  # (every column, once across)
        assert abs(_shown(got[(w // 2, h // 2)], WIDE)[1] - rows / 2) <= 1  # (the view's centre: the middle rows)
        shown = sum(isinstance(_shown(got[(w // 2, y)], WIDE), tuple) for y in range(h))
        assert shown >= 0.94 * h  # (top to bottom but for a sliver at the bottom edge)
        sky = sum(px == SKY for px in got.values()) / len(got)
        assert 0.0 < sky < 0.05, sky  # (16:9: all but slivers at the top corners and the bottom edge)

        def spacing(line: list[Any], axis: int, centre: int) -> float:  # px between the texel edges nearest the centre
            edges = [i for i in range(1, len(line)) if line[i][axis] != line[i - 1][axis]]
            near_centre = sorted(edges, key=lambda e: abs(e - centre))[:6]
            return (max(near_centre) - min(near_centre)) / (len(near_centre) - 1)

        column = [_shown(got[(w // 2, y)], WIDE) for y in range(h)]
        across, down = spacing(middle, 0, w // 2), spacing([c for c in column], 1, h // 2)
        assert down / across == pytest.approx(1.0, abs=0.04), (across, down)  # (square at the view's centre)
    finally:
        renderer.release()


def test_a_game_that_tilts_its_camera_up_sees_the_picture_where_the_authored_camera_put_it(
        window: Any, pictures: Path) -> None:
    """Saltwake's reveal: the room's camera authored at 30 degrees (outdoor), lowered to 26 at run time. The picture stays
    fixed to the world (placed by the authored camera): lower on screen, the sky colour above it."""
    renderer = _renderer(window, pictures, ground=False, camera=_game_camera("outdoor"), backdrop={"image": WIDE[0]})
    try:
        size = _size(window)
        renderer.camera.pitch = 26.0
        got = _pixels(_game_frame(renderer, (4.0, 4.0, 0.8)), size)
        want = _expected(renderer, renderer.camera, size, WIDE, ground=False)  # (laid out by settings.camera: 30)
        exact, near, total = _matches(got, want, WIDE)
        assert exact >= 0.98 * total and near == total, (exact, near, total)
        top = [got[(x, size[1] - 1)] for x in range(size[0])]
        assert all(px == SKY for px in top)  # (the view moved up past its top)
        assert isinstance(_shown(got[(size[0] // 2, size[1] // 2)], WIDE), tuple)  # (still the picture mid-screen)
    finally:
        renderer.release()


# ---------------------------------------------------------------------- a Studio-like camera, own spans and horizons
@pytest.mark.parametrize("yaw, span, horizon", [(0.0, None, None), (40.0, 90.0, None), (180.0, 360.0, 0.5),
                                                (0.0, 30.0, 0.0), (-75.0, 200.0, -0.3)])
def test_each_pixel_shows_the_texel_the_maths_says(window: Any, pictures: Path, yaw: float, span: float | None,
                                                   horizon: float | None) -> None:
    own = {k: v for k, v in (("span", span), ("horizon", horizon)) if v is not None}
    renderer = _renderer(window, pictures, camera=STUDIO, backdrop={"image": FAR[0], **own})
    try:
        size, cam = _size(window), _studio_camera(yaw)
        got = _pixels(renderer.draw(read=True, camera=cam), size)
        want = _expected(renderer, cam, size, FAR)
        texels = [p for p, e in want.items() if isinstance(e, tuple)]
        assert len(texels) > 0.05 * len(got) and renderer.backdrop_error is None, (len(texels), renderer.backdrop_error)
        exact, near, total = _matches(got, want, FAR)
        assert exact >= 0.98 * total and near == total, (exact, near, total)  # (a texel's edge: either side)
    finally:
        renderer.release()


def test_turning_the_camera_scrolls_it(window: Any, pictures: Path) -> None:
    renderer = _renderer(window, pictures, camera=STUDIO, backdrop={"image": FAR[0], "span": 360})
    try:
        size = _size(window)
        top = [(x, size[1] - 40) for x in range(size[0])]
        lines = []
        for yaw in (0.0, 10.0):
            got = _pixels(renderer.draw(read=True, camera=_studio_camera(yaw)), size)
            lines.append([_shown(got[p], FAR) for p in top])
        assert all(isinstance(c, tuple) for line in lines for c in line), lines
        # (10 degrees clockwise: the picture moves left by 10/360 of its 64 columns, about 1.8 texels)
        assert lines[1][0][0] - lines[0][0][0] in (1, 2) and lines[1][-1][0] - lines[0][-1][0] in (1, 2), lines
    finally:
        renderer.release()


def test_without_it_the_sky_colour_shows_and_the_room_is_drawn_the_same(window: Any, pictures: Path) -> None:
    size, cam = _size(window), _studio_camera(25.0)
    frames = {}
    for label, extra in (("off", {}), ("on", {"backdrop": {"image": FAR[0], "span": 360}})):
        renderer = _renderer(window, pictures, camera=STUDIO, **extra)
        try:
            frames[label] = _pixels(renderer.draw(read=True, camera=cam), size)
            if label == "on":
                want = _expected(renderer, cam, size, FAR)
        finally:
            renderer.release()
    far = [p for p, e in want.items() if e != "ground"]
    assert all(frames["off"][p] == SKY for p in far)
    assert sum(frames["on"][p] != SKY for p in far) > 0.3 * len(far)
    room = [p for p, e in want.items() if e == "ground" and frames["off"][p] != SKY]
    assert len(room) > 0.2 * len(want) and all(frames["on"][p] == frames["off"][p] for p in room)


def test_the_haze_leaves_it_and_its_depth_is_the_far_plane(window: Any, pictures: Path) -> None:
    renderer = _renderer(window, pictures, camera=STUDIO, backdrop={"image": FAR[0], "span": 360},
                         haze={"preset": "daytime", "strength": 0.5, "start": 0, "falloff": 1})
    try:
        size, cam = _size(window), _studio_camera(0.0)
        want = _expected(renderer, cam, size, FAR)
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
        window: Any, pictures: Path) -> None:
    import dataclasses

    from engine.hd2d.backdrop import Backdrop

    renderer = _renderer(window, pictures, camera=STUDIO)
    try:
        size, cam = _size(window), _studio_camera(0.0)
        renderer.draw(read=True, camera=cam)
        bare = len(renderer.gl_objects())
        renderer.settings = dataclasses.replace(renderer.settings, backdrop=Backdrop("assets/gone.png"))
        got = _pixels(renderer.draw(read=True, camera=cam), size)
        assert "assets/gone.png" in (renderer.backdrop_error or "") and len(renderer.gl_objects()) == bare
        assert got[(size[0] // 2, size[1] - 2)] == SKY
        renderer.settings = dataclasses.replace(renderer.settings, backdrop=Backdrop(FAR[0], span=360.0))
        got = _pixels(renderer.draw(read=True, camera=cam), size)
        assert renderer.backdrop_error is None and len(renderer.gl_objects()) == bare + 2  # (its program and picture)
        assert isinstance(_shown(got[(size[0] // 2, size[1] - 40)], FAR), tuple)
        renderer.settings = dataclasses.replace(renderer.settings, backdrop=None)
        renderer.draw(read=True, camera=cam)
        assert len(renderer.gl_objects()) == bare  # (gone with it, the first frame without it)
    finally:
        renderer.release()


def test_a_texture_the_gpu_refuses_frees_the_program_and_is_said_once(
        window: Any, pictures: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import dataclasses

    from pyglet.gl import GLException

    from engine.hd2d.backdrop import Backdrop

    renderer = _renderer(window, pictures, camera=STUDIO)
    try:
        size, cam, ctx = _size(window), _studio_camera(0.0), window.ctx
        renderer.draw(read=True, camera=cam)  # (the frame's own targets made first, with the real ctx.texture)
        ctx.gc()
        programs = ctx.stats.program[0] - ctx.stats.program[1]
        refused: list[Any] = []
        made: list[Any] = []  # (held here, so only an explicit delete frees them: arcade's own collection can't)
        real_program = ctx.program

        def refuse(*args: Any, **kwargs: Any) -> Any:
            refused.append(args)
            raise GLException("no texture for you")

        def program(*args: Any, **kwargs: Any) -> Any:
            made.append(real_program(*args, **kwargs))
            return made[-1]

        monkeypatch.setattr(ctx, "texture", refuse)
        monkeypatch.setattr(ctx, "program", program)
        renderer.settings = dataclasses.replace(renderer.settings, backdrop=Backdrop(FAR[0]))
        got = [_pixels(renderer.draw(read=True, camera=cam), size) for _ in range(2)]
        ctx.gc()
        assert len(refused) == 1 and "no texture for you" in (renderer.backdrop_error or "")  # (tried once, said)
        assert len(made) == 1 and made[0].glo == 0  # (its program made, then freed when the texture was refused)
        assert ctx.stats.program[0] - ctx.stats.program[1] == programs  # (nothing leaked)
        assert renderer._backdrop_gl is None and got[1][(size[0] // 2, size[1] - 2)] == SKY
    finally:
        monkeypatch.undo()
        renderer.release()
