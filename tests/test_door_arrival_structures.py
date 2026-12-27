"""G4-1: the usual arrival rule (``project_ops._arrival_spot``) took a spot inside a building for a free one in an HD-2D
room, because it asked only the room's tile walls and solid objects, not its structures. A spot now counts only where
the player can stand and walk away from it, by the room's own collision world, built without a window. 2D rooms and rooms
whose spot was good keep exactly the spot they had."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest

from engine import project_ops as ops

pytestmark = pytest.mark.fast

COTTAGE = Path(__file__).resolve().parents[1] / "tooling" / "hd2d_assets" / "cottage.glb"
# The cottage (a 5 x 4 m house) stands at (10, 10) m: its north wall is y 11.8 to 12 m, its south wall y 8 to 8.2 m.
HOUSE = (10.0 * 32, 10.0 * 32)


@pytest.fixture
def room(tmp_path: Path) -> Any:
    (tmp_path / "assets/models").mkdir(parents=True)
    shutil.copy2(COTTAGE, tmp_path / "assets/models/cottage.glb")
    scene = {"name": "R", "schema_version": 1, "version": 1, "entities": [],
             "settings": {"hd2d": {"ground": {"from": [0, 0], "to": [640, 640]},
                                   "structures": [{"id": "c", "model": "assets/models/cottage.glb", "x": HOUSE[0], "y": HOUSE[1]}]}}}
    scene, _path, _skeleton = ops.add_map(scene, "scenes/r.json", width=20, height=20, ground=ops.STARTER_GRASS)
    with ops.in_project(tmp_path):
        yield scene


def test_a_door_north_of_a_building_does_not_bring_the_player_back_into_its_wall(room: Any) -> None:
    door = (8.0 * 32, 15.0 * 32)  # 3 m below it is the house's north wall
    assert ops._arrival_spot(room, *door) == (8.0 * 32, 18.0 * 32), "the next free side"


def test_a_door_whose_spot_is_free_keeps_it(room: Any) -> None:
    assert ops._arrival_spot(room, 16.0 * 32, 15.0 * 32) == (16.0 * 32, 12.0 * 32)  # below, beside the house
    flat = {k: v for k, v in room.items() if k != "settings"}
    with_house = ops._arrival_spot(room, 8.0 * 32, 15.0 * 32)
    assert ops._arrival_spot(flat, 8.0 * 32, 15.0 * 32) == (8.0 * 32, 12.0 * 32) != with_house, "a 2D room: as before"


def test_a_door_given_a_height_but_no_arrival_spot_arrives_on_that_floor(tmp_path: Path) -> None:
    """A script's door on the crossing's bridge deck (2 m up) with no ``arrival_a``: 3 m south is the ground below it, so the
    arrival is the first side that has the deck (as Studio's own door gets it)."""
    crossing = Path(__file__).resolve().parents[1] / "tooling" / "hd2d_assets" / "stone_crossing.glb"
    (tmp_path / "assets/models").mkdir(parents=True)
    shutil.copy2(crossing, tmp_path / "assets/models/stone_crossing.glb")
    scene = {"name": "R", "schema_version": 1, "version": 1, "entities": [], "settings": {"hd2d": {
        "ground": {"from": [0, 0], "to": [1024, 768]},
        "structures": [{"id": "x", "model": "assets/models/stone_crossing.glb", "x": 512.0, "y": 384.0}]}}}
    scene, _path, _skeleton = ops.add_map(scene, "scenes/r.json", width=32, height=24, ground=ops.STARTER_GRASS)
    other = {"name": "O", "schema_version": 1, "version": 1, "entities": []}
    with ops.in_project(tmp_path):
        near, _far = ops.link_rooms(scene, "r", "R", (512.0, 384.0), other, "o", "O", (64.0, 64.0), elevation_a=64.0)
        flat, _far = ops.link_rooms(scene, "r", "R", (512.0, 384.0), other, "o", "O", (64.0, 64.0))
    arrival = next(e for e in near["entities"] if e.get("tag") == "spawn_point")
    assert (arrival["x"], arrival["y"], arrival["elevation"]) == (608.0, 384.0, 64.0)
    ground = next(e for e in flat["entities"] if e.get("tag") == "spawn_point")
    assert (ground["x"], ground["y"]) == (512.0, 288.0) and "elevation" not in ground, "no height: as before"
