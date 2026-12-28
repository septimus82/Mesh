"""The sample fight room and episodes 4 and 6 give their player Combat and Health (a player without them can't beat the
sentries, so those rooms couldn't be finished); the shared player prefab, and so every other room, is unchanged."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytestmark = [pytest.mark.fast]

REPO = Path(__file__).resolve().parents[1]
ROOMS = ("combat_vignette_01", "episode_04_ep04", "episode_06_ep06")


@pytest.mark.parametrize("room", ROOMS)
def test_the_player_of_a_sample_fight_room_can_fight(room: str) -> None:
    entities = json.loads((REPO / "scenes" / f"{room}.json").read_text(encoding="utf-8"))["entities"]
    (player,) = [e for e in entities if e.get("prefab_id") == "player"]
    assert {"PlayerController", "Health", "Combat", "CameraFollow"} <= set(player["behaviours"])
    assert player["behaviour_config"]["Health"]["max_hp"] > 0
    assert player["behaviour_config"]["Combat"]["target_tag"] == "enemy"


def test_the_shared_player_prefab_stays_as_it_was() -> None:
    prefabs = json.loads((REPO / "assets" / "prefabs.json").read_text(encoding="utf-8"))
    (player,) = [p for p in prefabs if p["id"] == "player"]
    assert player["entity"]["behaviours"] == ["PlayerController", "CameraFollow"]
