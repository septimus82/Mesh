"""Mesh Studio's patrol-route editor in a hidden window, worked through the window's own input events (T3d PR-5's
probe, REVIEW_978 P3-3): Edit route, three clicks add three points, a drag moves point 1, Delete removes it, Esc ends
the route. The edit trace has no route entries, so this is the real-window check for route changes; the editor's
fast tests are tests/test_studio_routes_unit.py. Set MESH_GL_SMOKE=1."""

from __future__ import annotations

import copy
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from engine import optional_arcade

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
    pytest.mark.filterwarnings("ignore::DeprecationWarning"), pytest.mark.filterwarnings("ignore::UserWarning"),
]
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tooling"))

# step -> (panel, selected point, saved points (world px), the message); T3d PR-5's probe, the same at its base and head
STEPS = [
    ("edit route", "route", None, [], "Click the map to add points in walking order. Drag a point to move it; click one "
                                      "and press Delete to remove it."),
    ("click 1", "route", 0, [[528.0, 816.0]], "Point 1 added."),
    ("click 2", "route", 1, [[528.0, 816.0], [688.0, 816.0]], "Point 2 added."),
    ("click 3", "route", 2, [[528.0, 816.0], [688.0, 816.0], [784.0, 592.0]], "Point 3 added."),
    ("drag point 1", "route", 0, [[720.0, 944.0], [688.0, 816.0], [784.0, 592.0]], "Point 1 moved."),
    ("delete", "route", None, [[688.0, 816.0], [784.0, 592.0]], "Point 1 removed."),
    ("esc", "inspect", None, [], "Route done."),
]


def test_a_route_is_drawn_and_edited_with_the_mouse_and_keys(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import r1_river_study as r1
    from hd2d_studio_demo import StudioDriver
    from pyglet.media import get_audio_driver

    monkeypatch.setenv("MESH_STUDIO_NO_AI_BRIDGE", "1")
    d = StudioDriver(r1.make_project(tmp_path, "routes", rivers=False))
    try:
        assert d.window.visible is False, "a hidden window"
        assert type(get_audio_driver()).__name__ == "SilentDriver", "no sound (tests/conftest.py)"
        s, ed = d.studio, d.studio.routes
        seen: list[tuple[Any, ...]] = []

        def step(name: str) -> None:
            d.advance(2)  # (the panel built and the route drawn)
            assert ed.route_drag is None, name
            seen.append((name, s.panel, ed.route_sel, ed.dump()["points"], s.message))

        def add_guard(scene: dict[str, Any]) -> dict[str, Any]:
            scene = copy.deepcopy(scene)
            scene.setdefault("entities", []).append(
                {"id": "guard", "name": "Guard", "x": 640.0, "y": 768.0, "behaviours": ["Patrol"],
                 "behaviour_config": {"Patrol": {"patrol_points": []}}})
            return scene

        assert s._edit(add_guard, "guard added")
        ed.edit_route("guard", "Patrol", "patrol_points")
        step("edit route")
        labels = {w.text for w in s.ui.walk_widgets() if getattr(w, "text", None)}
        assert {"Done", "Clear route", "Remove point", "0 point(s)"} <= labels
        for i, (x, y) in enumerate([(500, 400), (620, 400), (700, 300)]):
            d.click(x, y)
            step(f"click {i + 1}")
        start = tuple(ed.dump()["screen"][0])
        d.drag(start, (start[0] + 90, start[1] + 60))
        step("drag point 1")
        d.key(d.arcade.key.DELETE)
        step("delete")
        d.key(d.arcade.key.ESCAPE)
        assert ed.route is None
        step("esc")
        assert seen == [tuple(row) for row in STEPS]
    finally:
        d.close()
