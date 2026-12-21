"""TD3-T3d PR-0 (characterisation of U4): Studio's patrol-route editor as it works today, on a fake Studio (as
``test_studio_canvas.py`` does), so moving it to ``engine.studio_routes`` (T3d PR-5) can be shown to change nothing:
the route's points from the behaviour's settings, its problems, which point is under the mouse at two zooms, the tile
centre a click adds, and set / remove / clear each making one ``set_behaviour_param`` edit."""

from __future__ import annotations

import functools
import sys
from types import SimpleNamespace
from typing import Any

import pytest

from engine import authoring
from engine import project_ops as ops

pytestmark = pytest.mark.fast

ROUTE = {"entity": "guard", "behaviour": "Patrol", "setting": "patrol_points"}
METHODS = ("_entity", "_route_entity", "_route_points", "_live_route_points", "_set_route", "_route_problems",
           "_route_point_at", "_apply_camera", "remove_route_point", "clear_route", "edit_route", "finish_route")


def cell(col: int, row: int) -> tuple[float, float]:
    """The middle of a tile of the 10 x 8 map below (row 0 at the top)."""
    return col * 32 + 16.0, (8 - row) * 32 - 16.0


def _room(points: list[Any]) -> dict[str, Any]:
    """A 10 x 8 map with a wall down column 5, rows 0-5; a solid guard who walks ``points``."""
    scene, _path, _doc = ops.add_map({"name": "R", "entities": []}, "packs/x/scenes/r.json", width=10, height=8)
    scene = ops.paint_tiles(scene, ops.WALLS, [(5, r) for r in range(6)], 9)
    x, y = cell(1, 1)
    scene["entities"] = [{"id": "guard", "name": "Guard", "x": x, "y": y, "solid": True, "behaviours": ["Patrol"],
                          "behaviour_config": {"Patrol": {"patrol_points": points}}}]
    return scene


def _studio(scene: dict[str, Any], **fields: Any) -> SimpleNamespace:
    """A fake Studio running the real route methods; its ``_edit`` applies the change and counts it."""
    from engine.studio import Studio
    from engine.studio_routes import RouteEditor

    fake = SimpleNamespace(route=dict(ROUTE), route_sel=None, route_drag=None, place_prefab=None, tool="select",
                           panel="route", zoom=1.0, cam=[100.0, 100.0], edits=[], said=[], scene=scene)
    fake.__dict__.update(fields)
    fake.project = SimpleNamespace(scene=lambda: fake.scene)
    fake.window = SimpleNamespace(width=1280, height=720, camera=_Camera())
    fake._map_rect = lambda: (230, 950, 26, 676)
    fake._flush_fields = fake._rebuild = lambda: None
    fake._say = lambda text, ok=True: fake.said.append(text)

    def edit(change: Any, ok: str = "") -> bool:
        fake.scene = change(fake.scene)
        fake.edits.append(ok)
        return True

    fake._edit = edit
    fake.studio = fake  # the route editor (engine.studio_routes) reaches Studio's members through `studio`
    for name in METHODS:
        setattr(fake, name, getattr(RouteEditor if hasattr(RouteEditor, name) else Studio, name).__get__(fake))
    return fake


class _Camera:
    """Screen = (world - position) * zoom + the window's middle (what Studio's map camera does)."""

    zoom, position = 1.0, (0.0, 0.0)

    def project(self, point: tuple[float, float]) -> tuple[float, float]:
        return ((point[0] - self.position[0]) * self.zoom + 640, (point[1] - self.position[1]) * self.zoom + 360)


@pytest.fixture
def ran(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The catalogue ops Studio's own code calls (not the test's, nor the ones an op runs inside)."""
    calls: list[str] = []
    for name in authoring.EDIT_OPS:
        def recorded(*args: Any, _fn: Any = getattr(ops, name), _name: str = name, **kwargs: Any) -> Any:
            if sys._getframe(1).f_globals.get("__name__", "").startswith("engine.studio"):
                calls.append(_name)
            return _fn(*args, **kwargs)
        monkeypatch.setattr(ops, name, functools.wraps(getattr(ops, name))(recorded))
    return calls


def test_the_route_is_the_behaviour_s_points_with_a_drag_shown_live() -> None:
    studio = _studio(_room([{"x": 48, "y": 80}, {"x": 1}, "junk", {"x": "16", "y": 16.5}]))
    assert studio._route_points() == [(48.0, 80.0), (16.0, 16.5)]
    studio.route_drag = {"index": 1, "to": (99.0, 98.0), "moved": True}
    assert studio._live_route_points() == [(48.0, 80.0), (99.0, 98.0)]
    assert studio._route_points() == [(48.0, 80.0), (16.0, 16.5)], "the drag isn't stored until it is let go"
    studio.route = {**ROUTE, "entity": "nobody"}
    assert studio._route_points() == [] and studio._route_problems() == []


def test_a_point_in_a_wall_is_a_problem() -> None:
    studio = _studio(_room([dict(zip("xy", cell(2, 1))), dict(zip("xy", cell(5, 2))), dict(zip("xy", cell(2, 3)))]))
    problems = studio._route_problems()
    assert [(p.kind, p.point) for p in problems] == [("wall", 1)]
    assert problems[0].text == "Point 2 is inside a wall or a solid object: nobody can stand there."
    studio.scene = _room([dict(zip("xy", cell(2, 1))), dict(zip("xy", cell(2, 3)))])
    assert studio._route_problems() == [], "the guard doesn't block its own route"


def test_the_point_under_the_mouse_at_two_zooms() -> None:
    studio = _studio(_room([{"x": 108, "y": 100}, {"x": 300, "y": 100}]))
    middle = (590, 351)  # the map's middle on screen, where Studio's camera centre (100, 100) is drawn
    assert studio._route_point_at(*middle) == 0, "8 px from the first point at zoom 1: within reach"
    studio.zoom = 2.0
    assert studio._route_point_at(*middle) is None, "16 px away at zoom 2"
    assert studio._route_point_at(606, 351) == 0
    assert studio._route_point_at(990, 351) == 1


def test_a_click_adds_the_middle_of_its_tile() -> None:
    from engine.studio_routes import RouteEditor as Studio  # (the route editor's code, moved from Studio)

    assert ops.TILE_SIZE == 32
    assert Studio._tile_centre(33.0, 70.0) == (48.0, 80.0)
    assert Studio._tile_centre(0.0, 31.9) == (16.0, 16.0)
    assert Studio._tile_centre(-1.0, -40.0) == (-16.0, -48.0)


def test_set_remove_and_clear_are_one_behaviour_edit_each(ran: list[str]) -> None:
    from engine.studio_routes import RouteEditor as Studio  # (the route editor's code, moved from Studio)

    studio = _studio(_room([{"x": 48.0, "y": 80.0}]))
    studio._set_route(studio._route_points() + [Studio._tile_centre(100.0, 100.0)], "Point 2 added.")
    assert (ran, studio.edits) == (["set_behaviour_param"], ["Point 2 added."])
    assert studio._route_points() == [(48.0, 80.0), (112.0, 112.0)]
    studio.route_sel = 0
    studio.remove_route_point()
    assert (ran[1:], studio.edits[1:], studio.route_sel) == (["set_behaviour_param"], ["Point 1 removed."], None)
    assert studio._route_points() == [(112.0, 112.0)]
    studio.remove_route_point()  # nothing selected: no edit
    studio.route_sel = 5
    studio.remove_route_point()  # a point that isn't there: no edit
    assert len(ran) == len(studio.edits) == 2
    studio.clear_route()
    assert (ran[2:], studio.edits[2:]) == (["set_behaviour_param"], ["Route cleared."])
    assert studio._route_points() == []
    assert studio.scene["entities"][0]["behaviour_config"]["Patrol"]["patrol_points"] == []


def test_starting_and_finishing_a_route(ran: list[str]) -> None:
    studio = _studio(_room([]), route=None, route_sel=2, route_drag={"index": 0}, place_prefab={"id": "x"}, tool="light",
                     panel="inspect")
    studio.edit_route("guard", "Patrol", "patrol_points")
    assert (studio.route, studio.route_sel, studio.route_drag, studio.place_prefab, studio.tool, studio.panel) == (
        ROUTE, None, None, None, "select", "route")
    studio.finish_route()
    assert (studio.route, studio.panel, studio.said[-1]) == (None, "inspect", "Route done.")
    assert ran == [] and studio.edits == []
