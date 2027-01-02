"""Which lamps' shadow maps a changed structure has drawn again, and what is drawn into them, counted: only the faces that
can see where it was or is now, and into a face only the batches with something in its sight. (It was every batch of the
room into all six faces of every lamp for each frame of anything moving, near a lamp or not: 6,300 draws a frame in a
game's street.) A stand-in GL context, no window; that the maps are the same: tests/test_hd2d_lamp_maps_gpu.py."""

from __future__ import annotations

import itertools
import math
import random
from array import array
from types import SimpleNamespace
from typing import Any

import pytest

from engine.hd2d import lighting as L
from engine.hd2d import renderer as R
from engine.hd2d.glb import Material, Model, Part
from engine.hd2d.settings import Hd2dSettings, PointLight, Structure

pytestmark = pytest.mark.fast

PX = 32.0
FACES = {"east": 0, "west": 1, "north": 2, "south": 3, "up": 4, "down": 5}


class _Geometry:
    """Notes each draw: (the face being drawn, its name, first, count)."""

    def __init__(self, name: str, ctx: "_Ctx") -> None:
        self.name, self.ctx = name, ctx

    def render(self, program: Any, first: int = 0, vertices: int | None = None) -> None:
        if isinstance(self.ctx.active_framebuffer, _Target) and self.ctx.active_framebuffer.size[1] != 256:  # (not the sun's)
            self.ctx.drawn.append((self.ctx.active_framebuffer.cell(), self.name, first, vertices))


class _Target:
    def __init__(self, ctx: "_Ctx", size: tuple[int, int]) -> None:
        self.ctx, self.size, self.viewport = ctx, size, (0, 0, *size)

    def cell(self) -> tuple[int, int]:
        return self.viewport[1] // L.POINT_FACE, self.viewport[0] // L.POINT_FACE  # (slot, face)

    def use(self) -> None:
        self.ctx.active_framebuffer = self

    def clear(self, **_kw: Any) -> None:
        pass


class _Ctx:
    NEAREST = DEPTH_TEST = 0

    def __init__(self) -> None:
        self.drawn: list[tuple[tuple[int, int], str, int, int | None]] = []
        self.active_framebuffer: Any = SimpleNamespace(use=lambda: None)

    def program(self, **_kw: Any) -> dict[str, Any]:
        return {}

    def depth_texture(self, size: tuple[int, int]) -> Any:
        return SimpleNamespace(size=size)

    def texture(self, size: tuple[int, int], **_kw: Any) -> Any:
        return SimpleNamespace(size=size)

    def framebuffer(self, *, color_attachments: list[Any], depth_attachment: Any) -> _Target:
        return _Target(self, depth_attachment.size)

    def enable(self, _flag: int) -> None:
        pass

    disable = enable


def _box_model(half: float, height: float) -> Model:
    corners = itertools.product((-half, half), (-half, half), (0.0, height))
    vertices = array("f", [v for c in corners for v in (*c, 0.0, 0.0, 1.0, 0.0, 0.0)])
    return Model(path=None, parts=[Part("box", Material("m", None), vertices, array("I", range(6)))])  # type: ignore[arg-type]


class Street:
    """A street along x with a lamp (7 m reach, 2.5 m up) at 10 m and one at 60 m, a house by each and one between, and a
    cart, live: the renderer's own code from ``set_live`` to the draws, on the stand-in context."""

    def __init__(self) -> None:
        places = {"cart": (30.0, 0.0), "west_house": (10.0, 5.0), "house": (35.0, 5.0), "east_house": (60.0, 5.0)}
        self.settings = Hd2dSettings(
            structures=tuple(Structure(id=sid, model="cart" if sid == "cart" else sid, x=x * PX, y=y * PX)
                             for sid, (x, y) in places.items()),
            lights=tuple(PointLight(x=x * PX, y=0.0, elevation=2.5 * PX, radius=7 * PX, color=(1.0, 1.0, 1.0))
                         for x in (10.0, 60.0)), shadow_resolution=256)
        self.ctx = _Ctx()
        hd: Any = object.__new__(R.Hd2dRenderer)
        hd.settings, hd.ctx, hd.batched, hd.scatter, hd.preview, hd.hidden = self.settings, self.ctx, True, None, None, frozenset()
        hd.models = {sid: _box_model(0.5, 1.0) if sid == "cart" else _box_model(1.5, 3.0) for sid in places}
        hd.live = {}
        hd._authored_boxes = None
        hd._static_buffers, hd._buffers, hd._materials = [], [], {}
        hd._heads = {}
        hd._parts = {("cart", 0): _Geometry("cart", self.ctx)}
        hd._material_texture = lambda *_a: None
        hd._build_structures = self.batches
        hd.static, hd.static_spans, hd.standing, hd._left_out = [], {}, None, {}
        hd.precipitation = SimpleNamespace(invalidate=lambda: None)
        hd.lighting = L.Lighting(self.ctx, None, self.settings, (0.0, -10.0, 0.0), (80.0, 10.0, 5.0))
        self.hd = hd
        self.batches(frozenset())
        hd.set_live_ids(["cart"])
        self.first = self.frame()

    def batches(self, skip: frozenset[str]) -> None:
        """A batch per house, as a street of different ones is (the kit's materials would do; no pictures here). The cart
        is live throughout: in a batch its indices would be 0."""
        hd = self.hd
        for st in self.settings.structures:
            if st.id not in skip and st.id != "cart":
                hd.static.append((_Geometry(st.id, self.ctx), None, R.IDENTITY))
                hd.static_spans[id(hd.static[-1])] = [(st.id, 0, 6)]

    def frame(self) -> dict[tuple[int, int], set[str]]:
        """The lamps' faces drawn this frame (slot, face), each with what was drawn into it."""
        hd, live = self.hd, self.hd.live_draws()
        self.ctx.drawn = []
        faces = getattr(hd, "_caster_boxes", None)
        boxes = {"boxes": lambda: faces(live, [])} if faces is not None else {}
        hd.lighting.render_shadows(hd.static + live, None, [], spans=hd.static_spans, **boxes)
        out: dict[tuple[int, int], set[str]] = {}
        for cell, name, _first, _count in self.ctx.drawn:
            out.setdefault(cell, set()).add(name)
        return out

    def cart(self, x: float, y: float = 0.0, z: float = 0.0, turn: float = 0.0) -> dict[tuple[int, int], set[str]]:
        self.hd.set_live("cart", x * PX, y * PX, z * PX, turn, 1.0)
        return self.frame()


def test_the_first_frame_draws_into_each_lamp_what_its_light_reaches() -> None:
    first = Street().first
    assert {name for cell, names in first.items() for name in names if cell[0] == 0} == {"west_house"}
    assert {name for cell, names in first.items() for name in names if cell[0] == 1} == {"east_house"}


def test_a_structure_moving_far_from_every_lamp_draws_no_lamp_map_again() -> None:
    street = Street()
    for x in (31.0, 32.0, 40.0, 25.0):
        assert street.cart(x) == {}


def test_a_structure_moving_by_a_lamp_draws_that_lamps_faces_that_see_it_and_only_what_they_see() -> None:
    street = Street()
    near = street.cart(14.0)  # (4 m east of the first lamp, on the ground: seen to the east alone)
    assert near == {(0, FACES["east"]): {"cart"}}
    moved = street.cart(10.0)  # (under it: from the east face, where it no longer is, to the one looking down)
    assert set(moved) == {(0, FACES["down"])} and moved[0, FACES["down"]] == {"cart"}
    assert street.hd.lighting.lamp_face_renders == 12 + 1 + 2  # (the east face was cleared: nothing stands there now)
    north = street.cart(10.0, 2.4)
    assert (0, FACES["north"]) in north and north[0, FACES["north"]] == {"cart", "west_house"}
    assert street.cart(30.0) != {} and street.cart(31.0) == {}  # gone from the lamp's reach: once more, then no more


def test_a_structure_set_where_it_stands_has_nothing_drawn_again() -> None:
    street = Street()
    assert street.cart(14.0) != {}
    rains: list[int] = []
    street.hd.precipitation.invalidate = lambda: rains.append(1)
    assert street.cart(14.0) == {} and not rains
    assert street.cart(14.0, turn=30.0) != {} and rains == [1]


def test_a_structure_that_comes_or_goes_draws_only_the_lamps_that_reach_it() -> None:
    street = Street()
    for ids, slots in ((frozenset({"east_house"}), {1}), (frozenset({"east_house", "house"}), set()), (frozenset(), {1})):
        before = street.hd.lighting.lamp_face_renders
        street.hd.set_hidden_ids(ids)
        assert {slot for slot, _face in street.hd.lighting._stale_faces} == slots
        street.frame()
        assert (street.hd.lighting.lamp_face_renders > before) is bool(slots)


def test_a_structure_no_longer_moved_by_hand_is_drawn_again_where_it_was_too() -> None:
    street = Street()
    street.cart(14.0)
    street.hd.set_live_ids(["house"])  # (the cart back in the batches, where the room has it: far from both lamps)
    assert street.hd.lighting._stale_faces == {(0, FACES["east"])}


def test_a_structure_given_back_while_it_is_away_casts_its_shadow_at_its_place_again() -> None:
    street = Street()
    street.hd._parts["west_house", 0] = _Geometry("west_house", street.ctx)
    street.hd.set_live_ids(["west_house"])
    street.hd.set_live("west_house", 35 * PX, 0.0, 0.0, 0.0, 1.0)  # (out of both lamps' reach)
    street.frame()
    assert street.frame() == {}
    street.hd.set_live_ids([])
    assert street.hd.lighting._stale_faces == {cell for cell, names in street.first.items() if "west_house" in names}


def test_a_model_being_placed_draws_only_the_lamps_that_reach_it() -> None:
    street = Street()
    street.hd.set_preview("cart", 35 * PX, 0.0)
    assert street.frame() == {}
    street.hd.set_preview("cart", 56 * PX, 0.0)
    assert street.frame() == {(1, FACES["west"]): {"cart"}}
    street.hd.set_preview(None)
    faces = street.hd.lighting.lamp_face_renders
    assert street.frame() == {} and street.hd.lighting.lamp_face_renders == faces + 1  # (cleared)


def test_a_game_that_kept_the_old_maps_itself_still_can_and_loses_nothing() -> None:
    """What a game wrote round the old cost: the flag put back after ``set_live``, and ``invalidate()`` at rest."""
    street = Street()
    light = street.hd.lighting
    ready = light._lamp_maps_ready
    street.hd.set_live("cart", 14 * PX, 0.0, 0.0, 0.0, 1.0)
    light._lamp_maps_ready = ready
    assert street.frame() == {}
    light.invalidate()
    before = light.lamp_face_renders
    street.frame()
    assert light.lamp_face_renders == before + 12


def test_the_faces_a_box_shows_in_never_miss_one_of_its_points() -> None:
    rng = random.Random(4)
    for _ in range(3000):
        lamp = tuple(rng.uniform(-5, 5) for _ in range(3))
        radius = rng.uniform(0.5, 8)
        lo = [rng.uniform(-9, 9) for _ in range(3)]
        box = (tuple(lo), tuple(v + rng.choice((0.0, rng.uniform(0, 1), rng.uniform(0, 9))) for v in lo))
        faces = L.faces_reached(lamp, radius, box)  # type: ignore[arg-type]
        for _ in range(12):
            d = [rng.choice((a, b, rng.uniform(a, b))) - c for a, b, c in zip(*box, lamp)]
            if math.hypot(*d) < radius:
                axis = max(range(3), key=lambda k: abs(d[k]))
                assert axis * 2 + (d[axis] < 0) in faces
    assert L.faces_reached((0.0, 0.0, 0.0), 5.0, ((5.1, -1.0, -1.0), (6.0, 1.0, 1.0))) == frozenset()
    assert L.faces_reached((0.0, 0.0, 0.0), 5.0, ((3.0, -1.0, -1.0), (4.0, 1.0, 1.0))) == {FACES["east"]}


def test_a_batch_is_cut_to_what_a_face_sees_without_a_draw_more() -> None:
    spans = [("a", 0, 6), ("b", 6, 6), ("post", 12, 6), ("c", 18, 6), ("d", 24, 6), ("e", 30, 6)]
    none: frozenset[str] = frozenset()
    assert L._kept_ranges(spans, none, {"a", "e"}) == [(6, 24)]
    assert L._kept_ranges(spans, none, {"b", "c"}) == [(0, 36)]  # (between kept ones: drawn, one call)
    assert L._kept_ranges(spans, frozenset({"post"}), {"a", "d"}) == [(6, 6), (18, 18)]
    assert L._kept_ranges(spans, none, {"a", "b", "c", "d", "e", "post"}) == []
    assert L._kept_ranges(spans, none, {"elsewhere"}) is None
