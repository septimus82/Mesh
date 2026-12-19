"""#806 E17: Patrol and PatrolPath walk on HD-2D floors as the player does (World.move): up and down the stairs,
stopped by ledges, walls and the solids on their level, never inside anything or floating. 2D rooms: the scene's 2D
mover, as before. Headless: a World from parse_hd2d and the stone crossing's Blender collision."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from engine.behaviours.patrol import PatrolBehaviour
from engine.behaviours.patrol_path import PatrolPathBehaviour
from engine.hd2d.glb import load_glb
from engine.hd2d.settings import parse_hd2d
from engine.hd2d.world import World, elevation_of

pytestmark = pytest.mark.fast

CROSSING = Path(__file__).resolve().parents[1] / "tooling" / "hd2d_assets" / "stone_crossing.glb"
DT = 1 / 60


@pytest.fixture(scope="module")
def world() -> World:
    settings = parse_hd2d({"structures": [{"id": "crossing", "model": "c.glb", "x": 512, "y": 384}],
                           "ground": {"to": [1024, 768]}})
    return World(settings, {"c.glb": load_glb(CROSSING)})


def _walker(x_m: float, y_m: float, elevation_m: float = 0.0, *, solid: bool = False) -> SimpleNamespace:
    """A 32 x 48 px character whose feet box (the bottom quarter) is centred at (x, y) m."""
    return SimpleNamespace(center_x=x_m * 32, center_y=y_m * 32 + 18, width=32.0, height=48.0, scale_x=1.0,
                           solid=solid, mesh_name="guard",
                           mesh_entity_data={"elevation": elevation_m * 32,
                                             "components": {"collider": {"kind": "box", "auto": True}}})


def _point(x_m: float, y_m: float) -> dict[str, float]:
    return {"x": x_m * 32, "y": y_m * 32 + 18}  # (a character's centre whose feet are at (x, y) m)


def _no_2d_move(*_a: Any, **_k: Any) -> None:
    raise AssertionError("an HD-2D room with floors moved a patroller with the 2D mover")


def _window(world: World | None, solids: list[Any] | None = None, mover: Any = _no_2d_move) -> SimpleNamespace:
    scene = SimpleNamespace(solid_sprites=solids or [], move_entity_with_collision=mover)
    return SimpleNamespace(hd2d_world=world, scene_controller=scene, move_entity_with_collision=mover)


def _stands(world: World, sprite: SimpleNamespace) -> bool:
    """Where it is, at the elevation it has, is a place a character can stand: not in a wall, not floating."""
    got = world.stand(sprite.center_x / 32, (sprite.center_y - 18) / 32, elevation_of(sprite), 0.3, 0.19)
    return got is not None and got[0] == pytest.approx(elevation_of(sprite), abs=1e-3)


def test_patrol_climbs_the_stairs_onto_the_platform_and_walks_back_down(world: World) -> None:
    guard = _walker(10, 3)
    patrol = PatrolBehaviour(guard, _window(world), patrol_points=[_point(10, 3), _point(10, 12)], patrol_speed=120.0)
    arrivals = []
    for _ in range(420):
        before = patrol.current_index
        patrol.update(DT)
        assert _stands(world, guard)
        if patrol.current_index != before:
            arrivals.append((before, guard.mesh_entity_data["elevation"], getattr(guard, "mesh_hd2d_floor", None),
                             (guard.center_x, guard.center_y)))
    top = next(a for a in arrivals if a[0] == 1)
    assert top[1] == pytest.approx(64.0) and top[2] == "crossing/col_platform_west", "up the west stairs"
    assert top[3] == pytest.approx((320.0, 402.0)), "onto its point"
    back = next(a for a in arrivals[arrivals.index(top):] if a[0] == 0)
    assert back[1] == pytest.approx(0.0) and back[2] == "ground", "and back down to the ground"


def test_patrol_path_is_stopped_by_a_ledge_and_a_wall_never_inside(world: World) -> None:
    low = _walker(16, 12)  # on the ground under the bridge, heading east into the east platform's side
    ledge = PatrolPathBehaviour(low, _window(world), waypoints=[[24 * 32, 12 * 32 + 18]], speed=120.0)
    high = _walker(24, 11, 2.0)  # on the east platform, heading into the hut
    wall = PatrolPathBehaviour(high, _window(world), waypoints=[[22 * 32, 13.5 * 32 + 18]], speed=120.0)
    for _ in range(300):
        ledge.update(DT)
        wall.update(DT)
        assert _stands(world, low) and _stands(world, high)
    assert low.center_x / 32 == pytest.approx(19 - 0.3, abs=0.1) and low.mesh_entity_data["elevation"] == 0.0
    assert high.mesh_entity_data["elevation"] == pytest.approx(64.0)
    assert world.stand(22.0, 13.5, 2.0, 0.3, 0.19) is None and ((high.center_y - 18) / 32 < 13.5 - 0.5), "outside"


def test_solids_on_its_level_stop_a_patrol_but_not_those_on_another_floor(world: World) -> None:
    on_deck = _walker(16, 12, 2.0, solid=True)  # standing on the bridge, over the way under it
    under = _walker(16, 10.5)
    patrol = PatrolBehaviour(under, _window(world, [on_deck]), patrol_points=[_point(16, 10.5), _point(16, 15)],
                             patrol_speed=120.0)
    for _ in range(80):
        patrol.update(DT)
    assert (under.center_y - 18) / 32 > 13.0 and under.mesh_entity_data["elevation"] == 0.0, "walked under it"
    in_the_way = _walker(16, 14, 0.0, solid=True)
    blocked = _walker(16, 10.5)
    patrol = PatrolBehaviour(blocked, _window(world, [in_the_way]), patrol_points=[_point(16, 10.5), _point(16, 15)],
                             patrol_speed=120.0)
    furthest = 0.0
    for _ in range(120):
        patrol.update(DT)
        furthest = max(furthest, (blocked.center_y - 18) / 32)
    assert furthest < 14.0 - 0.3, "a solid on its own floor stops it"


def test_a_patroller_authored_off_its_floor_is_seated_once_then_walks(world: World,
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    seats: list[Any] = []
    reseat = world.reseat
    monkeypatch.setattr(world, "reseat", lambda sprite: seats.append(sprite) or reseat(sprite))
    above = _walker(10, 3, 1.0)  # 1 m over the ground: World.move alone would never move it
    patrol = PatrolBehaviour(above, _window(world), patrol_points=[_point(10, 3), _point(10, 12)], patrol_speed=120.0)
    below = _walker(10, 12, 1.0)  # 1 m under the west platform's top, inside it
    path = PatrolPathBehaviour(below, _window(world), waypoints=[[12 * 32, 12 * 32 + 18]], speed=60.0)
    top = 0.0
    for frame in range(180):
        patrol.update(DT)
        path.update(DT)
        top = max(top, above.mesh_entity_data["elevation"])
        if frame:  # (Patrol's first frame only turns to its next point: it starts on the first)
            assert _stands(world, above) and _stands(world, below)
    # (seated once each, on its first walk: Patrol's is its second frame)
    assert len(seats) == 2 and seats[0] is below and seats[1] is above
    assert top == pytest.approx(64.0), "seated on the ground, then up the stairs"
    assert below.mesh_entity_data["elevation"] == pytest.approx(64.0) and below.center_x / 32 > 11.5, "on and along"


@pytest.mark.parametrize("world_kind", ["no world attribute", "None"])
def test_2d_rooms_still_use_the_scene_mover_with_the_same_steps(world_kind: str) -> None:
    calls: list[tuple[float, float]] = []

    def mover(sprite: Any, dx: float, dy: float, friction: float = 1.0) -> None:  # noqa: ARG001
        calls.append((dx, dy))
        sprite.center_x += dx
        sprite.center_y += dy

    def window() -> SimpleNamespace:
        w = _window(None, mover=mover)
        if world_kind == "no world attribute":
            del w.hd2d_world
        return w

    a = SimpleNamespace(center_x=0.0, center_y=0.0, mesh_entity_data={}, mesh_name="a")
    patrol = PatrolBehaviour(a, window(), patrol_points=[{"x": 0, "y": 0}, {"x": 100, "y": 0}], patrol_speed=60.0)
    for _ in range(3):
        patrol.update(DT)
    assert calls == [(1.0, 0.0), (1.0, 0.0)] and (a.center_x, a.center_y) == (2.0, 0.0)  # (frame 1: at point 0)
    calls.clear()
    b = SimpleNamespace(center_x=0.0, center_y=0.0, mesh_entity_data={}, mesh_name="b", mesh_id="b")
    path = PatrolPathBehaviour(b, window(), waypoints=[[0, 30]], speed=60.0)
    for _ in range(2):
        path.update(DT)
    assert calls == [(0.0, 1.0), (0.0, 1.0)] and "elevation" not in b.mesh_entity_data
