"""What a ``World.stand`` in a room with water costs (the chase's and the way home's searches ask it thousands of times): the
answers are the same to the bit (checked against the older code over random points in rooms with ponds, rivers, a bridge and
sculpted ground when it was changed); these count the work so it stays cheap."""

from __future__ import annotations

from typing import Any

import pytest

from engine import project_ops as ops
from engine import water
from engine.hd2d import river
from engine.hd2d.settings import parse_hd2d
from engine.hd2d.world import World

pytestmark = pytest.mark.fast


def _pond_room(shape: str) -> World:
    scene: dict[str, Any] = {"entities": [], "settings": {"world_width": 1600, "world_height": 1200, "hd2d": {
        "ground": {"texture": "assets/textures/grass.png", "from": [0, 0], "to": [1600, 1200]}}}}
    scene, pid = ops.place_blank(scene, "start", "Lake", 800.0, 600.0)
    scene = ops.set_water(scene, pid, preset="natural_pond", shape=shape, width=500.0, height=300.0, passable="block")
    return World(parse_hd2d(scene["settings"]["hd2d"]), {}, river.ponds_of(scene["entities"]))


def test_a_stand_in_a_room_with_water_reads_the_floors_under_its_five_points_once_each(monkeypatch: pytest.MonkeyPatch) -> None:
    world = _pond_room("ellipse")
    calls = [0]
    real = world.heights_at

    def counted(x: float, y: float) -> Any:
        calls[0] += 1
        return real(x, y)

    monkeypatch.setattr(world, "heights_at", counted)
    assert world.stand(25.0, 18.75, 0.0, 0.3, 0.19) is None, "in the lake"
    assert calls[0] == 5, calls[0]


def test_line_clear_does_not_ask_the_water_it_ignores(monkeypatch: pytest.MonkeyPatch) -> None:
    world = _pond_room("ellipse")
    asked = [0]
    real = world._point_excess

    def counted(*args: Any) -> float:
        asked[0] += 1
        return real(*args)

    monkeypatch.setattr(world, "_point_excess", counted)
    assert world.line_clear((5.0, 18.75, 0.0), (45.0, 18.75, 0.0)), "across the lake: water is ignored"
    assert asked[0] == 0


def test_an_ellipse_is_not_given_a_harmonic_outline_to_sum_but_a_natural_shape_is(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = [0]
    real = water._radius

    def counted(*args: Any) -> float:
        asked[0] += 1
        return real(*args)

    monkeypatch.setattr(water, "_radius", counted)
    for shape, expected in (("ellipse", 0), ("natural", 2)):
        pond = _pond_room(shape).ponds[0][0]
        asked[0] = 0  # (building the room drew the outline)
        assert water.inside(pond.water, pond.centre, (pond.centre[0] + 10.0, pond.centre[1]))
        water.inset(pond.water, pond.centre, (pond.centre[0] + 10.0, pond.centre[1]))
        assert asked[0] == expected, (shape, asked[0])
