"""A room's static batches (engine.hd2d.renderer._bake) are the old vertex-by-vertex algorithm's, byte for byte, in the
same order with the same textures, spans, cutaways and glows; made again for any change of what they are made from, and
only then; bounded. (The old algorithm is kept here, as the oracle. The pictures: tests/test_hd2d_room_revisit_gpu.py.)"""

from __future__ import annotations

import dataclasses
import math
import random
from array import array
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator

import pytest
from PIL import Image

from engine.hd2d import renderer as R
from engine.hd2d.glb import Collider, Material, Model, Part, load_glb
from engine.hd2d.placement import PIXELS_PER_METRE
from engine.hd2d.settings import Hd2dSettings, PointLight, Structure

pytestmark = pytest.mark.integration  # (reads the kit's models)

REPO = Path(__file__).resolve().parents[1]
KIT = REPO / "assets" / "hd2d_starter" / "models"
RENDERER: Any = R.Hd2dRenderer  # (its methods, called on a Stub)


@pytest.fixture(autouse=True)
def _clean() -> Iterator[None]:
    R._baked_rooms.clear()
    yield
    R._baked_rooms.clear()


class _Buffer:
    def __init__(self, data: bytes) -> None:
        self.data = bytearray(data)

    def read(self, size: int, offset: int) -> bytes:
        return bytes(self.data[offset:offset + size])

    def write(self, data: bytes, offset: int) -> None:
        self.data[offset:offset + len(data)] = data


class Stub:
    """The renderer's fields ``_build_batches`` reads and writes, its GPU calls recorded (no window)."""

    def __init__(self, settings: Hd2dSettings, models: dict[str, Model]) -> None:
        self.settings, self.models, self.batched, self._heads = settings, models, True, None
        self._materials: dict[Any, Any] = {}
        self._parts: dict[Any, Any] = {}
        self.static: list[Any] = []
        self.static_spans: dict[int, Any] = {}
        self._cutaway: set[int] = set()
        self._glow: dict[int, Any] = {}
        self.triangles = 0
        self.live: dict[str, Any] = {}  # (no live structures, none hidden by flags: as the renderer starts)
        self.textures: list[Any] = []

    def _lamp_heads(self) -> Any:
        return RENDERER._lamp_heads(self)

    def _geometry(self, data: Any, _fmt: str, _names: list[str], indices: Any = None) -> Any:
        return SimpleNamespace(data=bytes(data), indices=bytes(indices), index_buffer=_Buffer(bytes(indices)))

    def _material_texture(self, model: str, part: Part, cache: dict[Any, Any]) -> Any:
        key = (model, part.material.name)
        if key not in cache:
            cache[key] = SimpleNamespace(name=key, image=part.material.image, emissive=part.material.emissive)
            self.textures.append(cache[key])
        return cache[key]

    def facts(self) -> Any:
        return ([(g.data, g.indices, t.name, matrix, self.static_spans[id(d)], id(d) in self._cutaway, self._glow.get(id(d)))
                 for d in self.static for g, t, matrix in [d]],
                [(t.name, id(t.image), t.emissive) for t in self.textures], self.triangles, len(self._cutaway), len(self._glow))


def build(settings: Hd2dSettings, models: dict[str, Model], skip: set[str] | None = None, *, batched: bool = True) -> Any:
    stub = Stub(settings, models)
    stub.batched = batched
    RENDERER._build_batches(stub, skip)
    return stub.facts()


def before(settings: Hd2dSettings, models: dict[str, Model], skip: set[str] | None = None) -> Any:
    """The old algorithm (fedf39df's ``_build_batches``), unchanged."""
    self = Stub(settings, models)
    textures = self._materials
    structures = [st for st in settings.structures if st.id not in (skip or set())]
    heads = self._lamp_heads()
    merged: dict[Any, Any] = {}
    spans: dict[Any, Any] = {}
    glows: dict[Any, Any] = {}
    for st in structures:
        m = R._placement(st.x / PIXELS_PER_METRE, st.y / PIXELS_PER_METRE, st.elevation / PIXELS_PER_METRE, st.rotation, st.scale)
        for part_index, part in enumerate(models[st.model].parts):
            texture = self._material_texture(st.model, part, textures)
            key = (id(texture), st.cutaway, st.id if (st.id, part_index) in heads else "")
            if key[2]:
                glows[key] = heads[(st.id, part_index)]
            _, verts, idx = merged.setdefault(key, (texture, array("f"), array("I")))
            batch_spans = spans.setdefault(key, [])
            if batch_spans and batch_spans[-1][0] == st.id:
                batch_spans[-1] = (st.id, batch_spans[-1][1], batch_spans[-1][2] + len(part.indices))
            else:
                batch_spans.append((st.id, len(idx), len(part.indices)))
            base = len(verts) // 8
            v = part.vertices
            for i in range(0, len(v), 8):
                px, py, pz, nx, ny, nz = v[i], v[i + 1], v[i + 2], v[i + 3], v[i + 4], v[i + 5]
                verts.extend((m[0][0] * px + m[0][1] * py + m[0][2] * pz + m[0][3],
                              m[1][0] * px + m[1][1] * py + m[1][2] * pz + m[1][3],
                              m[2][0] * px + m[2][1] * py + m[2][2] * pz + m[2][3],
                              m[0][0] * nx + m[0][1] * ny, m[1][0] * nx + m[1][1] * ny, m[2][2] * nz,
                              v[i + 6], v[i + 7]))
            idx.extend(j + base for j in part.indices)
            self.triangles += len(part.indices) // 3
    for key, (texture, verts, idx) in merged.items():
        for i in range(0, len(verts), 8):
            length = math.sqrt(verts[i + 3] ** 2 + verts[i + 4] ** 2 + verts[i + 5] ** 2) or 1.0
            verts[i + 3], verts[i + 4], verts[i + 5] = verts[i + 3] / length, verts[i + 4] / length, verts[i + 5] / length
        self.static.append((self._geometry(verts, "", [], idx), texture, R.IDENTITY))
        self.static_spans[id(self.static[-1])] = spans[key]
        if key[1]:
            self._cutaway.add(id(self.static[-1]))
        if key in glows:
            self._glow[id(self.static[-1])] = glows[key]
    return self.facts()


MODELS = {name: load_glb(KIT / f"{name}.glb") for name in ("lamp_post", "cottage", "barrel", "fence_2m", "stairs")}


def _random_part(rng: random.Random, name: str, material: Material) -> Part:
    n = rng.randrange(3, 40)
    values = [rng.choice((0.0, -0.0, 1.0, -1.0, rng.uniform(-9, 9), rng.gauss(0, 1) * 10 ** rng.randrange(-6, 6)))
              for _ in range(8 * n)]
    if rng.random() < 0.3:  # a degenerate normal
        values[3:6] = [0.0, -0.0, 0.0]
    return Part(name, material, array("f", values), array("I", [rng.randrange(n) for _ in range(3 * rng.randrange(1, 30))]))


def _room(seed: int) -> tuple[Hd2dSettings, dict[str, Model]]:
    rng = random.Random(seed)
    models = dict(MODELS)
    for k in range(3):
        shared = [Material(f"m{i}", None) for i in range(2)]  # (two parts of a model share a texture: batches merge)
        models[f"random{k}"] = Model(Path(f"r{k}"), [_random_part(rng, f"p{i}", rng.choice(shared)) for i in range(4)])
    structures = [Structure(rng.choice(sorted(models)), rng.uniform(-500, 1500), rng.uniform(-500, 1500),
                            rng.choice((0.0, -0.0, 12.5, rng.uniform(-40, 90))),
                            rng.choice((0.0, -0.0, 90.0, 180.0, 270.0, -90, 360.0, rng.uniform(-400, 400))),
                            rng.choice((1.0, 1.0, 0.5, 2, rng.uniform(0.1, 3))), f"s{i}", rng.random() < 0.3)
                  for i in range(30)]
    post = Structure("lamp_post", 256.0, 256.0, 0.0, 0.0, 1.0, "post")
    lamp = PointLight(256.0, 256.0, 2.5 * 32, 200.0, (1.0, 0.8, 0.5), 1.5)
    return Hd2dSettings(structures=(*structures, post), lights=(lamp,)), models


@pytest.mark.parametrize("seed", range(6))
def test_the_batches_are_the_old_algorithms_byte_for_byte(seed: int) -> None:
    settings, models = _room(seed)
    want = before(settings, models)
    assert build(settings, models) == want and build(settings, models) == want  # (made, then kept)
    assert any(glow for *_rest, glow in want[0]), "the lamp's head glows"
    skip = {"s1", "s2", "post"}
    assert build(settings, models, skip) == before(settings, models, skip)
    assert build(settings, models, set()) == want


def _count(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    made: list[int] = []
    original = R._bake

    def counted(*args: Any) -> Any:
        made.append(1)
        return original(*args)

    monkeypatch.setattr(R, "_bake", counted)
    return made


def _scaled(model: Model, by: float) -> Model:
    return Model(model.path, [Part(p.node, p.material, array("f", [v * by for v in p.vertices]), p.indices) for p in model.parts])


BASE = Hd2dSettings(structures=(Structure("barrel", 100.0, 60.0, 8.0, 30.0, 1.5, "b", False, ""),
                                Structure("fence_2m", 200.0, 60.0, 0.0, 0.0, 1.0, "f"),
                                Structure("barrel", 140.0, 90.0, 0.0, 0.0, 1.0, "b2"),
                                Structure("lamp_post", 256.0, 256.0, 0.0, 0.0, 1.0, "post")),
                    lights=(PointLight(256.0, 256.0, 2.5 * 32, 200.0, (1.0, 0.8, 0.5), 1.5),))


def _with(index: int, **changes: Any) -> Hd2dSettings:
    structures = list(BASE.structures)
    structures[index] = dataclasses.replace(structures[index], **changes)
    return dataclasses.replace(BASE, structures=tuple(structures))


def _lamp(**changes: Any) -> Hd2dSettings:
    return dataclasses.replace(BASE, lights=(dataclasses.replace(BASE.lights[0], **changes),))


CHANGES = {
    "x": (_with(0, x=100.5), MODELS), "y": (_with(0, y=61.0), MODELS), "elevation": (_with(0, elevation=9.0), MODELS),
    "rotation": (_with(0, rotation=31.0), MODELS), "scale": (_with(0, scale=1.25), MODELS), "id": (_with(0, id="c"), MODELS),
    "cutaway": (_with(0, cutaway=True), MODELS), "model": (_with(0, model="stairs"), MODELS),
    "signed zero": (_with(1, rotation=-0.0, elevation=-0.0), MODELS),
    "order": (dataclasses.replace(BASE, structures=BASE.structures[::-1]), MODELS),
    "order within a model": (dataclasses.replace(BASE, structures=(BASE.structures[2], BASE.structures[1], BASE.structures[0],
                                                                  BASE.structures[3])), MODELS),
    "one fewer": (dataclasses.replace(BASE, structures=BASE.structures[1:]), MODELS),
    "one more": (dataclasses.replace(BASE, structures=(*BASE.structures, Structure("barrel", 1.0, 2.0, id="z"))), MODELS),
    "lamp colour": (_lamp(color=(0.2, 0.8, 0.5)), MODELS), "lamp intensity": (_lamp(intensity=0.5), MODELS),
    "lamp off": (_lamp(intensity=0.0), MODELS), "lamp elsewhere": (_lamp(x=900.0), MODELS),
    "no lamp": (dataclasses.replace(BASE, lights=()), MODELS),
    "model file": (BASE, {**MODELS, "barrel": _scaled(MODELS["barrel"], 1.1)}),
    "model read again": (BASE, {**MODELS, "barrel": load_glb(KIT / "barrel.glb")}),
}


@pytest.mark.parametrize("name", CHANGES)
def test_any_change_of_the_input_is_made_afresh_and_is_the_old_algorithms(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    settings, models = CHANGES[name]
    original = build(BASE, MODELS)
    made = _count(monkeypatch)
    assert build(BASE, MODELS) == original and not made
    assert build(settings, models) == before(settings, models) and len(made) == 1
    assert build(BASE, MODELS) == original == before(BASE, MODELS)  # (and the first room's are still its own)


def test_an_unbatched_renderer_is_never_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    build(BASE, MODELS)
    made, kept = _count(monkeypatch), list(R._baked_rooms)
    unbatched = build(BASE, MODELS, batched=False)
    assert unbatched != before(BASE, MODELS) and list(R._baked_rooms) == kept and not made


def _drawn(geometry: Any, floats: int) -> list[Any]:
    """The triangles a geometry draws (those of one point three times draw nothing), each its corners' data."""
    data, order = array("f"), array("I")
    data.frombytes(geometry.data)
    order.frombytes(bytes(geometry.index_buffer.data))
    return [tuple(tuple(data[floats * i:floats * i + 3]) for i in order[t:t + 3]) for t in range(0, len(order), 3)
            if len(set(order[t:t + 3])) > 1]


@pytest.mark.parametrize("seed", range(4))
def test_the_live_ones_are_left_out_of_the_batches_and_come_back_with_nothing_baked(seed: int,
                                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    settings, models = _room(seed)
    stub = Stub(settings, models)
    stub._left_out = {}
    RENDERER._build_batches(stub, None)
    made, rng, ids = _count(monkeypatch), random.Random(seed), [st.id for st in settings.structures]
    whole = [_drawn(draw[0], 8) for draw in stub.static], bytes(stub.standing[0].index_buffer.data)
    a, b = rng.sample(ids, 2)
    for live in (*(rng.sample(ids, rng.randrange(1, len(ids))) for _ in range(5)), ids, [],
                 [a], [a, b], [b], [], [b], [a, b], [b], [b, a], [a], []):  # (out and back in any order)
        stub.live = dict.fromkeys(live)
        RENDERER._leave_out_live(stub)
        want = before(settings, models, set(live))
        old = [SimpleNamespace(data=row[0], index_buffer=_Buffer(row[1])) for row in want[0]]
        now = [t for draw in stub.static for t in _drawn(draw[0], 8)]
        assert sorted(now) == sorted(t for geometry in old for t in _drawn(geometry, 8))
        assert _drawn(stub.standing[0], 3) == now and set(stub._left_out) == set(live)
    assert not made and ([_drawn(draw[0], 8) for draw in stub.static], bytes(stub.standing[0].index_buffer.data)) == whole


@pytest.mark.parametrize("seed", range(4))
def test_the_one_draw_for_the_suns_shadow_is_every_batch_one_after_the_other(seed: int) -> None:
    stub = Stub(*_room(seed))
    RENDERER._build_batches(stub, None)
    points, order = array("f"), array("I")
    points.frombytes(stub.standing[0].data)
    order.frombytes(stub.standing[0].indices)
    joined: list[Any] = []
    for geometry, _texture, _matrix in stub.static:
        vertices, indices = array("f"), array("I")
        vertices.frombytes(geometry.data)
        indices.frombytes(geometry.indices)
        joined.extend(tuple(vertices[8 * i:8 * i + 3]) for i in indices)
    assert [tuple(points[3 * i:3 * i + 3]) for i in order] == joined and stub.standing[2] == R.IDENTITY
    stub.batched = False
    RENDERER._build_batches(stub, None)
    assert stub.standing is None


def test_what_is_kept_cannot_be_changed_and_callers_get_their_own_spans() -> None:
    stub = Stub(BASE, MODELS)
    RENDERER._build_batches(stub, None)
    for spans in stub.static_spans.values():
        spans.append(("other", 0, 0))
    assert build(BASE, MODELS) == before(BASE, MODELS)
    (_models, baked, _size), = R._baked_rooms.values()
    assert all(isinstance(b.vertices, bytes) and isinstance(b.indices, bytes) and isinstance(b.spans, tuple) for b in baked.batches)
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(baked.batches[0], "vertices", b"")


def test_models_kept_are_kept_alive_never_told_apart_by_id() -> None:
    models = {name: load_glb(KIT / f"{name}.glb") for name in ("barrel", "fence_2m", "lamp_post")}
    build(BASE, models)
    kept = next(iter(R._baked_rooms.values()))[0]
    assert [m is models[n] for m, n in zip(kept, ("barrel", "fence_2m", "lamp_post"))] == [True] * 3


def _floor(triangles: int) -> Model:
    points = ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0))
    part = Part("n", Material("m", None), array("f", [0.0] * 24), array("I", [0, 1, 2]))
    return Model(Path("floor"), [part], [Collider("c", "floor", [points] * triangles, (0.0, 0.0, 0.0), (1.0, 1.0, 0.0))])


def _floor_room(x: float) -> Hd2dSettings:
    return Hd2dSettings(structures=(Structure("floor", x, 0.0, id="s"),))


def test_what_the_models_hold_counts_and_is_let_go(monkeypatch: pytest.MonkeyPatch) -> None:
    """Rooms of one tiny part whose model is nearly all collision (one too big to be shared is another for every load):
    the models kept alive with them stay within the bound."""
    monkeypatch.setattr(R, "BAKED_BYTES", 5 * 512 * 1000)
    for x in range(8):
        build(_floor_room(float(x)), {"floor": _floor(1000)})
        held = sum(512 * len(c.triangles) for models, _b, _s in R._baked_rooms.values() for m in models for c in m.colliders)
        assert held <= sum(size for _m, _b, size in R._baked_rooms.values()) <= R.BAKED_BYTES
    assert 1 < len(R._baked_rooms) < 5
    kept = list(R._baked_rooms)
    build(_floor_room(99.0), {"floor": _floor(3000)})  # (over half: not kept, and nothing put out for it)
    assert list(R._baked_rooms) == kept


def test_a_room_as_large_as_the_largest_known_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    """563 structures, 40.2 MB with the sun's joined buffer: baked at its first visit only."""
    part = Part("n", Material("m", None), array("f", bytes(32 * 1480)), array("I", bytes(4 * 1308)))
    room = Hd2dSettings(structures=tuple(Structure("big", 40.0 * i, 0.0, id=f"s{i}") for i in range(563)))
    made, models = _count(monkeypatch), {"big": Model(Path("big"), [part])}
    for _ in range(3):
        RENDERER._build_batches(Stub(room, models), None)
    (_models, _baked, size), = R._baked_rooms.values()
    assert len(made) == 1 and 40.2 * 1024 ** 2 < size < 42 * 1024 ** 2


def test_a_rooms_size_is_its_key_its_batches_and_its_models() -> None:
    model = _floor(7)
    build(Hd2dSettings(structures=(*_floor_room(1.0).structures, Structure("floor", 3.0, 2.0, id="t"))), {"floor": model})
    (key, (models, baked, size)), = R._baked_rooms.items()
    assert len(models) == 1 and models[0] is model
    assert sum(len(b.vertices) + len(b.indices) for b in baked.batches) == 2 * (96 + 12)
    assert sum(map(len, baked.standing)) == 2 * (36 + 12)  # (the points alone, for the sun's shadow)
    assert size == len(key) + 2 * (96 + 12) + 2 * (36 + 12) + 512 + 2 * 160 + (96 + 12 + 512 * (2 + 1 + 1 + 7))  # (a batch, two spans; a part...)


def test_two_materials_with_one_name_draw_with_the_first() -> None:
    first, second = (Material("m", Image.new("RGBA", (1, 1), colour)) for colour in ("red", "blue"))
    triangle = array("f", [float(i) for i in range(24)])
    models = {"two": Model(Path("two"), [Part("a", first, triangle, array("I", [0, 1, 2])),
                                         Part("b", second, triangle, array("I", [2, 1, 0]))])}
    room = Hd2dSettings(structures=(Structure("two", 1.0, 2.0, id="s"),))
    for _ in range(2):
        facts = build(room, models)
        assert facts == before(room, models) and facts[1] == [(("two", "m"), id(first.image), (0.0, 0.0, 0.0))]


def test_baking_never_writes_a_model_nor_an_earlier_structure_and_adds_to_the_triangles() -> None:
    settings, models = _room(3)
    held = {name: [(p.vertices.tobytes(), p.indices.tobytes()) for p in m.parts] for name, m in models.items()}
    stub = Stub(settings, models)
    stub.triangles = 5
    RENDERER._build_batches(stub, None)
    assert stub.triangles == 5 + before(settings, models)[2]
    assert {name: [(p.vertices.tobytes(), p.indices.tobytes()) for p in m.parts] for name, m in models.items()} == held
    # many of one model, turned alike, moved apart: each its own place, as the old algorithm put it
    row = Hd2dSettings(structures=tuple(Structure("barrel", 40.0 * i, -7.0 * i, 3.0 * i, 30.0, 1.5, f"b{i}") for i in range(9)))
    facts = build(row, MODELS)
    assert facts == before(row, MODELS)
    assert len({facts[0][0][0][k * len(facts[0][0][0]) // 9:(k + 1) * len(facts[0][0][0]) // 9] for k in range(9)}) == 9


def test_it_is_bounded_and_a_huge_room_is_not_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    rooms = [_with(0, x=float(i)) for i in range(5)]
    build(rooms[0], MODELS)
    size = next(iter(R._baked_rooms.values()))[2]
    pictures = sum(len(i.tobytes()) for m in ("barrel", "fence_2m", "lamp_post")
                   for i in {id(p.material.image): p.material.image for p in MODELS[m].parts}.values() if i is not None)
    assert size > pictures + sum(4 * len(p.vertices) for m in ("barrel", "fence_2m", "lamp_post") for p in MODELS[m].parts)
    monkeypatch.setattr(R, "BAKED_BYTES", 3 * size + 64)
    made = _count(monkeypatch)
    for room in (rooms[1], rooms[2], rooms[0], rooms[3]):
        build(room, MODELS)
    assert len(made) == 3 and len(R._baked_rooms) == 3
    build(rooms[0], MODELS)
    assert len(made) == 3  # (used last, so still here)
    build(rooms[1], MODELS)
    assert len(made) == 4  # (the least recently used went)
    monkeypatch.setattr(R, "BAKED_BYTES", 2 * size - 64)
    kept = list(R._baked_rooms)
    assert build(rooms[4], MODELS) == before(rooms[4], MODELS) and list(R._baked_rooms) == kept
