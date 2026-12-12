"""settings.hd2d.camera.view_scale on the GPU (C3): an HD-2D room drawn in a hidden game window, into a 1280x720 and a
1920x1080 picture. With "window", the player (at the camera's focus) is drawn the same number of pixels tall at both,
so the 1080-line picture shows 1.5x the world's extent; the camera the follow and picking read has the scaled lens,
and its drawn view_projection agrees with ray(). With "fixed" (the default), the 1080-line picture is the 720-line
one scaled 1.5x and the camera is as authored. A pixel-extent check (the player drawn flat red against the world's
depth, its rows counted), not a golden. Hidden windows only. GL-gated: set MESH_GL_SMOKE=1."""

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
SIZES = ((1280, 720), (1920, 1080))


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict[str, str]]:
    import engine.project_ops as ops
    from engine.project_scaffold import create_project
    from engine.studio_project import Project

    root = tmp_path_factory.mktemp("viewscale") / "Wide"
    create_project(root, "Wide", template_id="hd2d_rpg")
    studio = Project.open(root, "packs/core_regions/worlds/main.json")
    assert studio is not None
    keys = {scale: studio.add_hd2d_room(f"Field {scale}", 64, 48)[0] for scale in ("fixed", "window", "effects")}
    for name in ("window", "effects"):
        studio.scenes[keys[name]] = ops.set_hd2d_camera(studio.scenes[keys[name]], view_scale="window")
    effects = ops.set_hd2d_bloom(ops.set_weather(studio.scenes[keys["effects"]], "rain", strength="steady"),
                                 preset="warm")
    studio.scenes[keys["effects"]] = effects
    studio.save()
    return root, {scale: studio.path(key) for scale, key in keys.items()}


def _red_rows(data: bytes, width: int) -> tuple[int, int, int]:
    """(first row, last row, pixels) of the flat-red sprite in an RGB picture ``width`` wide."""
    rows = [i // 3 // width for i in range(0, len(data), 3) if data[i] > 200 and data[i + 1] < 60]
    assert rows, "the player is drawn"
    return min(rows), max(rows), len(rows)


def _measure(root: Path, scene: str) -> dict[tuple[int, int], dict[str, Any]]:
    from hd2d_demo import HiddenGame

    game = HiddenGame(root, size=(1280, 720))
    game.window.audio.set_muted(True)
    out: dict[tuple[int, int], dict[str, Any]] = {}
    try:
        game.load(scene)
        game.step(30)
        hd, player, ctx = game.window.hd2d_renderer, game.player(), game.window.ctx
        assert hd is not None
        for w, h in SIZES:
            colour, depth = ctx.texture((w, h), components=4), ctx.depth_texture((w, h))
            fbo = ctx.framebuffer(color_attachments=[colour], depth_attachment=depth)
            try:
                fbo.use()
                hd.draw()  # this picture's lens, then the follow settles with it
                game.step(120)
                fbo.use()
                hd.draw()
                first, last, count = _red_rows(bytes(hd.draw(solid=player, read=True)), w)
                cam = hd.camera
                # the drawn view and the picking ray agree: the floor point picked at an NDC projects back to it
                origin, d = cam.ray(0.5, -0.5, w / h)
                t = (hd.elevation_of(player) / 32 - origin[2]) / d[2]
                p = [origin[i] + d[i] * t for i in range(3)] + [1.0]
                vp = hd.last_vp
                c = [sum(vp[i][j] * p[j] for j in range(4)) for i in range(4)]
                out[(w, h)] = {"rows": last - first + 1, "pixels": count, "fov": cam.fov,
                               "authored_fov": hd.settings.camera.fov, "picked_ndc": (c[0] / c[3], c[1] / c[3])}
            finally:
                game.window.use()
                fbo.delete()
                colour.delete()
                depth.delete()
                ctx.gc()
    finally:
        game.close()
    return out


def test_a_window_scaled_room_shows_more_world_at_the_same_pixel_density(project: tuple[Path, dict[str, str]]) -> None:
    from engine.hd2d.renderer import window_fov

    root, scenes = project
    run = _measure(root, scenes["window"])
    small, big = run[SIZES[0]], run[SIZES[1]]
    assert small["fov"] == pytest.approx(small["authored_fov"]), "at 720 lines, the authored lens"
    assert big["fov"] == pytest.approx(window_fov(big["authored_fov"], 1080))
    assert abs(big["rows"] - small["rows"]) <= 2, (small, big)  # the player's pixels: the same density
    extent = (1080 / big["rows"]) / (720 / small["rows"])  # the picture's height, in player heights
    assert extent == pytest.approx(1.5, rel=0.03), (small, big)
    for r in (small, big):
        assert r["picked_ndc"] == pytest.approx((0.5, -0.5), abs=1e-4), r


def test_a_fixed_room_scales_the_same_view(project: tuple[Path, dict[str, str]]) -> None:
    root, scenes = project
    run = _measure(root, scenes["fixed"])
    small, big = run[SIZES[0]], run[SIZES[1]]
    assert small["fov"] == big["fov"] == small["authored_fov"], "the camera as authored at any size"
    assert big["rows"] / small["rows"] == pytest.approx(1.5, rel=0.03), (small, big)
    for r in (small, big):
        assert r["picked_ndc"] == pytest.approx((0.5, -0.5), abs=1e-4), r


def test_studios_camera_never_changes_the_game_cameras_lens(project: tuple[Path, dict[str, str]]) -> None:
    """Studio's editing view draws the same renderer with its own camera, at its canvas's size: that leaves the game
    camera's lens as the game's last frame set it (only a frame drawn with the game's camera sets it), and the camera
    passed in as it was."""
    from hd2d_demo import HiddenGame

    from engine.hd2d.renderer import Camera, window_fov

    root, scenes = project
    game = HiddenGame(root, size=(1280, 720))
    game.window.audio.set_muted(True)
    try:
        game.load(scenes["window"])
        game.step(30)
        hd, ctx = game.window.hd2d_renderer, game.window.ctx
        authored = hd.settings.camera.fov
        for (w, h), studio_size in (((1280, 720), (1920, 1080)), ((1920, 1080), (1280, 720))):
            targets = []
            for size in ((w, h), studio_size):
                colour, depth = ctx.texture(size, components=4), ctx.depth_texture(size)
                targets.append((ctx.framebuffer(color_attachments=[colour], depth_attachment=depth), colour, depth))
            try:
                targets[0][0].use()
                hd.draw()
                lens = hd.camera.fov
                assert lens == pytest.approx(window_fov(authored, h, hd.settings.camera.pitch))
                studio = Camera(40.0, 30.0, 22.0, False, 25.0)
                studio.target = hd.camera.target
                targets[1][0].use()
                hd.draw(camera=studio)
                assert hd.camera.fov == lens, "the game camera's lens is the game's frame's"
                assert (studio.fov, studio.pitch, studio.distance) == (30.0, 40.0, 22.0)
            finally:
                game.window.use()
                for obj in (o for t in targets for o in t):
                    obj.delete()
                ctx.gc()
    finally:
        game.close()


def test_weather_and_bloom_follow_the_wider_view(project: tuple[Path, dict[str, str]]) -> None:
    """A window room with rain and bloom: at 720 lines one rain box and the bloom chain BASE_HEIGHT tall, as a fixed
    room; at 1440 lines (twice the authored view) the rain's box drawn 2 x 2 times and the chain twice as tall; at
    32:9 (5120 x 1440: four times the authored view across) 4 x 2 times."""
    from hd2d_demo import HiddenGame

    from engine.hd2d.bloom import BASE_HEIGHT

    root, scenes = project
    game = HiddenGame(root, size=(1280, 720))
    game.window.audio.set_muted(True)
    try:
        game.load(scenes["effects"])
        game.step(30)
        hd, ctx = game.window.hd2d_renderer, game.window.ctx
        assert hd.particles is not None and hd.settings.bloom is not None
        seen = {}
        for w, h in ((1280, 720), (2560, 1440), (5120, 1440)):
            colour, depth = ctx.texture((w, h), components=4), ctx.depth_texture((w, h))
            fbo = ctx.framebuffer(color_attachments=[colour], depth_attachment=depth)
            try:
                fbo.use()
                hd.draw()
                seen[w] = (hd.particles.draw_calls, (hd.last_bloom or {}).get("base"))
            finally:
                game.window.use()
                for obj in (fbo, colour, depth):
                    obj.delete()
                ctx.gc()
        assert hd.bloom_unavailable is None
        assert seen[1280][1] == (1280 * BASE_HEIGHT // 720, BASE_HEIGHT) and seen[2560][1][1] == 2 * BASE_HEIGHT, seen
        assert seen[1280][0] == 1 and seen[2560][0] == 4 and seen[5120][0] == 8, seen
    finally:
        game.close()
