"""#780: an HD-2D room draws the room's effect particles (engine.particles: hit, pickup and death bursts,
ParticleEmitter's), in a real hidden game window (tooling/hd2d_demo.py's outpost). A burst at the Keeper, who stands
on the outpost's 1 m platform, shows on him at his height in the finished picture. The same burst at the player is seen
in front of the outpost and hidden by it from behind. Leaving the room frees what drawing them made. Static magenta
particles (no speed, a long life) are spawned through the game's own particle manager with the anchor its effects use.
Hidden window only. GL-gated: set MESH_GL_SMOKE=1. The position rule headless: tests/test_hd2d_particles.py."""

from __future__ import annotations

import math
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
    # the game's own interaction prompt (not HD-2D) draws with arcade.draw_text, which warns about its speed
    pytest.mark.filterwarnings("ignore:draw_text is an extremely slow function"),
]

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tooling"))
MAGENTA = (255, 0, 255, 255)
CLUSTER = ((0.0, 0.0), (-8.0, 0.0), (8.0, 0.0), (0.0, -8.0), (0.0, 8.0))  # px about the sprite's centre: symmetric


def _spawn(manager: Any, sprite: Any) -> None:
    """A still burst at ``sprite``'s centre, anchored as the game's hit effect anchors it."""
    from engine.particles_core import ParticleData, anchor_of, stamp_anchor

    burst = [ParticleData(x=sprite.center_x + dx, y=sprite.center_y + dy, vx=0.0, vy=0.0, life=600.0, alpha0=255.0,
                          alpha1=255.0, scale0=1.0, scale1=1.0, color=MAGENTA, size=8.0) for dx, dy in CLUSTER]
    stamp_anchor(burst, anchor_of(sprite))
    manager.system.spawn(burst)


def _still(x: float, base_y: float, colour: tuple[int, ...], alpha: float, additive: bool) -> Any:
    """A still particle 24 px up the picture of something standing at (x, ``base_y``) on the ground."""
    from engine.particles_core import ParticleData

    return ParticleData(x=x, y=base_y + 24.0, vx=0.0, vy=0.0, life=600.0, alpha0=alpha, alpha1=alpha, scale0=1.0,
                        scale1=1.0, color=colour, size=8.0, additive=additive, base_y=base_y, base_z=0.0)


def _rgb(picture: Any, x: float, y: float) -> tuple[float, ...]:
    """The mean colour of the 3 x 3 pixels about (x, y) (top-left origin)."""
    import numpy as np

    a = np.asarray(picture.convert("RGB")).astype(float)
    i, j = int(y), int(x)
    return tuple(float(v) for v in a[i - 1:i + 2, j - 1:j + 2].reshape(-1, 3).mean(axis=0))


def _magenta(picture: Any) -> Any:
    import numpy as np

    a = np.asarray(picture.convert("RGB")).astype(int)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    return (r > 90) & (b > 90) & (g * 2 < np.minimum(r, b))  # (lit by the room: darker or brighter, still magenta)


def _new(picture: Any, empty: Any) -> dict[str, Any]:
    """The magenta pixels ``picture`` has that the same view without particles (``empty``) hasn't."""
    import numpy as np

    mask = _magenta(picture) & ~empty
    ys, xs = np.nonzero(mask)
    return {"pixels": int(mask.sum()), "centroid": (float(xs.mean()), float(ys.mean())) if len(xs) else None}


def _on_screen(hd: Any, p: tuple[float, float, float], size: tuple[int, int]) -> tuple[float, float]:
    vp = hd.last_vp
    c = [vp[r][0] * p[0] + vp[r][1] * p[1] + vp[r][2] * p[2] + vp[r][3] for r in range(4)]
    return (c[0] / c[3] + 1) / 2 * size[0], (1 - c[1] / c[3]) / 2 * size[1]


@pytest.fixture(scope="module")
def seen(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    import hd2d_demo

    from engine.hd2d.placement import PIXELS_PER_METRE
    from engine.hd2d.renderer import PARTICLE_NUDGE

    project = hd2d_demo.build(tmp_path_factory.mktemp("hd2d") / "HD-2D particles")
    hd2d_demo._write_2d_room(project)
    out = tmp_path_factory.mktemp("pictures")
    scenes = hd2d_demo.SCENES
    game = hd2d_demo.HiddenGame(project)
    report: dict[str, Any] = {}
    try:
        ctx = game.window.ctx
        game.load(f"{scenes}/plain_2d.json")  # the GL baseline
        game.step(30)
        game.draw()
        ctx.gc()
        before = hd2d_demo._gl_counts(ctx)
        game.load(f"{scenes}/start.json")
        game.step(90)  # past the room's fade-in, the camera settled on the player
        hd, manager = game.window.hd2d_renderer, game.window.particle_manager
        report["error"] = getattr(game.window, "hd2d_error", None)
        size = game.window.get_framebuffer_size()

        # On the Keeper, on the platform (1 m up)
        keeper = game.sprite("Keeper")
        empty = _magenta(game.draw())
        _spawn(manager, keeper)
        game.step(1)
        picture = game.draw()
        picture.convert("RGB").save(out / "keeper.png")
        stretch = 1.0 / max(0.5, math.cos(math.radians(hd.camera.pitch)))
        x, y = keeper.center_x / PIXELS_PER_METRE, keeper.bottom / PIXELS_PER_METRE - PARTICLE_NUDGE
        up = (keeper.center_y - keeper.bottom) * stretch / PIXELS_PER_METRE
        report["keeper"] = {**_new(picture, empty), "draws": hd.particle_draws,
                            "elevation_px": hd.elevation_of(keeper),
                            "expected": _on_screen(hd, (x, y, hd.elevation_of(keeper) / PIXELS_PER_METRE + up), size),
                            "if_on_the_ground": _on_screen(hd, (x, y, up), size)}
        hd.draw(camera=hd.camera)  # Studio's editing view (a camera of its own): draws none, as its 2D view
        report["keeper"]["edit_view_draws"] = hd.particle_draws
        manager.clear()
        game.step(1)
        report["keeper_cleared"] = _new(game.draw(), empty)["pixels"]

        # At the player: in front of the outpost, then behind it
        player = game.player()
        empty = _magenta(game.draw())
        _spawn(manager, player)
        game.step(1)
        picture = game.draw()
        picture.convert("RGB").save(out / "front.png")
        report["front"] = _new(picture, empty)
        manager.clear()

        # Blending, on the grass west of the player: an opaque magenta, a half-faded magenta, an additive blue
        game.step(1)
        bare = game.draw()
        spots = {"opaque": (224.0, MAGENTA, 255.0, False), "half": (272.0, MAGENTA, 128.0, False),
                 "additive": (320.0, (0, 0, 200, 255), 255.0, True)}
        manager.system.spawn([_still(sx, player.bottom - 24.0, colour, alpha, additive)
                              for sx, colour, alpha, additive in spots.values()])
        game.step(1)
        picture = game.draw()
        picture.convert("RGB").save(out / "blend.png")
        at = {name: _on_screen(hd, (sx / PIXELS_PER_METRE, (player.bottom - 24.0) / PIXELS_PER_METRE - PARTICLE_NUDGE,
                                    24.0 * stretch / PIXELS_PER_METRE), size) for name, (sx, *_rest) in spots.items()}
        report["blend"] = {name: {"bare": _rgb(bare, px, py), "drawn": _rgb(picture, px, py),
                                  "depth": hd.depth_at(int(px), size[1] - 1 - int(py))} for name, (px, py) in at.items()}
        manager.clear()
        game.step(1)
        game.draw()
        for name, (px, py) in at.items():  # (the depth there with none drawn: they write none)
            report["blend"][name]["bare_depth"] = hd.depth_at(int(px), size[1] - 1 - int(py))

        # E39: in a dark room a glowing particle keeps its full colour and a plain one is dark
        import dataclasses

        lit_settings = hd.lighting.settings
        hd.lighting.settings = dataclasses.replace(lit_settings, ambient=0.0, sun_intensity=0.0)
        try:
            game.step(1)
            spots = {"plain": 224.0, "glow": 272.0}
            night = []
            for name, sx in spots.items():
                one = _still(sx, player.bottom - 24.0, MAGENTA, 255.0, False)
                one.glow = name == "glow"
                night.append(one)
            manager.system.spawn(night)
            game.step(1)
            picture = game.draw()
            picture.convert("RGB").save(out / "night.png")
            report["night"] = {name: _rgb(picture, *_on_screen(
                hd, (sx / PIXELS_PER_METRE, (player.bottom - 24.0) / PIXELS_PER_METRE - PARTICLE_NUDGE,
                     24.0 * stretch / PIXELS_PER_METRE), size)) for name, sx in spots.items()}
        finally:
            hd.lighting.settings = lit_settings
            manager.clear()

        # E39: a ParticleEmitter aimed up with negative gravity (an ember) rises off the player's feet in the picture
        from engine.behaviours.particle_emitter import ParticleEmitter
        from engine.hd2d.renderer import particle_point

        game.step(1)
        empty = _magenta(game.draw())
        ember = ParticleEmitter(player, game.window, mode="burst", count=1, angle_deg=90.0, speed_min=0.0,
                                speed_max=0.0, gravity=-0.02, life_min=600.0, life_max=600.0, color=list(MAGENTA[:3]),
                                size=8.0, alpha0=255.0, alpha1=255.0, scale0=1.0, scale1=1.0)
        ember.update(1 / 60)
        particle = manager.system.particles[0]
        heights, spots = [], []
        for _ in range(2):
            game.step(1 if not heights else 40)
            picture = game.draw()
            ground = 1.0 / max(0.25, math.sin(math.radians(hd.camera.pitch)))
            heights.append(particle_point(particle, stretch, ground, hd.ground_height, 0.125)[2])
            spots.append((_new(picture, empty), particle.y - particle.base_y))
        report["ember"] = {"heights": heights, "spots": spots}
        manager.clear()

        player.center_x, player.center_y = 384.0, 344.0  # north of the outpost (test_hd2d_runtime_gpu: hidden there)
        game.step(90)
        report["behind_player_visible_px"] = hd.visible_pixels(player)
        empty = _magenta(game.draw())
        _spawn(manager, player)
        game.step(1)
        picture = game.draw()
        picture.convert("RGB").save(out / "behind.png")
        report["behind"] = _new(picture, empty)
        static = hd.static
        hd.static = []  # the outpost taken away: the same burst is in the picture, so it was hidden, not elsewhere
        try:
            report["behind_unhidden"] = _new(game.draw(), empty)
        finally:
            hd.static = static
        report["program_made"] = hd.particle_prog is not None

        # Leaving the room frees what drawing them made: deleted, not merely dropped (kept referenced here, an object
        # the renderer forgot to delete stays alive; ctx.gc() would otherwise free it all the same)
        manager.clear()
        kept = hd.gl_objects()
        game.load(f"{scenes}/plain_2d.json")
        game.step(30)
        game.draw()
        ctx.gc()
        after = hd2d_demo._gl_counts(ctx)
        del kept
        game.load(f"{scenes}/plain_2d.json")  # (2D -> 2D: what a plain room change costs anyway)
        game.step(30)
        game.draw()
        ctx.gc()
        report["gl"] = {"before": before, "after_2d_room": after, "after_another_2d_load": hd2d_demo._gl_counts(ctx)}
        report["renderer_after_2d_room"] = game.window.hd2d_renderer
    finally:
        game.close()
    return report


def test_a_burst_on_a_character_on_a_platform_shows_on_him_at_his_height(seen: dict[str, Any]) -> None:
    assert seen["error"] is None
    keeper = seen["keeper"]
    assert keeper["elevation_px"] == 32 and keeper["draws"] >= 1
    assert keeper["pixels"] > 60, keeper  # (five 8 px particles, a little smaller in the distance)
    (cx, cy), (ex, ey), (gx, gy) = keeper["centroid"], keeper["expected"], keeper["if_on_the_ground"]
    assert abs(cx - ex) <= 4.0 and abs(cy - ey) <= 4.0, keeper
    assert math.hypot(cx - gx, cy - gy) > 20.0, keeper  # (his platform's metre shows: not drawn at the ground's height)
    assert seen["keeper_cleared"] == 0  # (nothing drawn once they're gone)
    assert keeper["edit_view_draws"] == 0  # (Studio's editing view draws none)
    # Blended as a 2D room blends them: a half-faded one is half way between the grass and its colour; an additive one
    # only brightens the grass under it. They write no depth (the depth there is the grass's, drawn or not).
    blend = seen["blend"]
    opaque, half, additive = blend["opaque"], blend["half"], blend["additive"]
    assert opaque["drawn"][0] > opaque["bare"][0] + 60 and opaque["drawn"][2] > opaque["bare"][2] + 60, opaque
    for c in (0, 2):  # red, blue (magenta's)
        expected = (opaque["drawn"][c] + half["bare"][c]) / 2
        assert abs(half["drawn"][c] - expected) < 20, (c, half, opaque)
    assert all(d >= b - 6 for d, b in zip(additive["drawn"], additive["bare"])), additive
    assert additive["drawn"][2] > additive["bare"][2] + 60, additive
    for spot in blend.values():
        assert spot["depth"] == pytest.approx(spot["bare_depth"], abs=1e-6), blend


def test_the_outpost_hides_a_burst_behind_it_and_leaving_the_room_frees_its_gpu_objects(seen: dict[str, Any]) -> None:
    assert seen["front"]["pixels"] > 60, seen["front"]
    assert seen["behind_player_visible_px"] == 0, "the player stands hidden behind the outpost"
    assert seen["behind_unhidden"]["pixels"] > 60, seen["behind_unhidden"]
    assert seen["behind"]["pixels"] == 0, seen["behind"]
    assert seen["program_made"] and seen["renderer_after_2d_room"] is None
    gl = seen["gl"]
    for kind in ("texture", "framebuffer", "program"):
        assert gl["after_2d_room"][kind] == gl["before"][kind], (kind, gl)
    plain_load = gl["after_another_2d_load"]["buffer"] - gl["after_2d_room"]["buffer"]
    assert gl["after_2d_room"]["buffer"] - gl["before"]["buffer"] <= plain_load, gl


def test_an_ember_aimed_up_rises_in_the_picture_and_never_sinks_below_its_floor(seen: dict[str, Any]) -> None:
    ember = seen["ember"]
    (first, rise0), (later, rise1) = ember["spots"]
    assert first["pixels"] > 8 and later["pixels"] > 8, ember
    assert 0.0 <= rise0 < rise1 and ember["heights"][1] > ember["heights"][0] + 0.5, ember  # (m: it gains height)
    assert later["centroid"][1] < first["centroid"][1] - 5.0, ember  # (higher in the picture)


def test_a_glowing_particle_stays_bright_in_a_dark_room_and_a_plain_one_goes_dark(seen: dict[str, Any]) -> None:
    glow, plain = seen["night"]["glow"], seen["night"]["plain"]
    assert glow[0] > 220 and glow[2] > 220 and glow[1] < 60, glow
    assert max(plain) < 60, plain
