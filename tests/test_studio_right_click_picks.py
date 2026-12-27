"""G4-2: in an HD-2D room a right-click opens the menu of what a left click picks. It used the point on the plane at height 0
(beside the mouse, behind a terrace), so it offered Delete for an object hidden there, and a person on the terrace got the
ground's Paste and Add door instead of their own menu."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from engine.studio import Studio
from engine.studio_hd2d import Hd2dView

pytestmark = pytest.mark.fast

ENTITIES = {"zone": {"id": "zone", "name": "Zone"}, "hidden": {"id": "hidden", "name": "Hidden crate"}, "elder": {"id": "elder", "name": "Elder", "tag": "npc"}}


def _menu(under: list[str], behind: str | None, selected: str | None = None) -> list[str]:
    studio: Any = SimpleNamespace(
        hd2d=SimpleNamespace(active=True, ids_under=lambda x, y: under, newly_buried=[]), selected=selected, menu=None,
        clipboard=None, prefabs=[], place_prefab=None, _entity_at=lambda wx, wy: behind, _entity=lambda i: ENTITIES.get(i or ""),
        _spot_at=lambda x, y, entity=None: ((1.0, 1.0), None), _rebuild=lambda: None, _cell_under=lambda x, y: None,
        _in_map=lambda x, y: True, mouse=(0.0, 0.0), project=SimpleNamespace(rooms=lambda: []))
    studio.select = lambda entity_id: setattr(studio, "selected", entity_id)
    for name in ("_place_here", "_open_new_room", "_open_picker", "_focus", "_edit_what_they_say", "copy_selected", "delete_selected"):
        setattr(studio, name, lambda *a: None)
    Studio._open_menu(studio, 10.0, 10.0, 99.0, 99.0)
    return [label for label, _act in studio.menu[2]]


def test_a_person_on_the_terrace_gets_their_own_menu_not_the_grounds() -> None:
    labels = _menu(["elder"], behind=None)
    assert "Delete" in labels and "Rename" in labels and "Add door to..." not in labels


def test_an_object_hidden_behind_the_terrace_is_not_offered_when_the_click_is_on_the_ground() -> None:
    assert "Delete" not in _menu([], behind="hidden")


def test_a_selected_object_among_those_here_keeps_the_menu_and_the_front_one_is_the_default() -> None:
    assert _menu(["elder", "hidden"], behind=None, selected="hidden")[0] == "Rename"
    labels = _menu(["elder", "hidden"], behind="hidden")
    assert "Edit what they say" in labels  # the front one (the elder), not the hidden crate



class _Rig:
    """The 3D view reduced to what picking touches: the real ``_under`` and ``press`` with a real camera, the stone crossing's
    real collision world (platforms 2 m up at (16, 12) m) and a real project; ``covered``: what the picker reports first."""

    def __init__(self, tmp: Any, entities: list[dict[str, Any]]) -> None:
        import copy
        import json
        import shutil
        from pathlib import Path
        from types import MethodType

        from engine import project_ops as ops
        from engine.hd2d.camera import Camera
        from engine.project_scaffold import create_project
        from engine.studio_project import Project

        root = Path(tmp) / "game"
        create_project(root, "Game", template_id="blank")
        self.project = Project(root, json.loads((root / "config.json").read_text(encoding="utf-8"))["world_file"])
        (root / "assets" / "models").mkdir(parents=True, exist_ok=True)
        shutil.copy2(Path(__file__).resolve().parents[1] / "tooling" / "hd2d_assets" / "stone_crossing.glb",
                     root / "assets" / "models" / "stone_crossing.glb")
        hd2d = {"ground": {"from": [0, 0], "to": [1024, 768]},
                "structures": [{"id": "crossing", "model": "assets/models/stone_crossing.glb", "x": 512.0, "y": 384.0}]}

        def make(scene: dict[str, Any]) -> dict[str, Any]:
            scene = copy.deepcopy(scene)
            scene.setdefault("settings", {})["hd2d"] = hd2d
            scene["entities"] = [e for e in scene.get("entities", []) if e.get("tag") == "player"] + copy.deepcopy(entities)
            return scene

        self.project.edit_scene(make)
        with ops.in_project(root):
            world = ops._hd2d_world(self.project.scene())
        self.covered: list[Any] = []
        studio: Any = SimpleNamespace(window=SimpleNamespace(hd2d_world=world), project=self.project, selected=None,
                                      _sprites_by_id=lambda: {}, _bounds=lambda entity, sprite: (
                                          float(entity["x"]), float(entity["y"]), 64.0, 64.0))
        studio.select = lambda entity_id: setattr(studio, "selected", entity_id)
        studio._entity = lambda entity_id: next((e for e in ops.entities(self.project.scene()) if e["id"] == entity_id), None)
        studio._entity_at = MethodType(Studio._entity_at, studio)
        camera = Camera(35.0, 30.0, 22.0, False)
        camera.target = (16.0, 12.0, 0.0)
        view: Any = SimpleNamespace(
            studio=studio, camera=camera, renderer=SimpleNamespace(_sprites=lambda: [SimpleNamespace(mesh_entity_data={"id": "p"})],
                                                                    models={}), placing=None, structure=None, drag=None,
            brush=SimpleNamespace(sculpt=None), river=SimpleNamespace(on=False), timings={"pick_ms": []},
            picker=SimpleNamespace(pick_all=lambda *a: list(self.covered)), structures=lambda: [], _markers_hit=lambda o, d: [],
            _water_at=lambda o, d: None, find=lambda sid: SimpleNamespace(elevation=0.0), _rect=lambda: (0.0, 1280.0, 0.0, 720.0),
            select_structure=lambda sid: None, _say_under=lambda *a: None,
            _grab_entity=lambda entity_id, z, x, y: setattr(studio, "selected", entity_id))
        for name in ("_under", "ids_under", "press", "ray", "ground_px", "_grab"):
            setattr(view, name, MethodType(getattr(Hd2dView, name), view))
        self.view, self.studio = view, studio

    def screen(self, x: float, y: float, z: float) -> tuple[float, float]:
        vp = self.view.camera.view_projection(1280.0 / 720.0)
        c = [sum(vp[r][k] * ((x, y, z)[k] if k < 3 else 1.0) for k in range(4)) for r in range(4)]
        return (c[0] / c[3] * 0.5 + 0.5) * 1280.0, (c[1] / c[3] * 0.5 + 0.5) * 720.0


def _hit(kind: str, target: str) -> SimpleNamespace:
    return SimpleNamespace(kind=kind, target=target, distance=1.0)


def test_objects_without_a_picture_are_reached_on_bare_ground_and_under_a_structure(tmp_path: Any) -> None:
    """A trigger zone, an arrival spot and a light are not drawn in 3D. The right-click menu finds them at the floor point under
    the mouse on bare ground and also when the first thing there is a structure (a path, a terrace, a deck, a roof); what
    is drawn is skipped. A left click does so only on bare ground, and a structure first stays first."""
    zone = {"id": "zone", "name": "Zone", "x": 5.0 * 32, "y": 12.0 * 32, "behaviours": ["TriggerZone"]}
    spot = {"id": "spot", "name": "Arrival", "x": 9.5 * 32, "y": 12.0 * 32, "elevation": 64.0, "tag": "spawn_point"}
    lamp = {"id": "lamp", "name": "Lamp", "x": 16.0 * 32, "y": 12.0 * 32, "elevation": 64.0}
    r = _Rig(tmp_path, [zone, spot, lamp, {"id": "p", "name": "P", "x": 20.0 * 32, "y": 6.0 * 32}])
    view = r.view
    assert view.ids_under(*r.screen(5.0, 12.0, 0.0)) == ["zone"]  # bare ground
    assert view.ids_under(*r.screen(12.0, 5.0, 0.0)) == []
    assert "Delete" in _menu(view.ids_under(*r.screen(5.0, 12.0, 0.0)), behind=None)
    r.covered = [_hit("structure", "crossing")]  # a terrace or a deck is under the mouse first
    assert view.ids_under(*r.screen(9.5, 12.0, 2.0)) == ["spot", "crossing"]
    assert view.ids_under(*r.screen(16.0, 12.0, 2.0)) == ["lamp", "crossing"]
    assert view.ids_under(*r.screen(12.0, 5.0, 0.0)) == ["crossing"], "the structure's own menu: nothing lies on it"
    assert [c[1] for c in view._under(*r.screen(9.5, 12.0, 2.0))] == ["crossing"], "a left click on a structure: as before"
    view._markers_hit = lambda origin, direction: [(5.0, "lamp", 2.0, True)]  # (found by its marker already: not listed twice)
    assert view.ids_under(*r.screen(16.0, 12.0, 2.0)) == ["crossing", "lamp"]
    view._markers_hit = lambda origin, direction: []
    r.covered = []
    assert view.press(*r.screen(5.0, 12.0, 0.0)) and r.studio.selected == "zone"
