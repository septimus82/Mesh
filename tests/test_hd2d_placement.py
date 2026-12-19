"""TD3-T3b: one owner for where a structure stands and how tall a character's picture is drawn
(engine.hd2d.placement). What is drawn is what is clicked and walked on: the renderer's matrix, picking's matrix,
the collision world's placed points and the lamp fixtures' inverse are one convention, and the billboard the
renderer draws is the one picking hits. No GL: the renderer's methods on stand-ins."""

from __future__ import annotations

import ast
import math
import random
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.hd2d import lighting, picking, world
from engine.hd2d import renderer as R
from engine.hd2d.placement import billboard_cos, billboard_stretch, elevation_px, model_space, place_point, placement, structure_placement
from engine.hd2d.settings import PIXELS_PER_METRE as PPM
from engine.hd2d.settings import Structure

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


def _ray_to(cam: R.Camera, p: tuple[float, float, float]) -> tuple[tuple[float, ...], tuple[float, ...]]:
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
    cam = R.Camera(pitch, 30.0, 15.0, ortho)
    sprite = _sprite(elevation)
    cam.target = (10.0, 3.0 - 0.8, 0.8)
    stretch = billboard_stretch(pitch)
    verts, _idx, _ranges = R.Hd2dRenderer._sprite_quads(_renderer(), [sprite], False, cam.right(), stretch=stretch)
    drawn = [tuple(verts[i * 9:i * 9 + 3]) for i in range(4)]  # (x0 bottom, x1 bottom, x0 top, x1 top)
    z = elevation_px(sprite) / PPM
    follow = R.body_corners(sprite.center_x / PPM, sprite.bottom / PPM, z, sprite.width / PPM, sprite.height / PPM, cam)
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


# The same convention, written out where it runs per vertex or per test point (hot loops, px units): each spot's
# expression, read from the source, must agree with place_point / model_space. Changing one means changing this.
SPOTS = [
    ("engine/hd2d/scatter_layer.py", "fx + (c * ax - s * ay) * k, fy + (s * ax + c * ay) * k, z + az * k", "place"),
    ("engine/hd2d/scatter_layer.py", "fx + c * px - s * py, fy + s * px + c * py, z + pz", "place_prescaled"),
    ("engine/hd2d/scatter.py", "(dx * c + dy * sn) / k, (dy * c - dx * sn) / k", "inverse"),
    ("engine/hd2d/scatter.py", "lx = (x - cx) * c - (y - cy) * sn|ly = (x - cx) * sn + (y - cy) * c", "inverse_negated_turn"),
    ("engine/project_ops.py",
     'float(s["x"]) + mx * math.cos(a) - my * math.sin(a), float(s["y"]) + mx * math.sin(a) + my * math.cos(a)',
     "place_px"),
]


@pytest.mark.parametrize("path, expr, form", SPOTS)
def test_the_rotation_spots_left_in_place_agree(path: str, expr: str, form: str) -> None:
    source = (REPO / path).read_text(encoding="utf-8")
    parts = expr.split("|")  # (an expression over two lines: each line's assignment)
    for part in parts:
        assert part in source, f"{path} changed its placement expression: keep it equal to engine.hd2d.placement"
    joined = ", ".join(part.split(" = ", 1)[-1] for part in parts) if len(parts) > 1 else expr
    code = compile(ast.Expression(ast.parse(joined, mode="eval").body), path, "eval")
    rng = random.Random(11)
    for _ in range(50):
        turn, k = rng.uniform(-720.0, 720.0), rng.uniform(0.05, 4.0)
        p = (rng.uniform(-3, 3), rng.uniform(-3, 3), rng.uniform(0, 3))
        at = (rng.uniform(-50, 50), rng.uniform(-50, 50), rng.uniform(0, 4))
        c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
        placed = place_point(p, at, turn, k)
        if form == "place":
            got = eval(code, {"c": c, "s": s, "ax": p[0], "ay": p[1], "az": p[2], "k": k, "fx": at[0], "fy": at[1],
                              "z": at[2]})
            assert tuple(got) == placed  # bit for bit: the same expression
        elif form == "place_prescaled":
            got = eval(code, {"c": c, "s": s, "px": p[0] * k, "py": p[1] * k, "pz": p[2] * k, "fx": at[0],
                              "fy": at[1], "z": at[2]})
            assert tuple(got) == pytest.approx(placed, abs=1e-12)
        elif form == "inverse":
            got = eval(code, {"c": c, "sn": s, "k": k, "dx": placed[0] - at[0], "dy": placed[1] - at[1]})
            assert tuple(got) == pytest.approx(p[:2], abs=1e-9)
        elif form == "inverse_negated_turn":
            a = math.radians(-turn)
            got = eval(code, {"c": math.cos(a), "sn": math.sin(a), "x": placed[0], "y": placed[1], "cx": at[0],
                              "cy": at[1]})
            assert tuple(got) == pytest.approx((p[0] * k, p[1] * k), abs=1e-9)
        else:
            got = eval(code, {"math": math, "a": math.radians(turn), "s": {"x": at[0], "y": at[1]},
                              "mx": p[0] * k, "my": p[1] * k})
            assert tuple(got) == pytest.approx(placed[:2], abs=1e-12)


def test_one_definition_of_the_stretch_and_the_structure_turn() -> None:
    """Only engine.hd2d.placement writes the billboard's clamped cosine or turns a structure by its rotation."""
    found = []
    for path in sorted((REPO / "engine").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        for needle in ("max(0.5, math.cos(", "radians(st.rotation)", "radians(rotation_deg)"):
            if needle in text and path.name != "placement.py":
                found.append(f"{path.relative_to(REPO)}: {needle}")
    assert found == []
