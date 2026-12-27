"""The sample rooms' sentries are tagged ``enemy`` (what the player's attacks look for), whether a room names the prefab
or places it with its own values."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine.prefabs import PrefabManager, with_prefab

pytestmark = [pytest.mark.fast]

REPO = Path(__file__).resolve().parents[1]
SENTRIES = ("sentry_archer", "ep04_sentry", "ep04_sentry_hard", "ep06_fight_sentry", "ep06_puzzle_sentry")


@pytest.fixture(autouse=True)
def _shipped_prefabs(monkeypatch: pytest.MonkeyPatch) -> None:
    import engine.prefabs as engine_prefabs

    manager = PrefabManager()
    manager.load()
    monkeypatch.setattr(engine_prefabs, "_instance", manager)


@pytest.mark.parametrize("prefab_id", SENTRIES)
def test_a_sentry_prefab_makes_an_enemy(prefab_id: str) -> None:
    assert with_prefab({"prefab_id": prefab_id}).get("tag") == "enemy"


@pytest.mark.parametrize("room", ["combat_vignette_01", "episode_04_ep04", "episode_06_ep06"])
def test_every_sentry_a_sample_room_places_is_an_enemy(room: str) -> None:
    entities = json.loads((REPO / "scenes" / f"{room}.json").read_text(encoding="utf-8"))["entities"]
    sentries = [e for e in entities if e.get("prefab_id") in SENTRIES]
    assert sentries
    assert all(with_prefab(e).get("tag") == "enemy" for e in sentries)
