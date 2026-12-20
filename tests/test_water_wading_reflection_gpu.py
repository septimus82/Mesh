"""A character wading in HD-2D water is mirrored from its waterline, in the real renderer (hidden windows, GL-gated:
MESH_GL_SMOKE=1).

The R4 study village (a carved stream flowing into a natural pond, tooling/r4_river_mouth_study.py), the pond set
as a game had it when its reflections broke (wade up to 0.45 m, depth 0.5, waves 0.5, reflection 0.5), the stream
mirroring as strongly as it can (reflection 1: its shallow water shows little of it), and in each
of the pond and the stream a character wading, its picture three bands: white at the bottom (the waterline and the
0.3 m above it), black, white at the top. What it adds to the mirror is measured from the same frame with and
without it, less the same pair with the room's reflections set to "sky" (which mirror nothing): brighter (white)
from the waterline down, then darker (black), then brighter again; nothing from higher up where its lowest band
belongs; each band about as tall as above the water, the top one shown, none of it shifted sideways."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from engine import optional_arcade
from engine.environment import environment_of

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
    pytest.mark.filterwarnings("ignore:draw_text is an extremely slow function"),
    pytest.mark.filterwarnings("ignore:UIInputText is now a UIStyledWidget:DeprecationWarning"),
    pytest.mark.filterwarnings("ignore:.*style dict.*:DeprecationWarning"),
]

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tooling"))
P = 32.0
WADERS = {"pond": (560.0, 1340.0), "stream": (645.0, 650.0)}  # px: in the pond's shallows, in the carved stream
SIZE = (1280, 720)


def _project(tmp_path: Path) -> Path:
    import r4_river_mouth_study as study
    from hd2d_demo import SCENES
    from PIL import Image

    from engine import project_ops as ops

    project = study.make_project(tmp_path, "wading", carved=True)
    picture = Image.new("RGBA", (32, 48), (255, 255, 255, 255))  # 16 px a band: 0.58 m drawn (its 1 / cos(pitch))
    picture.paste((0, 0, 0, 255), (0, 16, 32, 32))
    (project / "assets" / "sprites").mkdir(parents=True, exist_ok=True)
    picture.save(project / "assets" / "sprites" / "bands.png")
    path = project / SCENES / "start.json"
    scene = ops.set_water(json.loads(path.read_text(encoding="utf-8")), study.pond_id(project), passable="wade",
                          wade_depth=0.45, depth=0.5, waves=0.5, reflection=0.5)
    scene = ops.set_river(scene, "brook", reflection=1.0)  # (a shallow stream mirrors faintly: all it can)
    for name, (x, y) in WADERS.items():
        scene["entities"].append({"id": f"wader_{name}", "name": f"Wader {name}", "sprite": "assets/sprites/bands.png",
                                  "x": x, "y": y})
    path.write_text(json.dumps(scene, indent=2) + "\n", encoding="utf-8")
    return project


def _measure(game: Any, name: str) -> dict[str, Any]:
    """The wader's bands above the water and in its reflection, in screen rows and columns."""
    from dataclasses import replace

    import numpy as np
    from PIL import Image

    from engine.physics_model import feet_y

    world, hd = game.window.hd2d_world, game.window.hd2d_renderer
    sprite = game.sprite(f"Wader {name}")
    x, y = sprite.center_x / P, feet_y(sprite) / P
    floor = min(h for h, _s in world.heights_at(x, y))
    sprite.mesh_entity_data["elevation"] = floor * P  # (stood on the bed, wading)

    def shot() -> Any:
        environment_of(game.window).room.water_steps, game.window.water_time = [], 3.0  # (the same waves every time)
        hd.camera.target = (x, y - 0.8, 0.8)
        hd._camera_ready = True
        img = Image.frombytes("RGB", SIZE, hd.draw(read=True)).transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        game.window.ctx.gc()  # (the GL objects dropped since, as a frame's flip would: HiddenGame.draw, #484)
        return np.asarray(img).astype(int)

    def pair() -> tuple[Any, Any]:
        here = shot()
        sprite.center_x += 4000.0
        try:
            return here, shot()
        finally:
            sprite.center_x -= 4000.0

    kept = hd.settings
    lit, lit_away = pair()
    hd.settings = replace(kept, water_reflections="sky")
    try:
        flat, flat_away = pair()
    finally:
        hd.settings = kept
    vp = hd.camera.view_projection(SIZE[0] / SIZE[1])
    c = [sum(vp[r][k] * (x, y, 0.035, 1.0)[k] for k in range(4)) for r in (0, 1, 3)]  # (its feet at the surface)
    col, waterline = (c[0] / c[2] * 0.5 + 0.5) * SIZE[0], round((0.5 - c[1] / c[2] * 0.5) * SIZE[1])
    half = abs(sprite.width) / P * 64.0 / 2.0 - 2.0  # (64 px a metre: inside the picture's sides, off its shadow)
    rows, cols = np.mgrid[0:SIZE[1], 0:SIZE[0]]
    inside = (cols > col - half) & (cols < col + half)
    above = inside & (rows < waterline) & (np.abs(flat - flat_away).max(axis=2) > 8)
    light, dark = above & (flat.mean(axis=2) > 120), above & (flat.mean(axis=2) < 50)
    # what the wader adds to the mirror alone, in red: its white redder, its black less red, than anything the
    # water mirrors without it (sky, grass, water)
    added = ((lit - lit_away) - (flat - flat_away))[..., 0]
    below = inside & (rows >= waterline)
    brighter, darker = below & (added > 4), below & (added < -4)
    dy, dx = np.nonzero(dark)
    if not len(dy):
        return {"floor_m": floor, "black_band_above_water": False}
    black = (int(dy.min()), int(dy.max()))
    low_h = waterline - black[1] - 1  # the bottom white band's height above the water (px)
    out: dict[str, Any] = {"floor_m": round(floor, 3), "waterline": waterline, "bottom_band_px_tall": low_h,
                           "black_rows": list(black), "top_band_px": int((light & (rows < black[0])).sum())}
    # (a row counts where a quarter of the picture's width shows it: not a stray pixel at its sides)
    width = int(inside[0].sum())
    dark_rows = np.nonzero(darker.sum(axis=1) >= width // 4)[0]
    if len(dark_rows):
        my, mx = np.nonzero(darker)
        out.update({"mirrored_black_rows": [int(dark_rows.min()), int(dark_rows.max())],
                    "sideways_px": round(float(mx.mean() - dx.mean()), 1),
                    "mirrored_top_px": int((brighter & (rows > dark_rows.max())).sum())})
    shown = np.nonzero((brighter | darker).sum(axis=1) >= width // 4)[0]
    if len(shown):
        out["first_mirror_row"] = int(shown.min())
        out["first_mirror_brighter"] = bool(brighter[shown.min()].sum() > darker[shown.min()].sum())
    near = (rows >= waterline) & (rows < waterline + max(1, low_h // 2))  # the mirrored bottom band's upper half
    out["near_waterline"] = {"brighter": int((brighter & near).sum()), "darker": int((darker & near).sum())}
    return out


def test_a_wading_character_is_mirrored_from_its_waterline_in_a_pond_and_a_stream(tmp_path: Path) -> None:
    from hd2d_demo import SCENES, HiddenGame

    game = HiddenGame(_project(tmp_path), size=SIZE)
    try:
        game.load(f"{SCENES}/start.json")
        game.step(30)
        seen = {name: _measure(game, name) for name in WADERS}
    finally:
        game.close()
    for name, m in seen.items():
        assert -0.4 < m["floor_m"] < -0.15 and m.get("bottom_band_px_tall", 0) > 8, (name, "wading, bands above", m)
        # anchored: brighter from the waterline (its bottom band), no gap, nothing from higher up just under it
        assert "first_mirror_row" in m and m["first_mirror_row"] - m["waterline"] <= 3, (name, "a gap", m)
        assert m["first_mirror_brighter"], (name, "not its bottom band at the waterline", m)
        near = m["near_waterline"]
        assert near["brighter"] > 100 and near["darker"] * 8 < near["brighter"], (name, "banded at the waterline", m)
        # then its black band, where and as tall as the mirror puts it, then its top band, not faded away
        assert "mirrored_black_rows" in m, (name, "no black band in the mirror", m)
        (m0, m1), (b0, b1), low = m["mirrored_black_rows"], m["black_rows"], m["bottom_band_px_tall"]
        assert abs(m0 - (m["waterline"] + low)) <= 0.25 * low + 3, (name, "black band misplaced", m)
        assert abs((m1 - m0) - (b1 - b0)) <= 0.25 * (b1 - b0) + 3, (name, "black band stretched or cut", m)
        assert m["mirrored_top_px"] > 0.45 * m["top_band_px"], (name, "the top washed out", m)
        assert abs(m["sideways_px"]) <= 2.0, (name, "shifted sideways", m)


MARCH_VS = """
#version 330
uniform int u_count;
in vec2 in_case; out vec2 v_case;
void main() {
    v_case = in_case;
    gl_Position = vec4((float(gl_VertexID) + 0.5) / float(u_count) * 2.0 - 1.0, 0.0, 0.0, 1.0);
    gl_PointSize = 1.0;
}
"""


def test_the_mirror_march_reaches_as_far_as_it_is_asked() -> None:
    """mirror_hit itself (the shared GLSL, compiled as the water's shaders have it), one pixel a case: a ray straight
    up (+z) from p0 = (0, 0, z0), a wall of depth 0.85 across the whole picture, u_vp mapping z to depth z / 10, so
    the ray meets the wall 8.5 - z0 along it: met (at that distance) within its reach (9 m: Stage 19A's water; 4.5
    m: Stage 19B's and the rivers'), not met beyond. Its last step is cut short at the reach, never stopped short of
    it (with growing steps, 7.6 m was its last sample short of 9 m)."""
    from array import array

    from hidden_windows import no_activate

    from engine.water import MIRROR_REACH_M, SHARED_GLSL

    arcade = optional_arcade.arcade
    fs = "#version 330\n" + SHARED_GLSL + """
in vec2 v_case;  // (f_color: declared there)
void main() { vec4 m = mirror_hit(vec3(0.0, 0.0, v_case.x), vec3(0.0, 0.0, 1.0), v_case.y); f_color = vec4(m.w, m.rgb); }
"""
    cases = [(8.0, 9.0), (8.9, 9.0), (9.4, 9.0), (1.0, 9.0), (4.4, MIRROR_REACH_M), (4.7, MIRROR_REACH_M),
             (1.0, MIRROR_REACH_M)]  # (where the wall stands along the ray, m; reach, m)
    with pytest.MonkeyPatch.context() as env:
        env.setenv("MESH_AUTOMATION", "1")
        no_activate()
        win = arcade.Window(64, 64, "Mesh mirror march check", visible=False, vsync=False)
        try:
            ctx = win.ctx
            prog = ctx.program(vertex_shader=MARCH_VS, fragment_shader=fs)
            wall = ctx.texture((1, 1), components=1, dtype="f4", data=array("f", [0.85]).tobytes())
            scene = ctx.texture((1, 1), components=4, data=bytes(4))
            target = ctx.texture((len(cases), 1), components=4, dtype="f4")
            fbo = ctx.framebuffer(color_attachments=[target])
            buffer = ctx.buffer(data=array("f", [v for at, reach in cases for v in (8.5 - at, reach)]).tobytes())
            points = ctx.geometry([arcade.gl.BufferDescription(buffer, "2f", ["in_case"])], mode=ctx.POINTS)
            prog["u_vp"] = (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0.2, 0, 0, 0, -1, 1)  # (column-major: ndc z = z / 5 - 1)
            prog["u_scene_depth"], prog["u_scene"], prog["u_count"] = 0, 1, len(cases)
            prog["u_screen"], prog["u_sky"] = (64.0, 64.0), (0.5, 0.5, 0.5)
            wall.use(0)
            scene.use(1)
            fbo.use()
            fbo.clear(color=(0, 0, 0, 0))
            with ctx.enabled_only():
                points.render(prog)
            raw = array("f")
            raw.frombytes(fbo.read(components=4, dtype="f4"))
            win.use()
            for obj in (buffer, fbo, target, scene, wall):  # (the program and geometry go with the window)
                obj.delete()
            ctx.gc()
        finally:
            win.close()
    met = [round(raw[i * 4], 3) for i in range(len(cases))]
    for (at, reach), t in zip(cases, met):
        if at <= reach:  # (to within a 32nd of its last step: 1.4 m out to 9 m, 0.3 m within 4.5 m)
            assert 0.0 <= t - at <= 0.05, ("not met where it stands", at, reach, met)
        else:
            assert t == -1.0, ("met beyond its reach", at, reach, met)
