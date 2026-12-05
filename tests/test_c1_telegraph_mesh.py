"""Combat prototype C1: the ground telegraph's mesh (engine.hd2d.telegraph), without a window: where it lies, how it
follows the floor, what it refuses, and what its cache key depends on."""

from __future__ import annotations

import math
from typing import Any

import pytest

from engine.hd2d.telegraph import LIFT, place_key, telegraph_vertices

pytestmark = pytest.mark.fast  # (pure geometry)


def _box(**over: Any) -> dict[str, Any]:
    return {"shape": "box", "x": 1.0, "y": 2.0, "z": 0.5, "fx": 0.0, "fy": -1.0, "reach": 2.0, "radius": 0.5,
            "progress": 0.3, "locked": False, "landed": False, **over}


def test_box_mesh_lies_ahead_of_the_attacker_on_its_floor() -> None:
    verts = telegraph_vertices(_box())
    pts = [tuple(verts[i:i + 5]) for i in range(0, len(verts), 5)]
    assert len(pts) == 8 * 4 * 6  # cells along x across, two triangles each
    xs, ys, zs = {round(p[0], 4) for p in pts}, [p[1] for p in pts], {round(p[2], 4) for p in pts}
    assert min(xs) == 0.5 and max(xs) == 1.5  # half a metre either side
    assert max(ys) == pytest.approx(2.0) and min(ys) == pytest.approx(0.0)  # from the attacker 2 m down (south)
    assert zs == {round(0.5 + LIFT, 4)}
    assert all(0.0 <= p[3] <= 1.0 and 0.0 <= p[4] <= 1.0 + 1e-6 for p in pts)


def test_circle_mesh_and_floor_lookup() -> None:
    t = _box(shape="circle", reach=1.0, radius=0.8)
    calls = []

    def floor_at(x: float, y: float, z: float) -> float:
        calls.append((x, y, z))
        return z + 0.1 * x  # a slope: the mesh follows it

    verts = telegraph_vertices(t, floor_at)
    pts = [tuple(verts[i:i + 5]) for i in range(0, len(verts), 5)]
    assert pts and calls
    cx, cy = 1.0, 1.0  # one metre ahead (south) of (1, 2)
    assert all(math.hypot(p[0] - cx, p[1] - cy) <= 0.8 + 1e-6 for p in pts)
    assert all(p[2] == pytest.approx(0.5 + 0.1 * p[0] + LIFT) for p in pts)


def test_malformed_telegraphs_draw_nothing() -> None:
    for bad in ({}, _box(shape="cone"), _box(radius=0.0), _box(fx=0.0, fy=0.0), _box(x=float("nan")), _box(reach="far")):
        assert len(telegraph_vertices(bad)) == 0
    assert place_key({}) is None


def test_place_key_ignores_progress_and_state() -> None:
    assert place_key(_box(progress=0.1)) == place_key(_box(progress=0.9, locked=True, landed=True))
    assert place_key(_box()) != place_key(_box(fx=1.0, fy=0.0))


def test_a_targets_ring_lies_round_its_body_on_the_floor() -> None:
    from types import SimpleNamespace

    from engine.hd2d.telegraph import RING_FLOORS, RING_WIDTH, ring_of, ring_vertices

    sprite = SimpleNamespace(center_x=64.0, center_y=96.0, width=32.0, height=32.0, mesh_entity_data={})
    ring = ring_of(sprite, 0.5)
    assert place_key(ring) == place_key(ring_of(sprite, 0.5))
    calls = []
    verts = ring_vertices(ring, lambda x, y, z: calls.append((x, y)) or z)
    pts = [tuple(verts[i:i + 5]) for i in range(0, len(verts), 5)]
    assert pts and len(calls) == RING_FLOORS
    radii = {round(math.hypot(p[0] - ring["x"], p[1] - ring["y"]), 3) for p in pts}
    assert radii == {round(ring["radius"] - RING_WIDTH, 3), round(ring["radius"], 3)}
    assert {round(p[2], 4) for p in pts} == {round(0.5 + LIFT, 4)}
    assert len(ring_vertices({**ring, "radius": float("nan")})) == 0
