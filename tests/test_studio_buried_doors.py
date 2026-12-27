"""G4-5: Studio said "Careful: Door to ... can't stand there now" of a good door on a deck or in a hollow: it asked whether a
body as wide as the door's picture fits (a railing beside it said no). A doorway is an area on its floor: it asks the floor."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from engine.studio_hd2d import Hd2dView

pytestmark = pytest.mark.fast


class _Deck:
    """A floor 2 m up with a railing: a body wider than a hand's breadth doesn't fit, a point does."""

    def stand(self, x: float, y: float, z: float, half_w: float, half_h: float) -> tuple[float, str] | None:
        return (2.0, "deck") if abs(z - 2.0) < 0.5 and half_w < 0.1 else None


def _sprite(data: dict[str, Any]) -> SimpleNamespace:
    return SimpleNamespace(center_x=640.0, center_y=720.0, width=64.0, height=64.0, mesh_entity_data=data, mesh_name=data["name"])


def _buried(*sprites: SimpleNamespace) -> set[str]:
    view: Any = SimpleNamespace(studio=SimpleNamespace(window=SimpleNamespace(hd2d_world=_Deck())),
                                renderer=SimpleNamespace(_sprites=lambda: list(sprites)))
    return Hd2dView.buried(view)


def test_a_door_on_a_deck_is_not_called_buried_but_a_person_who_does_not_fit_is() -> None:
    door = _sprite({"id": "d", "name": "Door to Attic", "tag": "door", "elevation": 64.0, "behaviours": ["SceneTransition"]})
    person = _sprite({"id": "p", "name": "Elder", "tag": "npc", "elevation": 64.0})
    assert _buried(door) == set()
    assert _buried(door, person) == {"Elder"}


def test_a_door_with_no_floor_under_it_is_still_called_buried() -> None:
    door = _sprite({"id": "d", "name": "Door to Attic", "tag": "door", "elevation": 320.0, "behaviours": ["SceneTransition"]})
    assert _buried(door) == {"Door to Attic"}
