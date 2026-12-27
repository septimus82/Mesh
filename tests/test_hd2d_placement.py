"""TD3-T3b: one owner for where a structure stands and how tall a character's picture is drawn
(engine.hd2d.placement). What is drawn is what is clicked and walked on: the renderer's matrix, picking's matrix,
the collision world's placed points and the lamp fixtures' inverse are one convention, and the billboard the
renderer draws is the one picking hits. No GL: the renderer's methods on stand-ins."""

from __future__ import annotations

import ast
import math
import random
import re
import unicodedata
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.hd2d import lighting, picking, world
from engine.hd2d import renderer as R
from engine.hd2d.camera import Camera, body_corners
from engine.hd2d.placement import PIXELS_PER_METRE as PPM
from engine.hd2d.placement import billboard_cos, billboard_stretch, elevation_px, model_space, place_point, placement, structure_placement
from engine.hd2d.settings import Structure
from tests._sources import python_files, text

pytestmark = pytest.mark.fast

REPO = Path(__file__).resolve().parents[1]
PITCHES = (20.0, 45.0, 59.9, 60.0, 75.0)


def _mat_point(m: list[list[float]], p: tuple[float, float, float]) -> tuple[float, ...]:
    return tuple(m[r][0] * p[0] + m[r][1] * p[1] + m[r][2] * p[2] + m[r][3] for r in range(3))


def _structures(n: int = 300) -> list[Structure]:
    rng = random.Random(3)
    turns = [0.0, 90.0, 180.0, 270.0, -90.0, 360.0, 720.0, -720.0]
    out = []
    for i in range(n):
        turn = turns[i] if i < len(turns) else rng.uniform(-720.0, 720.0)
        out.append(Structure("m.glb", rng.uniform(-2000, 2000), rng.uniform(-2000, 2000), rng.uniform(-64, 256), turn,
                             rng.uniform(0.05, 4.0), id=f"s{i}"))
    return out


def test_the_old_names_are_the_one_placement() -> None:
    assert R._placement is placement
    assert picking.placement is structure_placement
    assert world._place is place_point
    assert lighting._model_space is model_space
    assert R.Hd2dRenderer.elevation_of(SimpleNamespace(mesh_entity_data={"elevation": 48})) == 48.0


def test_matrix_point_and_inverse_forms_agree() -> None:
    rng = random.Random(5)
    for st in _structures():
        m = structure_placement(st)
        assert m == placement(st.x / PPM, st.y / PPM, st.elevation / PPM, st.rotation, st.scale)  # bit for bit
        at = (st.x / PPM, st.y / PPM, st.elevation / PPM)
        for _ in range(4):
            p = (rng.uniform(-5, 5), rng.uniform(-5, 5), rng.uniform(-1, 6))
            placed = place_point(p, at, st.rotation, st.scale)
            assert all(abs(a - b) <= 1e-12 * max(1.0, abs(b)) for a, b in zip(placed, _mat_point(m, p)))
            back = model_space(placed, st)
            assert all(abs(a - b) <= 1e-9 for a, b in zip(back, p))


def test_the_turn_is_anticlockwise_and_the_scale_comes_first() -> None:
    q = place_point((1.0, 0.0, 1.0), (10.0, 20.0, 3.0), 90.0, 2.0)
    assert q == pytest.approx((10.0, 22.0, 5.0), abs=1e-12)  # +x turned a quarter anticlockwise is +y, twice as far


def _renderer() -> SimpleNamespace:
    return SimpleNamespace(_sprite_texture=lambda texture: texture, elevation_of=R.Hd2dRenderer.elevation_of,
                           _quad=R.Hd2dRenderer._quad)


def _sprite(elevation: object = 0.0) -> SimpleNamespace:
    return SimpleNamespace(texture="t", center_x=320.0, bottom=96.0, width=32.0, height=56.0, scale_x=1.0,
                           mesh_entity_data={"elevation": elevation})


def _ray_to(cam: Camera, p: tuple[float, float, float]) -> tuple[tuple[float, ...], tuple[float, ...]]:
    f, _s, _u = cam.basis()
    if cam.ortho:
        return tuple(p[i] - f[i] * 20.0 for i in range(3)), tuple(f)
    eye = cam.eye()
    d = [p[i] - eye[i] for i in range(3)]
    n = math.sqrt(sum(v * v for v in d))
    return eye, tuple(v / n for v in d)


@pytest.mark.parametrize("ortho", [False, True])
@pytest.mark.parametrize("pitch", PITCHES)
@pytest.mark.parametrize("elevation", [0.0, 40.0, True, "48"])
def test_the_billboard_drawn_is_the_one_picked(pitch: float, ortho: bool, elevation: object) -> None:
    cam = Camera(pitch, 30.0, 15.0, ortho)
    sprite = _sprite(elevation)
    cam.target = (10.0, 3.0 - 0.8, 0.8)
    stretch = billboard_stretch(pitch)
    verts, _idx, _ranges = R.Hd2dRenderer._sprite_quads(_renderer(), [sprite], False, cam.right(), stretch=stretch)
    drawn = [tuple(verts[i * 9:i * 9 + 3]) for i in range(4)]  # (x0 bottom, x1 bottom, x0 top, x1 top)
    z = elevation_px(sprite) / PPM
    follow = body_corners(sprite.center_x / PPM, sprite.bottom / PPM, z, sprite.width / PPM, sprite.height / PPM, cam)
    for a, b in zip(sorted(drawn), sorted(follow)):  # (the drawn quad is float32)
        assert a == pytest.approx(b, abs=1e-5)
    centre = tuple(sum(c[i] for c in follow) / 4 for i in range(3))
    for corner in follow:
        inside = tuple(corner[i] + (centre[i] - corner[i]) * 0.01 for i in range(3))
        outside = tuple(corner[i] - (centre[i] - corner[i]) * 0.01 for i in range(3))
        assert picking._billboard_hit(*_ray_to(cam, inside), sprite, cam.right(), stretch) is not None
        assert picking._billboard_hit(*_ray_to(cam, outside), sprite, cam.right(), stretch) is None


def test_the_stretch_is_one_over_the_clamped_cosine() -> None:
    assert billboard_stretch(0.0) == 1.0
    assert billboard_stretch(45.0) == 1.0 / math.cos(math.radians(45.0))
    assert billboard_stretch(60.0) == pytest.approx(2.0, abs=1e-12)
    assert billboard_stretch(75.0) == 2.0 and billboard_cos(89.0) == 0.5  # never more than twice as tall


def test_the_floors_walked_on_are_the_floors_drawn() -> None:
    from engine.hd2d.glb import load_glb
    from engine.hd2d.settings import Hd2dSettings

    path = REPO / "tooling" / "hd2d_assets" / "stone_crossing.glb"
    model = load_glb(path)
    sts = tuple(Structure("c.glb", 400.0 + 300 * i, 200.0, 16.0 * i, turn, scale, id=f"c{i}")
                for i, (turn, scale) in enumerate([(0.0, 1.0), (37.0, 0.8), (90.0, 1.3), (215.0, 1.0)]))
    w = world.World(Hd2dSettings(structures=sts), {"c.glb": model})
    by_floor: dict[str, list[tuple[tuple[float, float, float], ...]]] = {}
    for s in w.surfaces:
        by_floor.setdefault(s.floor, []).append(s.corners)
    checked = 0
    for st in sts:
        m = structure_placement(st)
        for col in model.colliders:
            if col.kind == "wall":
                continue
            drawn = [tuple(_mat_point(m, p) for p in tri) for tri in col.triangles]
            got = by_floor.get(f"{st.id}/{col.node}", [])
            for corners in got:
                assert any(all(a == pytest.approx(b, abs=1e-12) for a, b in zip(corners, tri)) for tri in drawn)
                checked += 1
    assert checked > 0


def test_a_turned_wall_is_the_turned_box() -> None:
    """world._wall (left in place: its turned box keeps its own cos and sin) agrees with place_point."""
    for turn in (37.0, 215.0, -20.0):
        wall = world._wall("w", (-1.0, -0.25, 0.0), (1.0, 0.25, 2.0), (5.0, 6.0, 0.0), turn, 1.5)
        assert wall.turned is not None
        cx, cy, hw, hd, c, s = wall.turned
        assert (cx, cy) == pytest.approx(place_point((0.0, 0.0, 0.0), (5.0, 6.0, 0.0), turn, 1.5)[:2], abs=1e-12)
        for (px, py), inside in (((0.95, 0.2), True), ((1.05, 0.0), False), ((0.0, 0.3), False)):
            x, y, _ = place_point((px, py, 0.0), (5.0, 6.0, 0.0), turn, 1.5)
            assert wall.overlaps(x, y, 0.0, 0.0) is inside


def test_the_collision_world_keeps_its_own_float_order() -> None:
    """place_point is the collision world's formula, evaluated in its order (no ulp drift in colliders)."""
    rng = random.Random(13)
    for _ in range(200):
        p = (rng.uniform(-5, 5), rng.uniform(-5, 5), rng.uniform(0, 5))
        at, turn, k = (rng.uniform(-90, 90), rng.uniform(-90, 90), rng.uniform(0, 4)), rng.uniform(-720, 720), rng.uniform(0.05, 4)
        c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
        assert place_point(p, at, turn, k) == (at[0] + (c * p[0] - s * p[1]) * k, at[1] + (s * p[0] + c * p[1]) * k,
                                               at[2] + p[2] * k)


# The same convention, written out where it runs per vertex or per test point (hot loops, px units), is not moved
# into engine.hd2d.placement. Each spot is run here (the real code: called, or its own statements compiled from its
# source) at turns past 360 and below 0, and must place what place_point places.
TURNS = (-437.0, -63.0, 37.0, 200.0, 413.0)  # (never a multiple of 90: a sign slip there can look right)


def _scatter_layer_nodes() -> tuple[ast.FunctionDef, ast.Assign, ast.For]:
    tree = ast.parse((REPO / "engine/hd2d/scatter_layer.py").read_text(encoding="utf-8"))
    parts = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "parts")
    loop = next(n for n in ast.walk(tree) if isinstance(n, ast.For) and any(
        isinstance(b, ast.Assign) and "wx, wy, wz" in ast.unparse(b.targets[0]) for b in n.body))
    turn_cs = max((n for n in ast.walk(tree) if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "(c, s)"
                   and n.lineno < loop.lineno and n.lineno > parts.end_lineno), key=lambda n: n.lineno)
    return parts, turn_cs, loop


def _run(node: ast.stmt, names: dict) -> dict:
    exec(compile(ast.Module(body=[node], type_ignores=[]), "scatter_layer.py", "exec"), names)  # noqa: S102
    return names


@pytest.mark.parametrize("turn", TURNS)
def test_scatter_sprite_parts_turn_as_structures_do(turn: float) -> None:
    """scatter_layer's ``parts``: a sprite attached to a turned, sized instance stands where place_point puts it."""
    from engine.hd2d import scatter_layer

    parts, _cs, _loop = _scatter_layer_nodes()
    calls: list[tuple] = []
    part = SimpleNamespace(at=(0.7, -0.3, 0.4), cell=1, frames=1, scale=1.0, streams=False, flex=0.0, cast=False)
    asset = SimpleNamespace(id="a", frames=1, streams=False, flex=0.0, sprite_parts=lambda: [(1, part)])
    names = _run(parts, {"math": math, "PX": scatter_layer.PX, "asset": asset, "cells": [0], "SLOTS": {("a", 1): 0},
                         "seed_of": lambda *a: 0, "sprite": lambda *a: calls.append(a)})
    names["parts"](320, 160, turn, 1.3, 2.0)
    (_cell, _frames, x, y, z, *_rest), = calls
    assert (x, y, z) == place_point(part.at, (320 / scatter_layer.PX, 160 / scatter_layer.PX, 2.0), turn, 1.3)


@pytest.mark.parametrize("turn", TURNS)
def test_scatter_model_vertices_turn_as_structures_do(turn: float) -> None:
    """scatter_layer's per-vertex loop (its own ``c, s`` from the instance's turn): each vertex where place_point puts it."""
    from array import array

    _parts, cs, loop = _scatter_layer_nodes()
    v = array("f", [0.5, -1.25, 0.75, 1, 0, 0, 0, 0, 2.0, 0.25, 1.5, 0, 1, 0, 0, 0])
    names = _run(cs, {"math": math, "turn": turn})
    names.update(v=v, k=1.4, fx=7.0, fy=-3.0, z=0.5, verts=array("f"), placed=array("f"))
    _run(loop, names)
    assert len(names["verts"]) == 16 and len(names["placed"]) == 6  # (2 vertices: never a loop that checked nothing)
    for i, placed in enumerate(zip(*[iter(names["placed"])] * 3)):
        want = place_point(tuple(v[i * 8:i * 8 + 3]), (7.0, -3.0, 0.5), turn, 1.4)
        assert placed == pytest.approx(want, abs=1e-4)  # (stored as float32)


def _model(colliders: list, quad: tuple[float, float, float, float] | None = None) -> object:
    from array import array

    from engine.hd2d.glb import Collider, Material, Model, Part

    x0, y0, x1, y1 = quad or (-0.5, -0.5, 0.5, 0.5)
    vertices = array("f", [c for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)) for c in (x, y, 0, 0, 0, 1, 0, 0)])
    return Model(Path("m.glb"), [Part("quad", Material("m", None), vertices, array("I", [0, 1, 2, 0, 2, 3]))],
                 [Collider(f"c{n}", kind, tris, lo, hi) for n, (kind, tris, lo, hi) in enumerate(colliders)])


def _context(model: object, turn: float, scale: float = 1.2) -> tuple:
    from engine import project_ops as ops

    room = {"entities": [], "settings": {"world_width": 2048, "world_height": 2048, "hd2d": {
        "ground": {"from": [0, 0], "to": [2048, 2048]},
        "structures": [{"id": "s", "model": "m.glb", "x": 1000.0, "y": 900.0, "rotation": turn, "scale": scale}]}}}
    ground, spots, _routes = ops.scatter_context(room, {"m.glb": model})
    return ground, spots, lambda p: place_point(p, (1000.0, 900.0, 0.0), turn, scale * PPM)


@pytest.mark.parametrize("turn", TURNS)
def test_scatter_keeps_off_a_turned_footprint_where_it_stands(turn: float) -> None:
    """project_ops' footprint centres and scatter's turned-box test (the real ``scatter_context``): an off-centre
    wall 2 m along the model's x stands where place_point puts it, not where a turn the other way would."""
    ground, _spots, at = _context(_model([("wall", [], (2.0, 0.8, 0.0), (10.0, 1.2, 2.0))]), turn)  # (off both axes)
    assert ground.structure(*at((9.0, 1.1, 0.0))[:2])  # on the wall, 3 m from its middle
    assert not ground.structure(*at((10.6, 1.1, 0.0))[:2])  # past its end
    assert not ground.structure(*at((5.5, 4.0, 0.0))[:2])  # beside it
    assert not ground.structure(*at((-4.0, -1.0, 0.0))[:2])  # (where it would be turned half round)


@pytest.mark.parametrize("turn", TURNS)
def test_scatter_keeps_off_a_turned_drawn_shape_where_it_is_drawn(turn: float) -> None:
    """A model with no colliders is kept off by its drawn triangles (scatter's ``drawn`` inverse, project_ops' shapes)."""
    ground, _spots, at = _context(_model([], quad=(2.0, 0.8, 10.0, 1.2)), turn)  # (off both axes)
    assert ground.structure(*at((9.0, 1.1, 0.0))[:2])
    assert not ground.structure(*at((10.6, 1.1, 0.0))[:2])
    assert not ground.structure(*at((5.5, 4.0, 0.0))[:2])
    assert not ground.structure(*at((-4.0, -1.0, 0.0))[:2])


@pytest.mark.parametrize("turn", TURNS)
def test_the_way_onto_a_turned_ramp_is_where_its_foot_is(turn: float) -> None:
    """project_ops' "way onto" spot: the foot of a floor collider, turned and sized as the structure is."""
    ramp = ("floor", [((2.0, 0.5, 0.0), (2.0, 1.5, 0.0), (4.0, 1.0, 1.0))], (2.0, 0.5, 0.0), (4.0, 1.5, 1.0))  # (foot off both axes)
    _ground, spots, at = _context(_model([ramp]), turn)
    (label, where), = [s for s in spots if s[0].startswith("the way onto")]
    assert where == pytest.approx(at((2.0, 1.0, 0.0))[:2], abs=1e-9)


def _stretch_copies(tree: ast.AST) -> list[tuple[int, str]]:
    """Lines that clamp a cosine (``max(<number>, cos(...))``: "max") or turn by a rotation (``radians(x.rotation)``:
    what it is read from, "x")."""
    def is_cos(n: ast.AST) -> bool:
        return isinstance(n, ast.Call) and (getattr(n.func, "id", None) == "cos" or getattr(n.func, "attr", None) == "cos")

    found = []
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call):
            continue
        name = getattr(n.func, "id", None) or getattr(n.func, "attr", None)
        if name == "max" and any(isinstance(a, ast.Constant) and isinstance(a.value, (int, float)) for a in n.args) \
                and any(is_cos(a) for a in n.args):
            found.append((n.lineno, "max"))
        if name == "radians" and n.args and isinstance(n.args[0], ast.Attribute) and n.args[0].attr == "rotation":
            found.append((n.lineno, ast.unparse(n.args[0].value)))
    return found


def _may_hold_a_copy(source: str) -> bool:
    """Whether ``source`` spells the names a _stretch_copies finding needs, so it must be parsed (~35 of ~1,060 files).
    NFKC, as the parser reads identifiers. (A file that does not parse fails tests/test_layer_boundaries.py.)"""
    spelled = unicodedata.normalize("NFKC", source)
    return any(all(name in spelled and re.search(rf"\b{name}\b", spelled) for name in pair) for pair in (("max", "cos"), ("radians", "rotation")))


def test_the_pre_check_flags_every_spelling_the_scan_reports() -> None:
    for source in ("max(0.4, cos(p))", "builtins . max(0.4, math.\\\ncos(p))", "max(1, \uff43os(p))",
                   "radians(s.rotation)", "math.radians(\n s . rotation)", "radi\uff41ns(s.rotation)"):
        assert _stretch_copies(ast.parse(source)) and _may_hold_a_copy(source), source
    assert not _may_hold_a_copy("maximum = cos(p)\nradians(p)")


def test_one_definition_of_the_stretch_and_the_structure_turn() -> None:
    """Only engine.hd2d.placement clamps the billboard's cosine or turns a structure by its rotation, however spelt."""
    found = []
    for path in python_files(REPO / "engine"):
        source = text(path)
        if path.name != "placement.py" and _may_hold_a_copy(source):
            ponds = path.name == "water.py" and path.parent.name == "engine"  # (a pond turns by its own rotation)
            found += [f"{path.relative_to(REPO)}:{line}" for line, of in
                      _stretch_copies(ast.parse(source))
                      if not (ponds and of in ("water", "w"))]
    assert found == []
    assert _stretch_copies(ast.parse("h = 1.0 / max(0.4, cos(radians(p)))\nc = cos(radians(s.rotation))")) == [
        (1, "max"), (2, "s")]


@pytest.mark.parametrize("elevation, plane", [("high", 0.0), (True, 0.0), ("48", 0.0), (48, 1.5)])
def test_studio_picks_a_badly_raised_character_on_the_plane_it_is_drawn(elevation: object, plane: float) -> None:
    """F3 in Studio: what is under the mouse (Hd2dView._under: picking, then the plane it is dragged on) takes a
    character's elevation as the renderer draws it; a malformed one ("high", true, "48") is ground level, never a crash."""
    from engine.studio_hd2d import Hd2dView

    sprite = _sprite(elevation)
    sprite.mesh_entity_data["id"] = "hero"
    cam = Camera(45.0, 30.0, 15.0, False)
    cam.target = (sprite.center_x / PPM, sprite.bottom / PPM, 0.8)
    drawn_z = R.Hd2dRenderer.elevation_of(sprite) / PPM
    middle = (sprite.center_x / PPM, sprite.bottom / PPM, drawn_z + sprite.height / PPM * billboard_stretch(45.0) / 2)
    view = SimpleNamespace(renderer=SimpleNamespace(_sprites=lambda: [sprite], models={}), camera=cam,
                           picker=picking.Picker(), structures=lambda: [], ray=lambda x, y: _ray_to(cam, middle),
                           _markers_hit=lambda o, d: [], _water_at=lambda o, d: None)
    assert Hd2dView._under(view, 0.0, 0.0) == [("entity", "hero", plane)]
