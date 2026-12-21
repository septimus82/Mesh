"""A solid player is never an obstacle (T3d D2-F1, owner decision D1: the player is ``is_player_payload``).

The door-arrival clearance check (``project_ops._clear_for``) and the route editor's grid (``route_check._grid``)
skip the player whichever canonical way it is marked; a solid non-player still blocks in both.
"""

from __future__ import annotations

from typing import Any

import pytest

from engine import project_ops as ops
from engine.route_check import _grid, _tile

pytestmark = pytest.mark.fast

X, Y = 80.0, 80.0  # the centre of tile (2, 2) counted from the bottom of a 6 x 6 map
PLAYERS: dict[str, dict[str, Any]] = {
    "tag player": {"tag": "player"},
    "tag Player": {"tag": "Player"},
    "tags [player]": {"tags": ["player"]},
    "prefab_id player": {"prefab_id": "player"},
    "PlayerController": {"behaviours": ["PlayerController"]},
}
NOT_PLAYERS: dict[str, dict[str, Any]] = {"tag npc": {"tag": "npc"}, "untagged": {}}


def _room(marking: dict[str, Any]) -> dict[str, Any]:
    scene, _path, _doc = ops.add_map({"name": "R", "entities": []}, "packs/x/scenes/r.json", width=6, height=6)
    scene["entities"] = [{"id": "who", "x": X, "y": Y, "solid": True, **marking}]
    return scene


def _blocks(scene: dict[str, Any]) -> tuple[bool, bool]:
    """(blocks the door-arrival spot, blocks the route editor's tile) where the solid object stands."""
    arrival = not ops._clear_for(scene, (32.0, 32.0, 0.0, 0.0), X, Y, None)
    grid = _grid(scene)
    assert grid is not None
    return arrival, grid.to_index(_tile(grid, X, Y)) in grid.blocked


@pytest.mark.parametrize("variant", sorted(PLAYERS))
def test_a_solid_player_is_no_obstacle(variant: str) -> None:
    assert _blocks(_room(PLAYERS[variant])) == (False, False), variant


@pytest.mark.parametrize("variant", sorted(NOT_PLAYERS))
def test_a_solid_non_player_still_blocks(variant: str) -> None:
    assert _blocks(_room(NOT_PLAYERS[variant])) == (True, True), variant


@pytest.mark.parametrize("variant", sorted(NOT_PLAYERS))
def test_a_non_solid_object_is_never_an_obstacle(variant: str) -> None:
    """REVIEW_983 P3-1 (N4, N5): both checks ask ``solid`` first; an object that isn't solid blocks neither."""
    scene = _room(NOT_PLAYERS[variant])
    scene["entities"][0]["solid"] = False
    assert _blocks(scene) == (False, False), variant
