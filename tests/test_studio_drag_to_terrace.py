"""G4-6: dragging an object in an HD-2D room onto a terrace kept its height and buried it. The drop takes the floor under the
mouse, as placing does; an object deliberately raised above its floor keeps that distance to the new floor."""

from __future__ import annotations

from types import MethodType, SimpleNamespace
from typing import Any

import pytest

from engine import project_ops as ops
from engine.studio_hd2d import Hd2dView

pytestmark = pytest.mark.fast


class _Terrace:
    """Ground (0 m) west of x = 10 m, a terrace 2 m up east of it."""

    def stand(self, x: float, y: float, z: float, hw: float, hd: float) -> tuple[float, str]:
        return (0.0, "ground") if x < 10.0 else (2.0, "terrace")

    def walkable_hit(self, origin: Any, direction: Any) -> tuple[tuple[float, float, float], str]:
        x = origin  # (the fake ray's origin is the mouse x in metres)
        return (x, 5.0, 0.0 if x < 10.0 else 2.0), "ground" if x < 10.0 else "terrace"


def _drag(entity: dict[str, Any], mouse_m: float, to_px: float) -> list[tuple[str, dict[str, Any]]]:
    scene = {"name": "R", "schema_version": 1, "version": 1, "entities": [entity]}
    edits: list[dict[str, Any]] = []

    def edit(change: Any, *_ok: Any) -> bool:
        edits.append(change(scene))
        return True

    studio = SimpleNamespace(window=SimpleNamespace(hd2d_world=_Terrace()), _edit=edit,
                             _entity=lambda entity_id: entity, _sprites_by_id=lambda: {})
    view: Any = SimpleNamespace(studio=studio, ray=lambda x, y: (x / 32.0, "direction"),
                                _feet_below_centre=lambda definition=None: 0.0)
    for name in ("_floor_under_feet", "_dropped_height", "release"):
        setattr(view, name, MethodType(getattr(Hd2dView, name), view))
    view.river = SimpleNamespace(gesture=None)
    view.brush = SimpleNamespace(stroke=None)
    up = float(entity.get("elevation", 0.0))
    view.drag = {"kind": "entity", "id": entity["id"], "moved": True, "to": (to_px, 160.0), "up": up,
                 "height": view._dropped_height({"id": entity["id"], "up": up}, mouse_m * 32.0, 5.0, to_px, 160.0)}
    view.release()
    return [("edit", e) for e in edits]


def test_an_object_dropped_on_the_terrace_stands_on_it() -> None:
    crate = {"id": "c", "name": "Crate", "x": 160.0, "y": 160.0}
    [(_, after)] = _drag(crate, 12.0, 384.0)
    moved = after["entities"][0]
    assert (moved["x"], moved["elevation"]) == (384.0, 64.0)


def test_an_object_brought_down_from_the_terrace_loses_its_height_and_one_raised_on_purpose_keeps_its_distance() -> None:
    down = {"id": "c", "name": "Crate", "x": 384.0, "y": 160.0, "elevation": 64.0}
    [(_, after)] = _drag(down, 5.0, 160.0)
    assert "elevation" not in after["entities"][0] or after["entities"][0]["elevation"] == 0
    hovering = {"id": "h", "name": "Lamp", "x": 160.0, "y": 160.0, "elevation": 48.0}  # 1.5 m above the ground
    [(_, after)] = _drag(hovering, 12.0, 384.0)
    assert after["entities"][0]["elevation"] == 112.0  # 2 m terrace + the same 1.5 m
