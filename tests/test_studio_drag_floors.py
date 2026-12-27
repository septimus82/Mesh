"""G4-6: in an HD-2D room, dragging an object that stands on a floor onto another floor (a terrace, a bridge deck, the ground
below one) puts its feet on the floor they point at, at that floor's height; on one floor only x and y change. Worked
through the view's own mouse down, move and up with a real camera, the crossing's real collision world and a real project
(one undo step per drag). What is not on a floor (water, a lamp in the air, an object sunk into the ground) keeps its
height, as it always did."""

from __future__ import annotations

import copy
import shutil
from pathlib import Path
from types import MethodType, SimpleNamespace
from typing import Any

import pytest

from engine import project_ops as ops
from engine.hd2d.camera import Camera
from engine.project_scaffold import create_project
from engine.studio_hd2d import Hd2dView
from engine.studio_project import Project

pytestmark = pytest.mark.fast

M = 32.0
CROSSING = Path(__file__).resolve().parents[1] / "tooling" / "hd2d_assets" / "stone_crossing.glb"  # at (16, 12) m: platforms 2 m up
HEAD = 1.3  # m: where on a person's body the mouse takes hold


def person(name: str, x: float, y: float, elevation: float = 0.0) -> dict[str, Any]:
    out: dict[str, Any] = {"id": name, "name": name, "x": x * M, "y": y * M}
    if elevation:
        out["elevation"] = elevation
    return out


class Rig:
    """A Studio's 3D view reduced to what a drag touches: the real press, drag_to and release, the real project and edit."""

    def __init__(self, tmp: Path, entities: list[dict[str, Any]]) -> None:
        root = tmp / "game"
        create_project(root, "Game", template_id="blank")
        import json

        self.project = Project(root, json.loads((root / "config.json").read_text(encoding="utf-8"))["world_file"])
        (root / "assets" / "models").mkdir(parents=True, exist_ok=True)
        shutil.copy2(CROSSING, root / "assets" / "models" / "stone_crossing.glb")
        hd2d = {"ground": {"from": [0, 0], "to": [1024, 768]},
                "structures": [{"id": "crossing", "model": "assets/models/stone_crossing.glb", "x": 512.0, "y": 384.0}]}

        def make(scene: dict[str, Any]) -> dict[str, Any]:
            scene = copy.deepcopy(scene)
            scene.setdefault("settings", {})["hd2d"] = hd2d
            scene["entities"] = [e for e in scene.get("entities", []) if e.get("tag") == "player"] + copy.deepcopy(entities)
            return scene

        self.project.edit_scene(make)
        self.root, self.said = root, []
        with ops.in_project(root):
            self.world = ops._hd2d_world(self.project.scene())
        assert self.world is not None
        studio: Any = SimpleNamespace(window=SimpleNamespace(hd2d_world=self.world), project=self.project, selected=None,
                                      _sprites_by_id=lambda: {}, _say=lambda text, ok=True: self.said.append(text),
                                      _image=lambda path: None)
        studio.select = lambda entity_id: setattr(studio, "selected", entity_id)
        studio._entity = lambda entity_id: next((e for e in ops.entities(self.project.scene()) if e["id"] == entity_id), None)

        def edit(change: Any, ok: str = "") -> bool:
            with ops.in_project(root):
                self.project.edit_scene(change)
            return True

        studio._edit = edit
        camera = Camera(35.0, 30.0, 22.0, False)
        camera.target = (16.0, 12.0, 0.0)
        view: Any = SimpleNamespace(studio=studio, camera=camera, renderer=object(), placing=None, structure=None, drag=None,
                                    brush=SimpleNamespace(sculpt=None, stroke=None), river=SimpleNamespace(on=False, gesture=None),
                                    timings={"pick_ms": []}, _rect=lambda: (0.0, 1280.0, 0.0, 720.0))
        for name in ("press", "drag_to", "release", "ray", "ground_px", "_grab", "_grab_entity", "_rests_on_floor",
                     "_new_floor", "_feet_below_centre", "_say_under"):
            setattr(view, name, MethodType(getattr(Hd2dView, name), view))
        self.view, self.studio = view, studio
        self.grabbed: list[str] = []

    def screen(self, x: float, y: float, z: float) -> tuple[float, float]:
        """Where a world point (m) is on the window."""
        vp = self.view.camera.view_projection(1280.0 / 720.0)
        c = [sum(vp[r][k] * ((x, y, z)[k] if k < 3 else 1.0) for k in range(4)) for r in range(4)]
        return (c[0] / c[3] * 0.5 + 0.5) * 1280.0, (c[1] / c[3] * 0.5 + 0.5) * 720.0

    def entity(self, entity_id: str) -> dict[str, Any]:
        found = self.studio._entity(entity_id)
        assert found is not None
        return found

    def drag(self, entity_id: str, to: tuple[float, float, float], steps: int = 6, grab: float = HEAD) -> None:
        """Take the object ``grab`` m up its body and move it until its feet should be at ``to`` (m), as the mouse would."""
        e = self.entity(entity_id)
        fx, fy, fz = e["x"] / M, e["y"] / M, e.get("elevation", 0.0) / M
        start = self.screen(fx, fy, fz + grab)
        feet = self.screen(fx, fy, fz)
        goal = self.screen(*to)
        end = (goal[0] + start[0] - feet[0], goal[1] + start[1] - feet[1])  # (the mouse keeps its hold on the body)
        plane = fz
        self.view._under = lambda x, y: [("entity", entity_id, plane)]
        assert self.view.press(*start)
        for i in range(1, steps + 1):
            self.view.drag_to(start[0] + (end[0] - start[0]) * i / steps, start[1] + (end[1] - start[1]) * i / steps)
        self.view.release()

    def at(self, entity_id: str) -> tuple[float, float, float]:
        e = self.entity(entity_id)
        return e["x"] / M, e["y"] / M, e.get("elevation", 0.0) / M


@pytest.fixture
def rig(tmp_path: Path) -> Any:
    def make(*entities: dict[str, Any]) -> Rig:
        return Rig(tmp_path, list(entities))

    return make


def test_a_person_taken_by_the_head_stays_on_the_bridge(rig: Any) -> None:
    r = rig(person("a", 16.0, 12.0, 64.0))
    for to in ((17.0, 12.0), (16.0, 12.5), (15.0, 12.0)):
        r.drag("a", (*to, 2.0))
        x, y, z = r.at("a")
        assert z == 2.0 and (abs(x - to[0]) <= 0.5 and abs(y - to[1]) <= 0.5), (to, (x, y, z))


def test_a_person_dragged_from_the_ground_onto_the_terrace_or_the_deck_stands_on_it(rig: Any) -> None:
    r = rig(person("a", 5.0, 12.0), person("b", 16.0, 8.0))
    r.drag("a", (9.5, 12.0, 2.0))
    x, y, z = r.at("a")
    assert z == 2.0 and abs(x - 9.5) <= 0.5 and abs(y - 12.0) <= 0.5, (x, y, z)
    r.drag("b", (16.0, 11.6, 2.0))
    x, y, z = r.at("b")
    assert z == 2.0 and abs(x - 16.0) <= 0.5 and abs(y - 11.6) <= 1.5, (x, y, z)


def test_a_person_brought_down_from_the_terrace_and_the_deck_stands_on_the_ground(rig: Any) -> None:
    r = rig(person("a", 9.5, 12.0, 64.0), person("b", 16.0, 12.0, 64.0))
    r.drag("a", (5.0, 12.0, 0.0))
    x, y, z = r.at("a")
    assert z == 0.0 and abs(x - 5.0) <= 0.5 and abs(y - 12.0) <= 0.5, (x, y, z)
    r.drag("b", (16.0, 8.0, 0.0))
    x, y, z = r.at("b")
    assert z == 0.0 and abs(x - 16.0) <= 0.5 and abs(y - 8.0) <= 1.5, (x, y, z)


def test_what_is_not_standing_on_a_floor_keeps_its_height(rig: Any) -> None:
    pond = {**person("pond", 4.0, 5.0), "behaviours": ["WaterSurface"]}
    r = rig(pond, person("buried", 5.0, 5.0, -10.0), person("lamp", 6.0, 5.0, 48.0), person("hover", 7.0, 5.0, 6.0))
    for name, to in (("pond", (9.5, 12.0)), ("buried", (9.5, 12.0)), ("lamp", (9.5, 12.0)), ("hover", (9.5, 12.0))):
        before = r.at(name)[2]
        r.drag(name, (*to, 0.0))
        assert r.at(name)[2] == before, name
        assert r.at(name)[0] > 8.0, f"{name} did move"


def test_a_one_pixel_drag_changes_nothing_and_a_drag_is_one_undo_step(rig: Any) -> None:
    r = rig(person("a", 5.0, 12.0), person("b", 16.0, 8.0))
    before = copy.deepcopy(r.project.scene())
    e = r.entity("a")
    start = r.screen(e["x"] / M, e["y"] / M, HEAD)
    r.view._under = lambda x, y: [("entity", "a", 0.0)]
    r.view.press(*start)
    r.view.drag_to(start[0] + 1.0, start[1])
    r.view.release()
    assert r.project.scene() == before, "no edit"
    r.drag("a", (9.5, 12.0, 2.0))
    r.drag("b", (5.0, 8.0, 0.0))
    after = copy.deepcopy(r.project.scene())
    assert after != before and r.at("a")[2] == 2.0
    r.project.undo()
    assert r.at("b") == (16.0, 8.0, 0.0) and r.at("a")[2] == 2.0  # (the last drag only)
    r.project.undo()
    assert r.project.scene() == before
    r.project.redo()
    r.project.redo()
    assert r.project.scene() == after
