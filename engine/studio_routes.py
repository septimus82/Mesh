"""Mesh Studio's patrol-route editor (TD3-T3d U4): editing a behaviour's route (a list of points) on the map.

"Edit route on the map" in a behaviour's settings starts it; a click on the map adds the middle of the tile clicked
as the next point, a point dragged moves (one edit when let go), a point clicked and Delete (or the button) removes
it, Clear route empties it, Done or Esc finishes. Every change is one ``project_ops.set_behaviour_param`` edit
through Studio's ``_edit`` (one undo step). The route's problems (a point in a wall, a leg nobody can walk) are
``engine.route_check``'s, shown in the panel and drawn on the map while the route is being edited.

The editor is owned by the Studio (``Studio.routes``) and keeps its own state (the route, its selected point, the
point being dragged); the Studio members it uses are pinned in ``tests/test_studio_units.py``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import engine.optional_arcade as optional_arcade
from engine import behaviour_guide
from engine import project_ops as ops
from engine.route_check import route_problems
from engine.studio_ui import C_ERROR, C_MUTED, C_OK, C_WARN, S_ACTIVE, gui

if TYPE_CHECKING:
    from engine.studio import Studio
    from engine.studio_inspector import Rows


class RouteEditor:
    def __init__(self, studio: Studio) -> None:
        self.studio = studio
        self.route: dict[str, str] | None = None  # the patrol route being edited: {entity, behaviour, setting}
        self.route_sel: int | None = None  # its selected point
        self.route_drag: dict[str, Any] | None = None  # a point being dragged

    def edit_route(self, entity_id: str, behaviour: str, setting: str) -> None:
        self.studio._flush_fields()
        self.route = {"entity": entity_id, "behaviour": behaviour, "setting": setting}
        self.route_sel, self.route_drag, self.studio.place_prefab, self.studio.tool = None, None, None, "select"
        self.studio.panel = "route"
        self.studio._rebuild()
        self.studio._say("Click the map to add points in walking order. Drag a point to move it; click one and press "
                         "Delete to remove it.")

    def finish_route(self) -> None:
        self.route, self.route_sel, self.route_drag = None, None, None
        self.studio.panel = "inspect"
        self.studio._rebuild()
        self.studio._say("Route done.")

    def _route_entity(self) -> dict[str, Any] | None:
        return self.studio._entity(self.route["entity"]) if self.route else None

    def _route_points(self) -> list[tuple[float, float]]:
        entity = self._route_entity()
        if entity is None or self.route is None:
            return []
        config = (entity.get("behaviour_config") or {}).get(self.route["behaviour"]) or {}
        return [(float(p["x"]), float(p["y"])) for p in config.get(self.route["setting"]) or []
                if isinstance(p, dict) and "x" in p and "y" in p]

    def _live_route_points(self) -> list[tuple[float, float]]:
        points = self._route_points()
        drag = self.route_drag
        if drag is not None and drag["index"] < len(points):
            points[drag["index"]] = drag["to"]
        return points

    def _set_route(self, points: list[tuple[float, float]], ok: str) -> None:
        route = self.route
        if route is None:
            return
        value = [{"x": x, "y": y} for x, y in points]
        self.studio._edit(lambda s: ops.set_behaviour_param(s, route["entity"], route["behaviour"], route["setting"], value), ok)

    def _route_problems(self) -> list[Any]:
        entity = self._route_entity()
        if entity is None:
            return []
        start = (float(entity.get("x", 0)), float(entity.get("y", 0)))
        return route_problems(self.studio.project.scene(), start, self._live_route_points(), ignore=entity.get("id"))

    def _route_point_at(self, x: float, y: float) -> int | None:
        self.studio._apply_camera()
        for index, point in enumerate(self._live_route_points()):
            sx, sy = self.studio.window.camera.project(point)[:2]
            if abs(sx - x) <= 10 and abs(sy - y) <= 10:
                return index
        return None

    @staticmethod
    def _tile_centre(wx: float, wy: float) -> tuple[float, float]:
        tile = ops.TILE_SIZE
        return float((wx // tile) * tile + tile / 2), float((wy // tile) * tile + tile / 2)

    def remove_route_point(self) -> None:
        points, index = self._route_points(), self.route_sel
        if index is None or index >= len(points):
            return
        del points[index]
        self.route_sel = None
        self._set_route(points, f"Point {index + 1} removed.")

    def clear_route(self) -> None:
        self.route_sel = None
        self._set_route([], "Route cleared.")

    # ------------------------------------------------------------------ the mouse on the map (Studio's handlers)
    def press(self, x: float, y: float, wx: float, wy: float) -> None:
        """A left click on the map at screen (x, y), world (wx, wy): pick up the point there, or add one."""
        index = self._route_point_at(x, y)
        if index is not None:  # pick it up (a click without moving just selects it)
            self.route_sel = index
            self.route_drag = {"index": index, "to": self._live_route_points()[index], "moved": False}
            self.studio._rebuild()
        else:
            points = self._route_points() + [self._tile_centre(wx, wy)]
            self.route_sel = len(points) - 1
            self._set_route(points, f"Point {len(points)} added.")

    def drag_to(self, x: float, y: float) -> None:
        """The mouse dragged to screen (x, y): the point picked up follows it, tile by tile (shown, not saved)."""
        if self.route_drag is None:
            return
        to = self._tile_centre(*self.studio._to_world(x, y))
        if to != self.route_drag["to"]:
            self.route_drag.update(to=to, moved=True)

    def release(self) -> None:
        """The mouse let go: a point that was moved is saved where it is (one edit); a click only selected it."""
        moving, self.route_drag = self.route_drag, None
        if moving is not None and moving["moved"]:
            points = self._route_points()
            points[moving["index"]] = moving["to"]
            self._set_route(points, f"Point {moving['index'] + 1} moved.")

    # ------------------------------------------------------------------ the panel, the map and the layout dump
    def section(self, rows: Rows, width: int) -> None:
        entity = self._route_entity()
        if entity is None or self.route is None:
            rows.add(self.studio._label("That object is gone.", color=C_MUTED))
            rows.add(self.studio._button("Done", self.finish_route, width=80))
            return
        info = behaviour_guide.guide(self.route["behaviour"])
        rows.add(self.studio._label("Route", bold=True, size=12))
        rows.add(self.studio._label(f"{entity.get('name') or 'Object'}: {info.label}", color=C_MUTED, size=10, width=width))
        rows.add(self.studio._label("Click the map to add the next point. Drag a point to move it. Click a point, then "
                                    "Delete (or the button) to remove it. It walks them in order, then back to the first.",
                                    color=C_MUTED, size=9, width=width))
        points = self._route_points()
        problems = self._route_problems()
        rows.add(self.studio._label(f"{len(points)} point(s)", size=11))
        if not points:
            rows.add(self.studio._label("No points yet: click the map where it should walk.", color=C_WARN, size=10, width=width))
        elif len(points) < 2:
            rows.add(self.studio._label("Add at least one more point.", color=C_WARN, size=10, width=width))
        elif not problems:
            rows.add(self.studio._label("It can walk this route.", color=C_OK, size=10, width=width))
        for problem in problems:
            rows.add(self.studio._label(problem.text, color=C_ERROR, size=10, width=width))
        half = (width - 6) // 2
        row = gui.UIBoxLayout(vertical=False, space_between=6)
        row.add(self.studio._button(f"Remove point {self.route_sel + 1}" if self.route_sel is not None else "Remove point",
                                    self.remove_route_point, width=half, disabled=self.route_sel is None))
        row.add(self.studio._button("Clear route", self.clear_route, width=half, disabled=not points))
        rows.add(row)
        rows.add(self.studio._button("Done", self.finish_route, width=80, style=S_ACTIVE))

    def draw(self) -> None:
        a = optional_arcade.arcade
        entity = self._route_entity()
        if entity is None:
            return
        points = self._live_route_points()
        problems = self._route_problems()
        bad_points = {p.point for p in problems if p.point is not None}
        bad_legs = {p.leg for p in problems if p.leg is not None}
        start = (float(entity.get("x", 0)), float(entity.get("y", 0)))
        legs: list[tuple[int | None, int]] = ([(None, 0)] if points else []) + [(i, i + 1) for i in range(len(points) - 1)]
        if len(points) > 2:
            legs.append((len(points) - 1, 0))
        for leg in legs:
            x0, y0 = start if leg[0] is None else points[leg[0]]
            x1, y1 = points[leg[1]]
            color = (240, 90, 80) if leg in bad_legs else ((255, 255, 255, 110) if leg[0] is None else (120, 220, 255))
            a.draw_line(x0, y0, x1, y1, color, (2 if leg[0] is None else 3) / self.studio.zoom)
        for index, (x, y) in enumerate(points):
            color = (240, 90, 80) if index in bad_points else (255, 220, 90)
            a.draw_circle_filled(x, y, 9 / self.studio.zoom, color)
            if index == self.route_sel:
                a.draw_circle_outline(x, y, 13 / self.studio.zoom, (255, 255, 255), 2 / self.studio.zoom)
            self.studio._text(f"route:{index}", str(index + 1), x, y + 12 / self.studio.zoom, (255, 255, 255), 11)

    def dump(self) -> dict[str, Any]:
        points = self._live_route_points()
        return {"points": [list(p) for p in points],
                "screen": [list(self.studio.window.camera.project(p)[:2]) for p in points], "selected": self.route_sel,
                "problems": [{"kind": p.kind, "text": p.text, "point": p.point, "leg": p.leg} for p in self._route_problems()]}
