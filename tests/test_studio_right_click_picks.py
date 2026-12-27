"""G4-2: in an HD-2D room a right-click opens the menu of what a left click picks. It used the point on the plane at height 0
(beside the mouse, behind a terrace), so it offered Delete for an object hidden there, and a person on the terrace got the
ground's Paste and Add door instead of their own menu."""

from __future__ import annotations

from types import MethodType, SimpleNamespace
from typing import Any

import pytest

from engine.studio import Studio

pytestmark = pytest.mark.fast

ENTITIES = {"hidden": {"id": "hidden", "name": "Hidden crate"}, "elder": {"id": "elder", "name": "Elder", "tag": "npc"}}


def _menu(under: list[str], behind: str | None, selected: str | None = None) -> list[str]:
    studio: Any = SimpleNamespace(
        hd2d=SimpleNamespace(active=True, ids_under=lambda x, y: under, newly_buried=[]), selected=selected, menu=None,
        clipboard=None, prefabs=[], place_prefab=None, _entity_at=lambda wx, wy: behind, _entity=lambda i: ENTITIES.get(i or ""),
        _spot_at=lambda x, y, entity=None: ((1.0, 1.0), None), _rebuild=lambda: None, _cell_under=lambda x, y: None, _in_map=lambda x, y: True, mouse=(0.0, 0.0), project=SimpleNamespace(rooms=lambda: []))
    studio.select = lambda entity_id: setattr(studio, "selected", entity_id)
    studio._place_here = studio._open_new_room = studio._open_picker = studio._focus = studio._edit_what_they_say = studio.copy_selected = studio.delete_selected = lambda *a: None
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
