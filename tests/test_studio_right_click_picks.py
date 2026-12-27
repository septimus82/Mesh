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


def test_an_object_with_no_picture_is_reached_by_right_and_left_click_at_the_floor_point_under_the_mouse(tmp_path: Any) -> None:
    """A trigger zone and an arrival spot are not drawn in 3D: with nothing drawn under the mouse, they are found at the floor
    point there (right-click and left click alike); one that is drawn is found where it is drawn."""
    from types import MethodType

    from tests.test_studio_drag_floors import M, Rig, person

    zone = {"id": "zone", "name": "Zone", "x": 5.0 * M, "y": 12.0 * M, "behaviours": ["TriggerZone"]}
    spot = {"id": "spot", "name": "Arrival", "x": 9.5 * M, "y": 12.0 * M, "elevation": 64.0, "tag": "spawn_point"}
    r = Rig(tmp_path, [zone, spot, person("p", 20.0, 6.0)])
    view, studio = r.view, r.studio
    studio._bounds = lambda entity, sprite: (float(entity["x"]), float(entity["y"]), 64.0, 64.0)
    studio._entity_at = MethodType(Studio._entity_at, studio)
    view.picker = SimpleNamespace(pick_all=lambda *a: [])
    view.renderer = SimpleNamespace(_sprites=lambda: [SimpleNamespace(mesh_entity_data={"id": "p"})], models={})
    view.structures = lambda: []
    view._markers_hit = lambda origin, direction: []
    view._water_at = lambda origin, direction: None
    view.select_structure = lambda sid: None
    for name in ("_under", "ids_under"):
        setattr(view, name, MethodType(getattr(Hd2dView, name), view))
    assert view.ids_under(*r.screen(5.0, 12.0, 0.0)) == ["zone"]
    assert view.ids_under(*r.screen(9.5, 12.0, 2.0)) == ["spot"]
    assert view.ids_under(*r.screen(12.0, 5.0, 0.0)) == []
    assert "Delete" in _menu(view.ids_under(*r.screen(5.0, 12.0, 0.0)), behind=None)
    view._grab_entity = lambda entity_id, z, x, y: setattr(studio, "selected", entity_id)
    assert view.press(*r.screen(5.0, 12.0, 0.0)) and studio.selected == "zone"
