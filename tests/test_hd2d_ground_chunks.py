"""A sculpted ground's chunk data (engine.hd2d.renderer._baked_chunks) is what the old code made, byte for byte (its
meshes, its casters' slots, its boxes, in the same order); made again for any change of the ground, and only then;
bounded; live sculpting never uses nor changes what is kept. (The old code is kept here, as the oracle.)"""

from __future__ import annotations

import dataclasses
import math
import random
from array import array
from types import SimpleNamespace
from typing import Any, Iterator

import pytest

from engine.hd2d import renderer as R
from engine.hd2d.terrain import CHUNK, Terrain

pytestmark = pytest.mark.integration  # (pure, but the fast tier has little room)

RENDERER: Any = R.Hd2dRenderer  # (its methods, called on a Stub)


@pytest.fixture(autouse=True)
def _clean() -> Iterator[None]:
    R._kept_grounds.clear()
    yield
    R._kept_grounds.clear()


class Stub:
    """The renderer's fields the ground's chunks read and write, the GPU's buffers as bytes (no window)."""

    def __init__(self, terrain: Terrain) -> None:
        self.terrain = terrain
        self._ground_texture, self._steep_texture = "ground", "steep"
        self._terrain_draws: dict[Any, Any] = {}
        self._terrain_buffers: dict[Any, Any] = {}
        self._terrain_boxes: dict[Any, Any] = {}
        cx, cy = terrain.chunk_count()
        self.casters = bytearray(cx * cy * R.CASTER_SLOT * 12)
        self._caster_buffer = SimpleNamespace(write=self._write)
        self.order: list[Any] = []
        self.arcade = SimpleNamespace(gl=SimpleNamespace(BufferDescription=lambda buffer, *_a: buffer))
        self.ctx = SimpleNamespace(buffer=lambda data: SimpleNamespace(data=bytes(data), delete=lambda: None),
                                   geometry=lambda content: SimpleNamespace(buffer=content[0], flush=lambda: None))

    def _write(self, data: bytes, offset: int) -> None:
        self.casters[offset:offset + len(data)] = data

    def _caster_slot(self, key: tuple[int, int]) -> int:
        return int(RENDERER._caster_slot(self, key))

    def _free_terrain_chunk(self, key: tuple[int, int]) -> None:
        RENDERER._free_terrain_chunk(self, key)
        self.order.append(key)

    def facts(self) -> Any:
        return (self.order, {k: [(g.buffer.data, t, m) for g, t, m in d] for k, d in self._terrain_draws.items()},
                {k: [b.data for b in bufs] for k, bufs in self._terrain_buffers.items()}, bytes(self.casters),
                {k: repr(box) for k, box in self._terrain_boxes.items()})


def build(terrain: Terrain) -> Any:
    stub = Stub(terrain)
    for key, baked in R._baked_chunks(terrain):  # (as _build_terrain)
        RENDERER._terrain_chunk(stub, key, baked)
    return stub.facts()


def sculpted(terrain: Terrain) -> Any:
    """Every chunk as live sculpting draws it."""
    stub = Stub(terrain)
    cx, cy = terrain.chunk_count()
    for cj in range(cy):
        for ci in range(cx):
            RENDERER._terrain_chunk(stub, (ci, cj))
    return stub.facts()


def before(terrain: Terrain) -> Any:
    """The old code (fedf39df's ``_build_terrain`` loop and ``_terrain_chunk``)."""
    self = Stub(terrain)
    cx_n, cy_n = terrain.chunk_count()
    for cj in range(cy_n):
        for ci in range(cx_n):
            key = (ci, cj)
            gentle, steep = terrain.chunk_mesh(*key)
            draws, buffers = [], []
            for data, texture in ((gentle, "ground"), (steep, "steep")):
                if not data:
                    continue
                buffer = self.ctx.buffer(data=data.tobytes())
                buffers.append(buffer)
                draws.append((self.ctx.geometry([buffer]), texture, R.IDENTITY))
            points = [(d[k], d[k + 1], d[k + 2]) for d in (gentle, steep) for k in range(0, len(d), 8)]
            shape = array("f", [c for p in points[:R.CASTER_SLOT] for c in p])
            shape.extend([0.0] * (R.CASTER_SLOT * 3 - len(shape)))
            self._caster_buffer.write(shape.tobytes(), offset=self._caster_slot(key) * R.CASTER_SLOT * 12)
            self._free_terrain_chunk(key)
            self._terrain_draws[key], self._terrain_buffers[key] = draws, buffers
            self._terrain_boxes[key] = ((min(p[0] for p in points), min(p[1] for p in points), min(p[2] for p in points)),
                                        (max(p[0] for p in points), max(p[1] for p in points), max(p[2] for p in points))) \
                if points else ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
    return self.facts()


def ground(seed: int = 1, *, size: tuple[float, float] = (640.0, 500.0), cell: int = 16, base: float = 3.0,
           origin: tuple[float, float] = (-32.0, 16.0), hilly: float = 0.6, up: float = 0.0) -> Terrain:
    rng = random.Random(seed)
    terrain = Terrain(origin, size, base, cell)
    heights = terrain.heights
    for j in range(terrain.ny + 1):
        for i in range(terrain.nx + 1):
            if rng.random() < hilly:  # hills, hollows, cliffs and, on the border, what makes skirts
                heights[i + j * (terrain.nx + 1)] = round(40 * math.sin(i / 3) * math.cos(j / 4) + rng.choice((0, 0, 60))) * 0.25 + up
    return terrain


GROUNDS = {"hilly": ground(), "flat": ground(hilly=0.0), "cut cells": ground(2, size=(333.0, 270.0), cell=32),
           "one chunk": ground(3, size=(CHUNK * 16.0, CHUNK * 16.0)), "small cells": ground(4, size=(300.0, 200.0), cell=8),
           "no base": ground(5, base=-0.0),
           # a chunk on all four borders, raised all over: its faces and skirts fill its casters' slot
           "a full slot": ground(6, size=(CHUNK * 16.0, CHUNK * 16.0), hilly=1.0, up=99.0)}


@pytest.mark.parametrize("name", GROUNDS)
def test_the_chunks_are_the_old_ones_byte_for_byte(name: str) -> None:
    terrain = GROUNDS[name]
    want = before(terrain)
    assert build(terrain) == want and build(terrain) == want  # (made, then kept)
    assert sculpted(terrain) == want
    if name == "a full slot":
        assert any(not all(c == 0 for c in want[3][(k + 1) * R.CASTER_SLOT * 12 - 36:(k + 1) * R.CASTER_SLOT * 12]) for k in range(4))
    if name == "hilly":
        assert any(len(draws) == 2 for draws in want[1].values()), "gentle and steep faces"


def _count(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    made: list[Any] = []
    original = R._baked_chunk

    def counted(terrain: Any, key: Any, **how: Any) -> Any:
        made.append(key)
        return original(terrain, key, **how)

    monkeypatch.setattr(R, "_baked_chunk", counted)
    return made


def _changed(**changes: Any) -> Terrain:
    return dataclasses.replace(ground(), **{"heights": list(ground().heights), **changes})


def _height(at: int, value: float) -> Terrain:
    terrain = ground()
    terrain.heights[at] = value
    return terrain


OTHERS = {"a height": _height(40, 99.25), "a height by a hair": _height(40, ground().heights[40] + 1e-13), "the last height": _height(-1, 99.25),
          "a signed zero": _height(next(i for i, h in enumerate(ground().heights) if h == 0.0), -0.0),
          "base": _changed(base=3.5), "origin": _changed(origin=(-32.0, 17.0)), "cell": ground(cell=32),
          "size": _changed(size=(640.0, 499.0)), "wider": ground(size=(650.0, 500.0))}


@pytest.mark.parametrize("name", OTHERS)
def test_any_change_of_the_ground_is_made_afresh_and_is_the_old_ones(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    other, original = OTHERS[name], build(ground())
    made = _count(monkeypatch)
    assert build(ground()) == original and not made
    cx, cy = other.chunk_count()
    assert build(other) == before(other) and len(made) == cx * cy
    assert build(ground()) == original == before(ground()) and len(made) == cx * cy


def test_paint_and_edges_are_no_part_of_it_and_water_never_was(monkeypatch: pytest.MonkeyPatch) -> None:
    original = build(ground())
    made = _count(monkeypatch)
    painted = _changed(paint=bytearray(b"\x40" * 4 * len(ground().heights)), edges="hard")
    assert build(painted) == original == before(painted) and not made


def test_sculpting_is_drawn_as_it_is_and_leaves_what_is_kept_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    terrain = ground()
    original = build(terrain)
    made = _count(monkeypatch)
    chunks = terrain.sculpt("raise", 200.0, 200.0, 64.0, 40.0)
    stub = Stub(terrain)
    for key in chunks:
        RENDERER._terrain_chunk(stub, key)
    want = before(terrain)
    assert len(made) == len(set(chunks)) and all(stub.facts()[1][k] == want[1][k] for k in chunks)
    assert want != original and build(terrain) == want and build(ground()) == original


def test_a_chunks_shape_fills_its_casters_slot() -> None:
    """Its last bytes too (zeros), so a chunk that loses faces leaves none of its old ones in the casters' buffer."""
    terrain = ground()
    cx, cy = terrain.chunk_count()
    assert {len(R._baked_chunk(terrain, (i, j))[2]) for j in range(cy) for i in range(cx)} == {R.CASTER_SLOT * 12}


def test_a_build_given_up_half_way_keeps_nothing() -> None:
    chunks = R._baked_chunks(ground())
    next(chunks)
    chunks.close()
    assert not R._kept_grounds


def test_it_is_bounded_and_a_huge_ground_is_not_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    grounds = [ground(s) for s in range(5)]
    build(grounds[0])
    (kept, size), = R._kept_grounds.values()
    assert size == sum(len(part) for chunk in kept.values() for part in chunk[:3]) + 8 * len(grounds[0].heights)
    assert all(isinstance(part, bytes) for chunk in kept.values() for part in chunk[:3])
    sizes = []
    for g in grounds:
        R._kept_grounds.clear()
        build(g)
        sizes.append(next(iter(R._kept_grounds.values()))[1])
    R._kept_grounds.clear()
    monkeypatch.setattr(R, "TERRAIN_BYTES", 2 * max(sizes) + 64)
    made = _count(monkeypatch)
    for g in (grounds[0], grounds[1], grounds[0], grounds[2]):
        build(g)
    assert sum(entry[1] for entry in R._kept_grounds.values()) <= R.TERRAIN_BYTES
    count = len(made)
    build(grounds[0])
    assert len(made) == count  # (used last, so still here)
    build(grounds[1])
    assert len(made) > count  # (the least recently used went)
    monkeypatch.setattr(R, "TERRAIN_BYTES", 2 * min(sizes) - 64)
    before_, huge = list(R._kept_grounds), grounds[4]
    assert build(huge) == before(huge) and list(R._kept_grounds) == before_


def test_the_ground_a_renderer_builds_stops_its_skirt_at_the_rooms_water() -> None:
    """E14a: ``_build_terrain`` gives the ground the water over its border (its ``ponds``, its rivers) before any chunk
    is made: under a pond over a bay at the room's edge no skirt stands above the water."""
    from engine import water  # noqa: PLC0415
    from engine.hd2d.river import Pond  # noqa: PLC0415

    bay = Terrain((0.0, 0.0), (320.0, 320.0), 0.0, 16)
    for j in range(7):
        for i in range(bay.nx + 1):
            bay.heights[i + j * (bay.nx + 1)] = -86.4
    ground = SimpleNamespace(texture="", lo=(0, 0), hi=(320, 320), elevation=0.0, terrain=bay.settings())
    sea = Pond("sea", (160.0, 40.0), -52.8, water.parse_water({"preset": "pond", "shape": "rect", "width": 400,
                                                               "height": 200}))
    for ponds, top in (((), 0.0), ((sea,), -52.8 / 32)):
        stub = Stub(bay)
        stub.settings, stub._ponds, stub.ground_prog = SimpleNamespace(ground=ground, rivers=()), ponds, "program"
        stub._texture = lambda *_a, **_k: "texture"
        stub.ctx.buffer = lambda data: SimpleNamespace(data=bytes(data), delete=lambda: None, write=lambda *_a, **_k: None)
        stub._terrain_chunk = lambda key, baked=None, stub=stub: RENDERER._terrain_chunk(stub, key, baked)
        RENDERER._build_terrain(stub, lambda rel: (_ for _ in ()).throw(OSError(rel)))
        walls = [w for data in stub._terrain_buffers.values() for b in data for w in _walls(b.data)]
        south = [z for _x, y, z in walls if y == 0.0]
        assert south and max(south) == pytest.approx(top, abs=1e-6), ponds


def _walls(data: bytes) -> list[tuple[float, float, float]]:
    v = array("f")
    v.frombytes(data)
    return [(v[k], v[k + 1], v[k + 2]) for k in range(0, len(v), 8) if v[k + 5] == 0.0]
