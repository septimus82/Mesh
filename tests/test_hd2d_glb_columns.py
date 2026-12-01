"""Reading a GLB's vertices a column at a time gives the old vertex-by-vertex reading, bit for bit. (The old code is kept
here, as the oracle.)"""

from __future__ import annotations

import json
import math
import random
import struct
from array import array
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from engine.hd2d.glb import _FORMATS, _SIZES, GlbError, _normal_matrix, _Reader, _vertices

pytestmark = pytest.mark.fast


def _vertices_before(pos: Any, nrm: Any, uvs: Any, world: Any, nmat: Any) -> array:
    verts = array("f")
    for (px, py, pz), (nx, ny, nz), (u, v) in zip(pos, nrm, uvs):
        w = [sum(world[r][c] * q for c, q in enumerate((px, py, pz, 1.0))) for r in range(3)]
        n = [sum(nmat[r][c] * q for c, q in enumerate((nx, ny, nz))) for r in range(3)]
        length = math.sqrt(n[0] ** 2 + n[1] ** 2 + n[2] ** 2) or 1.0
        verts.extend((w[0], w[1], w[2], n[0] / length, n[1] / length, n[2] / length, u, v))
    return verts


@pytest.mark.parametrize("seed", range(12))
def test_vertices(seed: int) -> None:
    rng = random.Random(seed)

    def number() -> Any:
        return rng.choice((0, 1, -1, 0.0, -0.0, rng.uniform(-3, 3), rng.gauss(0, 1) * 10.0 ** rng.randrange(-12, 12)))

    world = [[number() for _ in range(4)] for _ in range(3)] + [[0.0, 0.0, 0.0, 1.0]]
    nmat = _normal_matrix(world)
    pos = [(number(), number(), number()) for _ in range(60)]
    nrm = [(number(), number(), number()) for _ in range(60 - seed % 2)] + [(0.0, -0.0, 0.0)]
    uvs = [(number(), number()) for _ in range(61 - seed % 3)]
    if seed == 11:
        pos, nrm, uvs = [], [], []
    got = _vertices(list(zip(pos, nrm, uvs)), world, nmat)
    assert got.typecode == "f" and got.tobytes() == _vertices_before(pos, nrm, uvs, world, nmat).tobytes()


def _reader(accessor: dict[str, Any], view: dict[str, Any], binary: bytes) -> _Reader:
    js = json.dumps({"accessors": [accessor], "bufferViews": [view], "buffers": [{"byteLength": len(binary)}]}).encode()
    js += b" " * (-len(js) % 4)
    chunks = struct.pack("<I4s", len(js), b"JSON") + js + struct.pack("<I4s", len(binary), b"BIN\0") + binary
    return _Reader(Path("m.glb"), b"glTF" + struct.pack("<II", 2, 12 + len(chunks)) + chunks)


def _accessor_before(binary: bytes, kind: int, comps: int, count: int, start: int, stride: int, normalized: bool) -> list[Any]:
    """The old reader's bounds check and loop."""
    fmt, size = _FORMATS[kind], _SIZES[kind]
    if start + stride * (count - 1) + size * comps > len(binary):
        raise GlbError("past the end")
    values: list[Any] = []
    for i in range(count):
        row = struct.unpack_from(f"<{comps}{fmt}", binary, start + i * stride)
        values.append(row if comps > 1 else row[0])
    if normalized:
        top = float((1 << (8 * size - (0 if fmt.isupper() else 1))) - 1)
        values = [tuple(v / top for v in row) if comps > 1 else row / top for row in values]
    return values


def _outcome(read: Callable[..., list[Any]], *args: Any) -> str:
    try:
        return repr(read(*args))
    except GlbError:
        return "GlbError"
    except struct.error as exc:
        return repr(exc)


@pytest.mark.parametrize("kind", sorted(_FORMATS))
def test_accessors(kind: int) -> None:
    """Every shape, packed (its stride stated or not) and strided, normalized or not; and counts and offsets no exporter
    writes: the old reader's values, or its error."""
    binary, size, seen = random.Random(kind).randbytes(400), _SIZES[kind], set()
    for type_, comps in (("SCALAR", 1), ("VEC2", 2), ("VEC3", 3), ("VEC4", 4)):
        for stride in (None, size * comps, size * comps + 8):
            for normalized in (False, True):
                for count, offset in ((9, 8), (1, 0), (0, 8), (-1, 0), (3, -8), (3, -500), (500, 8)):
                    view = {"buffer": 0, "byteOffset": 4} | ({} if stride is None else {"byteStride": stride})
                    reader = _reader({"bufferView": 0, "byteOffset": offset, "componentType": kind, "count": count,
                                      "type": type_, "normalized": normalized}, view, binary)
                    want = _outcome(_accessor_before, binary, kind, comps, count, 4 + offset, stride or size * comps, normalized)
                    assert _outcome(reader.accessor, 0, type_) == want, (type_, stride, normalized, count, offset)
                    seen.add(want.split("(")[0] if "rror" in want else "values" if want != "[]" else "[]")
    assert seen == {"values", "[]", "GlbError", "error"}
