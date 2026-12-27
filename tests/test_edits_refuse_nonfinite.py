"""G4-4: an edit given NaN or infinity (a door's arrival spot, a place, a move) saved it, and a room with one is unreadable.
``_checked``, the one place every edit passes, refuses a number the room did not already have."""

from __future__ import annotations

import math
from typing import Any

import pytest

from engine import project_ops as ops

pytestmark = pytest.mark.fast

ROOM: dict[str, Any] = {"name": "R", "schema_version": 1, "version": 1, "entities": []}
BAD = [math.nan, math.inf, -math.inf]


@pytest.mark.parametrize("bad", BAD)
def test_every_place_a_door_or_object_is_given_refuses_a_number_that_is_not_finite(bad: float) -> None:
    room, crate = ops.place_blank(ROOM, "r", "Crate", 64.0, 64.0)
    other = {**ROOM, "entities": []}
    calls = [
        lambda: ops.link_rooms(room, "r", "R", (96.0, 96.0), other, "o", "O", (64.0, 64.0), arrival_a=(bad, 96.0)),
        lambda: ops.link_rooms(room, "r", "R", (bad, 96.0), other, "o", "O", (64.0, 64.0)),
        lambda: ops.link_rooms(room, "r", "R", (96.0, 96.0), other, "o", "O", (64.0, bad)),
        lambda: ops.place_prefab(room, "r", {"id": "p", "entity": {"name": "P"}}, bad, 32.0),
        lambda: ops.paste_entity(room, "r", {"name": "P", "x": 1, "y": 1}, 32.0, bad),
        lambda: ops.move_entity(room, crate, bad, 32.0),
    ]
    for call in calls:
        with pytest.raises(ops.OpError):
            call()


def test_a_room_that_already_holds_one_can_still_be_edited() -> None:
    damaged = {**ROOM, "entities": [{"id": "e", "name": "E", "x": math.nan, "y": 0.0}]}
    out = ops.rename_entity(damaged, "e", "Renamed")
    assert out["entities"][0]["name"] == "Renamed"
