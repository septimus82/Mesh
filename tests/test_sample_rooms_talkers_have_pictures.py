"""A shipped room's people and things that talk or trade have a picture (or a hidden one the map draws): without either
there is nothing to reach with E."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine.prefabs import PrefabManager, with_prefab

pytestmark = [pytest.mark.fast]

REPO = Path(__file__).resolve().parents[1]
TALKERS = {"Dialogue", "Vendor", "Interactable", "QuestGiver"}


def test_every_talker_in_a_shipped_room_can_be_reached(monkeypatch: pytest.MonkeyPatch) -> None:
    import engine.prefabs as engine_prefabs

    manager = PrefabManager()
    manager.load()
    monkeypatch.setattr(engine_prefabs, "_instance", manager)
    lonely = []
    for path in sorted([*REPO.glob("scenes/*.json"), *REPO.glob("packs/*/scenes/**/*.json")]):
        room = json.loads(path.read_text(encoding="utf-8"))
        for raw in room.get("entities", []) if isinstance(room, dict) else []:
            thing = with_prefab(raw)
            names = {b if isinstance(b, str) else b.get("type") for b in thing.get("behaviours") or []}
            if names & TALKERS and not (thing.get("sprite") or thing.get("picture_hidden")):
                lonely.append(f"{path.relative_to(REPO)}: {thing.get('name')}")
    assert lonely == []
