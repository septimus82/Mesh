"""The lamps' shadow maps after only the faces that can see a change were drawn again (Lighting.invalidate with boxes) are
the maps with everything drawn again, texel for texel: over random moves, turns, sizes, comings and goings of structures,
scattered models and sculpted ground round random lamps, the edges of their reach included. The old algorithm (every
batch into all six faces of every lamp) is kept here, as the oracle. Hidden window only. GL-gated: set MESH_GL_SMOKE=1."""

from __future__ import annotations

import json
import math
import os
import random
import sys
from pathlib import Path
from typing import Any, Iterator

import pytest

from engine import optional_arcade

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
    pytest.mark.filterwarnings("ignore:draw_text is an extremely slow function"),  # (the game's own HUD prompt)
]

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tooling"))
PX = 32.0
FACE = 256  # px a face here: a quarter of the texels, for software drawing's sake
KINDS = ("crate", "barrel", "wall_2m", "fence_2m", "lamp_post", "cottage", "bridge_6m", "stairs")


def _room(root: Path, first: str, seed: int) -> str:
    """A 30 x 20 m room of the kit's models at random, with three lamps: two that cast shadows, one that doesn't."""
    rng = random.Random(seed)
    scene = json.loads((root / first).read_text(encoding="utf-8"))
    hd2d = scene["settings"]["hd2d"]
    hd2d["shadow_resolution"] = 1024
    hd2d["structures"] = [
        {"id": f"s{i}", "model": f"assets/models/{KINDS[i % len(KINDS)]}.glb", "x": rng.uniform(2, 28) * PX,
         "y": rng.uniform(2, 18) * PX, "rotation": rng.choice((0.0, 90.0, rng.uniform(0, 360))),
         "scale": rng.uniform(0.6, 1.4)} for i in range(24)]
    lamps = [(rng.uniform(6, 24), rng.uniform(5, 15), rng.uniform(1.0, 4.0), rng.uniform(3.0, 7.0)) for _ in range(3)]
    hd2d["structures"] += [{"id": f"post{i}", "model": "assets/models/lamp_post.glb", "x": x * PX, "y": y * PX,
                            "elevation": (z - 2.5) * PX} for i, (x, y, z, _r) in enumerate(lamps)]
    scene["lights"] = [{"id": f"lamp{i}", "x": x * PX, "y": y * PX, "elevation": z * PX, "radius": r * PX,
                        "color": "#ffcc88", "mode": "soft"} for i, (x, y, z, r) in enumerate(lamps)]
    scene["entities"] = [e for e in scene.get("entities", []) if e.get("tag") == "player"]
    name = first.replace(".json", f"_lamps{seed}.json")
    (root / name).write_text(json.dumps(scene), encoding="utf-8")
    return name


class Maps:
    def __init__(self, root: Path) -> None:
        import hd2d_demo

        from engine.project_scaffold import create_project

        create_project(root, "Lamp maps", "hd2d_rpg")
        config = json.loads((root / "config.json").read_text(encoding="utf-8"))
        config.update(width=480, height=270, vsync=False, master_volume=0.0, tour_completed=True)
        (root / "config.json").write_text(json.dumps(config), encoding="utf-8")
        self.root, self.first = root, str(config["start_scene"])
        self.game = hd2d_demo.HiddenGame(root, (480, 270))
        self.window = self.game.window
        assert not self.window.visible

    def load(self, seed: int) -> Any:
        self.window.load_scene(_room(self.root, self.first, seed))
        self.game.step(1)
        hd = self.window.hd2d_renderer
        assert self.window.hd2d_error is None and hd is not None and hd.lighting.point_rows == 2
        self.asked: list[Any] = []  # what the frame's shadows were drawn from
        original = hd.lighting.render_shadows

        def watched(statics: Any, *args: Any, **kwargs: Any) -> None:
            self.asked = [statics, kwargs["spans"]]
            original(statics, *args, **kwargs)

        hd.lighting.render_shadows = watched
        return hd

    def atlas(self, hd: Any) -> bytes:
        """The lamps' maps' depths, every texel."""
        from pyglet import gl

        texture = hd.lighting.point_map
        data = (gl.GLfloat * (texture.width * texture.height))()
        gl.glBindTexture(gl.GL_TEXTURE_2D, texture.glo)
        gl.glPixelStorei(gl.GL_PACK_ALIGNMENT, 1)
        gl.glGetTexImage(gl.GL_TEXTURE_2D, 0, gl.GL_DEPTH_COMPONENT, gl.GL_FLOAT, data)
        return bytes(data)

    def whole(self, hd: Any) -> bytes:
        """The same maps with everything drawn again: every caster into every face, but for the lamp's own fixture."""
        from engine.hd2d.lighting import _column_major

        statics, spans = self.asked
        light, ctx = hd.lighting, hd.ctx
        previous, fbo, prog = ctx.active_framebuffer, light.point_fbo, light.lamp_caster
        fbo.use()
        fbo.clear(depth=1.0)
        ctx.enable(ctx.DEPTH_TEST)
        for i, lamp in enumerate(light.lamps):
            slot = light.lamp_slots[i]
            if slot < 0:
                continue
            prog["u_lamp"] = (lamp.x / PX, lamp.y / PX, lamp.elevation / PX, lamp.radius / PX)
            for face in range(6):
                fbo.viewport = (face * FACE, slot * FACE, FACE, FACE)
                prog["u_vp"] = _column_major(light.face_vps[slot * 6 + face])
                for draw in statics:
                    prog["u_model"] = draw[2]
                    if id(draw) not in spans:
                        draw[0].render(prog)
                        continue
                    for sid, first, count in spans[id(draw)]:
                        if sid not in light.fixtures[i]:
                            draw[0].render(prog, first=first, vertices=count)
        fbo.viewport = (0, 0, *light.point_map.size)
        previous.use()
        return self.atlas(hd)


@pytest.fixture(scope="module")
def maps(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Maps]:
    from engine.hd2d import lighting

    with pytest.MonkeyPatch.context() as patch:
        base = tmp_path_factory.mktemp("lampmaps")
        patch.setenv("MESH_SAVE_DIR", str(base / "saves"))
        patch.setenv("MESH_USER_DIR", str(base / "user"))
        patch.delenv("MESH_REPO_ROOT", raising=False)
        patch.setattr(lighting, "POINT_FACE", FACE)
        it = Maps(base / "game")
        try:
            yield it
        finally:
            it.game.close()


def _at_the_edge(rng: random.Random, hd: Any, st: Any) -> tuple[float, ...]:
    """Beside a lamp at its height, the structure's nearest side a hair within or past the lamp's reach."""
    lamp = rng.choice(hd.lighting.lamps[:2])
    lo, hi = hd.models[st.model].bounds()
    gap = lamp.radius / PX + rng.choice((-0.2, -0.02, -0.001, 0.0, 0.001, 0.02))
    side = rng.choice((-1, 1))
    out = gap - (lo[0] if side > 0 else -hi[0])
    across = rng.choice((0.0, 0.0, rng.uniform(-2, 2)))
    return (lamp.x + side * out * PX, lamp.y + across * PX, lamp.elevation - (lo[2] + hi[2]) / 2 * PX, 0.0, 1.0)


def _somewhere(rng: random.Random, hd: Any) -> tuple[float, ...]:
    """Mostly round a lamp (under it, over it, beside it, across two of its faces), sometimes anywhere."""
    lamp = rng.choice(hd.lighting.lamps)
    far = lamp.radius / PX + 3
    if rng.random() < 0.2:
        return rng.uniform(0, 30) * PX, rng.uniform(0, 20) * PX, 0.0, rng.uniform(0, 360), rng.uniform(0.5, 2)
    turn, out = rng.uniform(0, math.tau), rng.uniform(0, far)
    return (lamp.x + math.cos(turn) * out * PX, lamp.y + math.sin(turn) * out * PX,
            rng.choice((0.0, rng.uniform(-2, 8) * PX)), rng.choice((0.0, 45.0, rng.uniform(0, 360))), rng.uniform(0.3, 2.5))


def _change(rng: random.Random, hd: Any, kind: str, strewn: list[Any]) -> None:
    structures = {st.id: st for st in hd.settings.structures}
    if kind in ("move", "edge"):
        for _ in range(rng.choice((1, 1, 3))):  # (several between two frames: each place on the way counts)
            sid = rng.choice(sorted(hd.live))
            hd.set_live(sid, *(_somewhere(rng, hd) if kind == "move" else _at_the_edge(rng, hd, structures[sid])))
    elif kind == "live":
        hd.set_live_ids(rng.sample(sorted(structures), 3))
    elif kind == "hide":
        hd.set_hidden_ids(frozenset(rng.sample(sorted(structures), rng.randrange(6))))
    elif kind == "preview":
        x, y, z, turn, scale = _somewhere(rng, hd)
        hd.set_preview(rng.choice((None, "assets/models/crate.glb", "assets/models/cottage.glb")), x, y, z, turn, scale)
    elif kind == "scatter":
        layer = hd.ensure_scatter()
        x, y, *_ = _somewhere(rng, hd)
        row = ("rock_medium", (round(x), round(y), rng.randrange(360), rng.randrange(80, 300)))
        gone = strewn.pop(rng.randrange(len(strewn))) if len(strewn) > 2 else None
        strewn.append(row)
        layer.apply([(*row, True)] + ([(*gone, False)] if gone else []))
    else:
        ground = hd.ensure_terrain()
        x, y, *_ = _somewhere(rng, hd)
        hd.update_terrain(ground, ground.sculpt(rng.choice(("raise", "raise", "lower")), min(max(x, 0.0), 900.0),
                                                min(max(y, 0.0), 600.0), 96.0, rng.uniform(20, 150)))


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_the_maps_drawn_in_part_are_the_maps_drawn_whole(maps: Maps, seed: int) -> None:
    rng = random.Random(100 + seed)
    hd = maps.load(seed)
    light = hd.lighting
    hd.draw()
    before = maps.atlas(hd)
    assert light.lamp_map_renders == 1 and before == maps.whole(hd), "the room's first maps"
    hd.set_live_ids(["s0", "s2", "s5"])
    strewn: list[Any] = []
    kinds = ["move"] * 14 + ["edge"] * 10 + ["live", "hide", "hide", "preview", "preview", "scatter", "scatter"]
    rng.shuffle(kinds)
    changed = 0
    for number, kind in enumerate(kinds + ["ground", "scatter", "ground", "ground", "move"]):
        _change(rng, hd, kind, strewn)
        hd.draw()
        now = maps.atlas(hd)
        assert now == maps.whole(hd), f"step {number}: {kind}"
        changed += now != before
        before = now
    assert changed >= 12, "the changes showed"


def test_the_picture_is_the_one_with_every_map_drawn_again(maps: Maps) -> None:
    rng = random.Random(9)
    hd = maps.load(4)
    hd.draw()
    hd.set_live_ids(["s0", "s2", "s5"])
    seen = set()
    for _ in range(6):
        _change(rng, hd, "move", [])
        now = hd.draw(read=True)
        hd.lighting.invalidate()
        assert hd.draw(read=True) == now
        seen.add(now)
    assert len(seen) > 3


def test_what_casts_no_lamp_shadow_draws_no_lamp_map_again(maps: Maps) -> None:
    """A campfire's logs and flames as it is carried or relit (the layer ``_fires`` keeps), and grass under a brush."""
    from engine.hd2d.scatter_layer import ScatterLayer

    hd = maps.load(5)
    hd.ensure_scatter()
    hd.draw()
    faces = hd.lighting.lamp_face_renders
    lamp = hd.lighting.lamps[0]
    fires = ScatterLayer(hd, {}, hd.ground_height)
    try:
        for step in range(3):
            fires.set_instances({"campfire": [(round(lamp.x) + step, round(lamp.y), 0, 100)]})
            hd.scatter.apply([("grass_tuft", (round(lamp.x) + 9 * step, round(lamp.y), 0, 100), True)])
            hd.draw()
        assert hd.lighting.lamp_face_renders == faces
        hd.scatter.apply([("rock_medium", (round(lamp.x) + 40, round(lamp.y), 0, 100), True)])
        hd.draw()
        assert hd.lighting.lamp_face_renders > faces
    finally:
        fires.release()


def test_a_hill_levelled_under_a_lamp_takes_its_shadow_with_it(maps: Maps) -> None:
    """The hill reached into the lamp's light; the ground it leaves doesn't: what was there before counts too."""
    from engine.hd2d.lighting import face_matrices

    hd = maps.load(6)
    ground, light = hd.ensure_terrain(), hd.lighting
    hd.draw()
    for i, lamp in enumerate(light.lamps[:2]):  # (raised: the flat ground is 1.5 m out of their reach)
        object.__setattr__(lamp, "elevation", lamp.radius + 1.5 * PX)
        light.face_vps[i * 6:i * 6 + 6] = face_matrices(light._lamp_pos(lamp), lamp.radius / PX)
    light.invalidate()
    hd.draw()
    flat, lamp = maps.atlas(hd), light.lamps[0]
    assert flat == maps.whole(hd), "told that all may have changed, nothing worked out for the lamps as they were is kept"
    hd.update_terrain(ground, ground.sculpt("raise", lamp.x, lamp.y, 96.0, 4 * PX))
    hd.draw()
    assert maps.atlas(hd) != flat
    hd.update_terrain(ground, ground.sculpt("lower", lamp.x, lamp.y, 96.0, 4 * PX))
    hd.draw()
    assert maps.atlas(hd) == maps.whole(hd) == flat
    # A rock on ground that rises, still below the light: the rock comes into it; and goes
    rock = ("rock_medium", (round(lamp.x), round(lamp.y), 0, 300))
    hd.ensure_scatter().apply([(*rock, True)])
    hd.draw()
    low = maps.atlas(hd)
    hd.update_terrain(ground, ground.sculpt("raise", lamp.x, lamp.y, 96.0, 1.2 * PX))
    hd.draw()
    high = maps.atlas(hd)
    assert high == maps.whole(hd) and high not in (low, flat)
    hd.scatter.apply([(*rock, False)])
    hd.draw()
    assert maps.atlas(hd) == maps.whole(hd) == flat


def test_a_turned_scattered_model_is_inside_the_box_its_chunk_is_said_to_fill(maps: Maps) -> None:
    """Turned 45 degrees its corners reach farther than its sides: lamps, and what is in the picture, go by the box."""
    layer = maps.load(7).ensure_scatter()
    for i, name in enumerate(("rock_medium", "boulder", "tree_small")):
        for turn in range(0, 360, 15):
            layer.set_instances({name: [(320 * i + 100, 100, turn, 300)]})
            ((key, placed),) = layer.cast.items()
            lo, hi = layer.boxes[key]
            for k in range(3):
                assert lo[k] - 1e-4 <= min(placed[k::3]) and max(placed[k::3]) <= hi[k] + 1e-4, (name, turn)
