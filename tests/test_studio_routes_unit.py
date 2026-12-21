"""TD3-T3d PR-5 (U4): the patrol-route editor as its own unit (``engine.studio_routes.RouteEditor``).

A real ``RouteEditor`` on a fake Studio that has only the members the editor is pinned to (tests/test_studio_units.py)
plus what Studio's own mouse and key handlers read before they hand a click to it. The map's camera is the identity
here (a screen pixel is a world pixel), so distances on screen are distances on the map.

- The editor's input: a click adds the middle of its tile as the next point and selects it (one edit); a click
  within 10 px of a point picks it up instead (no edit); a drag moves it tile by tile, shown, not saved; letting go
  saves it (one edit); a click without a drag only selects; Delete removes the selected point.
- Studio's handlers (``on_mouse_press`` / ``on_mouse_drag`` / ``on_mouse_release`` / ``on_key_press``), run for
  real, hand the route clicks, drags and keys to ``Studio.routes``.
- The route's state and methods have one owner: no other Studio module names them on ``self``.
"""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from engine import optional_arcade
from engine import project_ops as ops
from engine.studio_routes import RouteEditor

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parents[1]
LEFT = optional_arcade.arcade.MOUSE_BUTTON_LEFT


def _room(points: list[dict[str, float]]) -> dict[str, Any]:
    scene, _path, _doc = ops.add_map({"name": "R", "entities": []}, "packs/x/scenes/r.json", width=10, height=8)
    scene["entities"] = [{"id": "guard", "name": "Guard", "x": 16.0, "y": 16.0, "solid": True, "behaviours": ["Patrol"],
                          "behaviour_config": {"Patrol": {"patrol_points": points}}}]
    return scene


class _Camera:
    def project(self, point: tuple[float, float]) -> tuple[float, float]:
        return point[0], point[1]


def _studio(points: list[dict[str, float]]) -> SimpleNamespace:
    """A fake Studio editing the guard's route; ``edits`` lists each edit's message, ``said`` what it said."""
    fake = SimpleNamespace(scene=_room(points), edits=[], said=[], rebuilds=0, zoom=1.0, panel="route",
                           place_prefab=None, tool="select", window=SimpleNamespace(camera=_Camera()),
                           # what Studio's handlers read before a route click, drag or key reaches the editor
                           mode="edit", modal=None, menu=None, panning=False, mouse=(0, 0), sheet_drag=None, stroke=None,
                           _fields=[], keys=set(), hd2d=SimpleNamespace(active=False, dragging=False,
                                                                brush=SimpleNamespace(stroke=None)))
    fake.project = SimpleNamespace(scene=lambda: fake.scene)
    fake._entity = lambda eid: next((e for e in fake.scene["entities"] if e.get("id") == eid), None)
    fake._apply_camera = fake._flush_fields = lambda: None
    fake._to_world = lambda x, y: (float(x), float(y))
    fake._say = lambda text, ok=True: fake.said.append(text)
    fake._sheet_cell = lambda x, y, clamp=False: None
    fake._in_map = fake._settle_fields = lambda *a: True
    fake._typing = lambda: False

    def rebuild() -> None:
        fake.rebuilds += 1

    def edit(change: Any, ok: str = "") -> bool:
        fake.scene = change(fake.scene)
        fake.edits.append(ok)
        return True

    fake._rebuild, fake._edit = rebuild, edit
    fake.routes = RouteEditor(fake)  # type: ignore[arg-type]
    fake.routes.route = {"entity": "guard", "behaviour": "Patrol", "setting": "patrol_points"}
    return fake


def _saved(fake: SimpleNamespace) -> list[dict[str, float]]:
    return fake.scene["entities"][0]["behaviour_config"]["Patrol"]["patrol_points"]


def test_a_click_adds_its_tile_s_middle_and_selects_it() -> None:
    fake = _studio([{"x": 48.0, "y": 80.0}])
    fake.routes.press(200, 300, 200.0, 300.0)
    assert fake.edits == ["Point 2 added."] and fake.routes.route_sel == 1
    assert _saved(fake) == [{"x": 48.0, "y": 80.0}, {"x": 208.0, "y": 304.0}]
    assert fake.routes.route_drag is None


def test_a_click_within_10_px_of_a_point_picks_it_up() -> None:
    fake = _studio([{"x": 48.0, "y": 80.0}, {"x": 112.0, "y": 80.0}])
    fake.routes.press(122, 80, 122.0, 80.0)  # 10 px right of point 2: on it
    assert (fake.edits, fake.routes.route_sel, fake.rebuilds) == ([], 1, 1)
    assert fake.routes.route_drag == {"index": 1, "to": (112.0, 80.0), "moved": False}
    fake.routes.release()  # let go without moving: it was only selected
    assert (fake.edits, fake.routes.route_drag, fake.routes.route_sel) == ([], None, 1)
    fake.routes.press(48, 91, 48.0, 91.0)  # 11 px above point 1: not on it, a new point
    assert fake.edits == ["Point 3 added."] and fake.routes.route_sel == 2
    assert _saved(fake)[2] == {"x": 48.0, "y": 80.0}, "the new point is the middle of the tile clicked"


def test_a_drag_moves_a_point_tile_by_tile_and_saves_it_when_let_go() -> None:
    fake = _studio([{"x": 48.0, "y": 80.0}, {"x": 112.0, "y": 80.0}])
    fake.routes.press(48, 80, 48.0, 80.0)
    fake.routes.drag_to(60, 90)  # still in the same tile
    assert fake.routes.route_drag == {"index": 0, "to": (48.0, 80.0), "moved": False}
    fake.routes.drag_to(150, 150)
    assert fake.routes.route_drag == {"index": 0, "to": (144.0, 144.0), "moved": True}
    assert fake.routes.dump()["points"] == [[144.0, 144.0], [112.0, 80.0]], "shown where it is dragged"
    assert fake.edits == [] and _saved(fake)[0] == {"x": 48.0, "y": 80.0}, "not saved before it is let go"
    fake.routes.release()
    assert fake.edits == ["Point 1 moved."] and fake.routes.route_drag is None
    assert _saved(fake) == [{"x": 144.0, "y": 144.0}, {"x": 112.0, "y": 80.0}]
    fake.routes.drag_to(10, 10)  # nothing picked up: nothing moves
    fake.routes.release()
    assert fake.edits == ["Point 1 moved."]


def test_delete_removes_the_selected_point() -> None:
    fake = _studio([{"x": 48.0, "y": 80.0}, {"x": 112.0, "y": 80.0}])
    fake.routes.press(112, 80, 112.0, 80.0)
    fake.routes.release()
    fake.routes.remove_route_point()
    assert fake.edits == ["Point 2 removed."] and fake.routes.route_sel is None
    assert _saved(fake) == [{"x": 48.0, "y": 80.0}]


def test_the_layout_dump_shows_points_screen_selection_and_problems() -> None:
    fake = _studio([{"x": 48.0, "y": 80.0}])
    fake.routes.route_sel = 0
    assert fake.routes.dump() == {"points": [[48.0, 80.0]], "screen": [[48.0, 80.0]], "selected": 0, "problems": []}


def test_studio_s_handlers_hand_route_clicks_drags_and_keys_to_the_editor() -> None:
    from engine.studio import Studio

    fake = _studio([{"x": 48.0, "y": 80.0}])
    press, drag, release, key = (getattr(Studio, n).__get__(fake) for n in (
        "on_mouse_press", "on_mouse_drag", "on_mouse_release", "on_key_press"))
    assert press(200, 300, LEFT, 0) is True
    assert fake.edits == ["Point 2 added."] and fake.routes.route_sel == 1
    assert press(48, 80, LEFT, 0) is True and fake.routes.route_drag is not None
    assert drag(150, 150, 0, 0, LEFT, 0) is True
    assert fake.routes.route_drag["to"] == (144.0, 144.0)
    assert release(150, 150, LEFT, 0) is True
    assert fake.edits[-1] == "Point 1 moved." and fake.routes.route_drag is None
    k = optional_arcade.arcade.key
    assert key(k.DELETE, 0) is True
    assert fake.edits[-1] == "Point 1 removed." and _saved(fake) == [{"x": 208.0, "y": 304.0}]
    assert key(k.ESCAPE, 0) is True
    assert (fake.routes.route, fake.panel, fake.said[-1]) == (None, "inspect", "Route done.")


MOVED = {"route", "route_sel", "route_drag", "edit_route", "finish_route", "_route_entity", "_route_points",
         "_live_route_points", "_set_route", "_route_problems", "_route_point_at", "_tile_centre", "remove_route_point",
         "clear_route", "_route_panel", "_draw_route", "_route_dump"}


def test_the_route_state_and_methods_have_one_owner() -> None:
    """No other Studio module keeps or calls the route editor's members on itself (a caller left on the old name)."""
    found = []
    for path in sorted((ROOT / "engine").glob("studio*.py")):
        if path.name == "studio_routes.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Attribute) and node.attr in MOVED and isinstance(node.value, ast.Name)
                    and node.value.id == "self") or (isinstance(node, ast.FunctionDef) and node.name in MOVED):
                found.append(f"{path.name}:{node.lineno} {getattr(node, 'attr', None) or getattr(node, 'name', '')}")
    assert found == [], f"the route editor's members outside engine.studio_routes (use Studio.routes): {found}"


def test_nothing_outside_the_editor_s_methods_can_reach_studio() -> None:
    """test_studio_units scans the unit class's methods (REVIEW_979 P3-2): the route module keeps nothing else that could
    be handed the editor or Studio: at module level only imports, the TYPE_CHECKING block and RouteEditor; in the class
    body only methods (``staticmethod`` the one decorator)."""
    tree = ast.parse((ROOT / "engine" / "studio_routes.py").read_text(encoding="utf-8"))
    other = [ast.unparse(n)[:60] for n in tree.body[1:] if not (
        isinstance(n, (ast.Import, ast.ImportFrom)) or (isinstance(n, ast.If) and ast.unparse(n.test) == "TYPE_CHECKING")
        or (isinstance(n, ast.ClassDef) and n.name == "RouteEditor"))]
    assert other == [], other
    (cls,) = [n for n in tree.body if isinstance(n, ast.ClassDef)]
    assert all(isinstance(n, ast.FunctionDef) for n in cls.body), [ast.unparse(n)[:60] for n in cls.body
                                                                    if not isinstance(n, ast.FunctionDef)]
    assert {ast.unparse(d) for n in cls.body if isinstance(n, ast.FunctionDef) for d in n.decorator_list} == {"staticmethod"}


def _busy(fake: SimpleNamespace) -> Any:
    """Studio's own "is the person in the middle of something" check (an AI may not start a play-test then), on the fake."""
    from engine.studio import Studio

    fake.__dict__.update(_closing=False, _held=False, drag=None, handle_drag=None)
    fake.hd2d.drag, fake.hd2d.river = None, SimpleNamespace(gesture=None, draft=None)
    return Studio._busy_for_ai.__get__(fake)


def test_an_ai_waits_while_a_route_point_is_being_dragged() -> None:
    """REVIEW_978 P3-2 (R5): a waypoint picked up counts as dragging for Studio._busy_for_ai."""
    fake = _studio([{"x": 48.0, "y": 80.0}])
    busy = _busy(fake)
    assert busy() == ""
    fake.routes.press(48, 80, 48.0, 80.0)  # point 1 picked up
    assert busy() == "The person is in the middle of dragging or painting."
    fake.routes.release()
    assert busy() == ""


def test_finishing_the_route_mid_drag_lets_go_of_the_point() -> None:
    """REVIEW_978 P3-2 (R6): Esc / Done while a point is held ends the drag too, and saves nothing."""
    fake = _studio([{"x": 48.0, "y": 80.0}])
    busy = _busy(fake)
    fake.routes.press(48, 80, 48.0, 80.0)
    fake.routes.drag_to(150, 150)
    fake.routes.finish_route()
    assert (fake.routes.route, fake.routes.route_sel, fake.routes.route_drag) == (None, None, None)
    assert busy() == "" and fake.edits == [] and _saved(fake) == [{"x": 48.0, "y": 80.0}]
