"""What a frame asks many times over, answered faster, gives the answers it gave: each old way is kept here, as the oracle,
and asked the same random questions. (Which solids are near a mover, what is worn, which boxes are in the picture.)"""

from __future__ import annotations

import copy
import random
from types import SimpleNamespace
from typing import Any

import pytest

import engine.optional_arcade as optional_arcade
from engine import physics_runtime
from engine.game_state_controller import GameStateController
from engine.hd2d import renderer as R
from engine.hd2d.camera import Camera
from engine.physics_model import Aabb, entity_aabb
from engine.spatial_hash_model import SpatialHashConfig, build_spatial_hash, query_aabb

pytestmark = pytest.mark.fast


# ---------------------------------------------------------------------------------------------------- solids near a mover
def _solid(rng: random.Random) -> Any:
    whole = rng.random() < 0.4  # (edges on the grid's lines)
    x, y = (rng.randrange(-4, 12) * 16.0, rng.randrange(-4, 12) * 16.0) if whole else (rng.uniform(-90, 200), rng.uniform(-90, 200))
    w, h = (rng.choice((16.0, 32.0, 64.0)), rng.choice((16.0, 32.0, 96.0))) if whole else (rng.uniform(1, 90), rng.uniform(1, 90))
    collider = rng.choice((None, {"kind": "box", "w": 20.0, "h": 8.0, "offset_y": -9.0}, {"kind": "circle", "radius": 12.0}))
    return SimpleNamespace(center_x=x, center_y=y, width=w, height=h,
                           mesh_entity_data={"components": {"collider": collider}} if collider else None)


def test_the_solids_near_a_box_are_those_the_grid_gave_in_the_same_order() -> None:
    rng, found = random.Random(3), 0
    for _ in range(300):
        solids = [_solid(rng) for _ in range(rng.randrange(1, 40))]
        cache = physics_runtime._BroadphaseCache()
        cache.see(solids)
        index = build_spatial_hash(solids, entity_aabb, SpatialHashConfig(cell_size_px=32))
        for _ in range(8):
            box = entity_aabb(_solid(rng))
            near = cache.near(box)
            assert [id(s) for s in near] == [id(solids[i]) for i in query_aabb(index, box)]
            found += len(near)
    assert found > 3000


def _touching(proxy: Any, solids: list[Any]) -> list[Any]:
    box = Aabb(proxy.center_x, proxy.center_y, proxy.width, proxy.height)
    return [s for s in solids if box.intersection(entity_aabb(s)) is not None]


def test_solids_are_looked_at_once_a_move_and_noted_as_changed_only_when_they_are(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(optional_arcade.arcade, "check_for_collision_with_list", _touching)
    physics_runtime.reset_broadphase_cache()
    read: list[Any] = []
    monkeypatch.setattr(physics_runtime, "_sprite_to_aabb", lambda s: (read.append(s), entity_aabb(s))[1])
    solids = [SimpleNamespace(center_x=40.0 * i, center_y=0.0, width=10.0, height=10.0) for i in range(1, 5)]
    walkers = [SimpleNamespace(center_x=0.0, center_y=100.0 * i, width=10.0, height=10.0) for i in range(1, 5)]
    before = physics_runtime._BROADPHASE_CACHE.build_count
    for walker in walkers:  # (each brings its own list of the same solids, as an HD-2D room's walkers do)
        physics_runtime.move_entity_with_physics(walker, (60.0, 7.0), list(solids))
    assert physics_runtime._BROADPHASE_CACHE.build_count == before + 1
    assert len(read) == len(walkers) * len(solids), "a move asks several times, but looks once"
    solids[2].center_y = 1.0
    physics_runtime.move_entity_with_physics(walkers[0], (1.0, 0.0), list(solids))
    assert physics_runtime._BROADPHASE_CACHE.build_count == before + 2


def test_a_solid_given_another_shape_where_it_stands_is_met_in_it_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(optional_arcade.arcade, "check_for_collision_with_list", _touching)
    physics_runtime.reset_broadphase_cache()
    door = SimpleNamespace(center_x=200.0, center_y=0.0, width=10.0, height=10.0, mesh_entity_data={"components": {}})
    mover = SimpleNamespace(center_x=0.0, center_y=0.0, width=10.0, height=10.0)
    solids = [door]
    assert not physics_runtime.move_entity_with_physics(mover, (4.0, 0.0), solids).hit_x
    door.mesh_entity_data["components"]["collider"] = {"kind": "box", "w": 360.0, "h": 10.0}  # (its picture is as it was)
    assert physics_runtime.move_entity_with_physics(mover, (20.0, 0.0), solids).hit_x


# ------------------------------------------------------------------------------------------------------------ what is worn
def _old_slots(configured: Any) -> tuple[str, ...]:
    if isinstance(configured, (list, tuple)):
        slots = tuple(dict.fromkeys(s.strip().lower() for s in configured if isinstance(s, str) and s.strip()))
        if slots:
            return slots
    return ("weapon", "armor", "accessory")


def _old_normalise(state: Any, slots: tuple[str, ...]) -> None:
    if not isinstance(state.equipment, dict):
        state.equipment = {}
    equipment = state.equipment
    for slot in slots:
        if slot not in equipment:
            equipment[slot] = None
    for slot in [s for s, v in equipment.items() if s not in slots and not v]:
        del equipment[slot]
    if not any(equipment.values()):
        return
    values = state.values if isinstance(state.values, dict) else {}
    bucket = values.get("inventory")
    items = bucket.get("items") if isinstance(bucket, dict) else None
    owned = dict(items) if isinstance(items, dict) else {}
    for slot in slots:
        item_id = equipment[slot]
        if not item_id:
            continue
        try:
            left = int(owned.get(item_id, 0))
        except (TypeError, ValueError):
            left = 0
        if left <= 0:
            equipment[slot] = None
        else:
            owned[item_id] = left - 1


def test_what_is_worn_is_put_right_as_before_whoever_wrote_it() -> None:
    """A game may write the state itself, between any two reads: every read still sees it."""
    rng = random.Random(5)
    lists: list[Any] = [None, "weapon", [], ["weapon", "shield"], ["Weapon ", "weapon", 3, "ring_1", "ring_2"], ("ring_1", "ring_2", "cloak")]
    config = SimpleNamespace(equipment_slots=None)
    controller = GameStateController(SimpleNamespace(engine_config=config))  # type: ignore[arg-type]
    twin = copy.deepcopy(controller.state)
    cleared = 0
    for _ in range(4000):
        state, what = controller.state, rng.randrange(6)
        slots = _old_slots(config.equipment_slots)
        dice = rng.random()
        for one in (state, twin):  # (the same written into both)
            roll = random.Random(dice)
            if what == 0 and isinstance(one.equipment, dict):
                one.equipment[roll.choice((*slots, "old_slot"))] = roll.choice(("sword", "ring", "", None, ["no name"]))
            elif what == 1:
                count = roll.choice((0, 1, 2, "2", "many", None, 1.9))
                bucket = one.values["inventory"] = one.values.get("inventory") or {}
                bucket["items"] = bucket.get("items") or {}
                bucket["items"][roll.choice(("sword", "ring"))] = count
            elif what == 2 and roll.random() < 0.1:
                one.equipment = roll.choice((None, [], {}, {"cloak": "ring"}))
            elif what == 3 and roll.random() < 0.1:
                one.values["inventory"] = roll.choice((None, {}, {"items": []}, {"items": {"sword": 2, "ring": 1}}))
        if what == 4 and rng.random() < 0.2:
            config.equipment_slots = copy.copy(rng.choice(lists))
        elif what == 5 and isinstance(config.equipment_slots, list):
            config.equipment_slots.append(rng.choice(("belt", "cloak", " ")))  # (in place)
        assert controller.equipment_slots() == list(_old_slots(config.equipment_slots))
        was = [v for v in (twin.equipment or {}).values() if v] if isinstance(twin.equipment, dict) else []
        _old_normalise(twin, _old_slots(config.equipment_slots))
        controller._ensure_game_state()
        assert state.equipment == twin.equipment and list(state.equipment) == list(twin.equipment)
        assert state.values == twin.values
        cleared += len(was) > len([v for v in twin.equipment.values() if v])
    assert cleared > 100


# ------------------------------------------------------------------------------------------------------ boxes in the picture
def _old_in_view(lo: tuple[float, ...], hi: tuple[float, ...], vp: list[list[float]]) -> bool | None:
    """The eight corners, one by one. None: so near the picture's edge that rounding decides."""
    xs, ys = [], []
    for x in (lo[0], hi[0]):
        for y in (lo[1], hi[1]):
            for z in (lo[2], hi[2]):
                w = vp[3][0] * x + vp[3][1] * y + vp[3][2] * z + vp[3][3]
                if abs(w) < 1e-5:
                    return None
                if w <= 1e-6:
                    return True
                xs.append((vp[0][0] * x + vp[0][1] * y + vp[0][2] * z + vp[0][3]) / w)
                ys.append((vp[1][0] * x + vp[1][1] * y + vp[1][2] * z + vp[1][3]) / w)
    if any(abs(v) < 1e-9 for v in (min(xs) - 1, max(xs) + 1, min(ys) - 1, max(ys) + 1)):
        return None
    return min(xs) <= 1 and max(xs) >= -1 and min(ys) <= 1 and max(ys) >= -1


def test_the_boxes_in_the_picture_are_the_same_ones() -> None:
    rng, answers = random.Random(7), {True: 0, False: 0, None: 0}
    for number in range(60):
        camera = Camera(rng.uniform(15, 80), rng.uniform(20, 70), rng.uniform(5, 40), number % 4 == 0)
        camera.target = (rng.uniform(0, 100), rng.uniform(0, 60), rng.uniform(0, 5))
        vp = camera.view_projection(rng.choice((1.0, 16 / 9, 32 / 9)))
        in_view = R._in_view(vp)
        for _ in range(100):
            far = rng.choice((5.0, 30.0, 120.0))
            lo = tuple(camera.target[k] + rng.uniform(-far, far) for k in range(3))
            hi = tuple(v + rng.choice((0.0, rng.uniform(0, 3), rng.uniform(0, 40))) for v in lo)
            old = _old_in_view(lo, hi, vp)
            answers[old] += 1
            assert old is None or in_view(lo, hi) is old
    assert answers[True] > 500 and answers[False] > 500 and answers[None] < 50
