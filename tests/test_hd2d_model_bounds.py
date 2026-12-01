"""Model.box (its vertex columns' least and greatest, worked out once) and Model.bounds give what the old vertex loop gave, bit for bit."""

from __future__ import annotations

import math
import struct
from array import array
from pathlib import Path
from typing import Any

import pytest

from engine.hd2d.glb import Material, Model, Part, load_glb

REPO = Path(__file__).resolve().parents[1]


def _bounds_before(model: Model) -> Any:
    lo, hi = [math.inf] * 3, [-math.inf] * 3
    for part in model.parts:
        v = part.vertices
        for i in range(0, len(v), 8):
            for k in range(3):
                lo[k], hi[k] = min(lo[k], v[i + k]), max(hi[k], v[i + k])
    return (lo[0], lo[1], lo[2]), (hi[0], hi[1], hi[2])


def _bits(bounds: Any) -> bytes:
    return struct.pack("<6d", *bounds[0], *bounds[1])


def _model(*columns: list[tuple[float, float, float]]) -> Model:
    parts = [Part("n", Material("m", None), array("f", [c for p in points for c in (*p, 0.0, 0.0, 1.0, 0.0, 0.0)]), array("I"))
             for points in columns]
    return Model(Path("m"), parts)


@pytest.mark.fast
@pytest.mark.parametrize("columns", [
    ([],), ([], [(1.0, 2.0, 3.0)]), ([(1.0, -2.0, 3.5), (-4.0, 5.0, 0.25)], [(9.0, -9.0, 0.0)]),
    ([(0.0, -0.0, 0.0), (-0.0, 0.0, -0.0)],), ([(-0.0, 0.0, -0.0), (0.0, -0.0, 0.0)],),
    ([(math.nan, 1.0, 2.0), (1.0, math.nan, 3.0), (0.5, 2.0, math.nan)], [(math.nan, 0.0, 0.0)]),
    ([(math.inf, -math.inf, 0.0), (1.0, 1.0, 1.0)],)])
def test_bounds_are_the_old_loops_bit_for_bit(columns: Any) -> None:
    model = _model(*columns)
    assert _bits(model.box) == _bits(_bounds_before(model)) == _bits(model.bounds())
    assert model.box is model.box


@pytest.mark.integration
def test_bounds_of_real_models_are_the_old_loops() -> None:
    for path in [REPO / "tooling" / "hd2d_lab" / "assets" / "stone_outpost.glb", *sorted((REPO / "assets").rglob("*.glb"))]:
        model = load_glb(path)
        assert _bits(model.box) == _bits(_bounds_before(model)) == _bits(model.bounds()), path.name
