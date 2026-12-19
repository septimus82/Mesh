"""T3g-2 (P4-2): each ``campaignNN_complete`` event is announced by one thing, not two.

``campaign03_complete`` was emitted by a quest stage and, again, by episode 4's controller (campaigns 2 and 4 are
announced by their quest stage alone), so anything listening to it ran twice.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parents[1]
CAMPAIGN_DONE = re.compile(r"^campaign\d+_complete$")


def _emitters() -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    quests = json.loads((ROOT / "assets/data/quests.json").read_text(encoding="utf-8"))
    for quest in quests.get("quests", []):
        for stage in quest.get("stages", []):
            for entry in stage.get("emit_events_on_complete", []) or []:
                name = entry if isinstance(entry, str) else str((entry or {}).get("type", ""))
                if CAMPAIGN_DONE.match(name):
                    found.setdefault(name, []).append(f"quest {quest.get('id')}/{stage.get('id')}")
    for scene in sorted((ROOT / "scenes").glob("*.json")):
        for entity in json.loads(scene.read_text(encoding="utf-8")).get("entities", []):
            config = (entity.get("behaviour_config") or {}).get("ActionListRunner") or {}
            for action in config.get("actions", []) or []:
                name = str((action or {}).get("event_type", ""))
                if (action or {}).get("type") == "emit_event" and CAMPAIGN_DONE.match(name):
                    found.setdefault(name, []).append(f"{scene.name}:{entity.get('id')}")
    return found


def test_every_campaign_completion_event_has_one_announcer() -> None:
    emitters = _emitters()
    assert emitters, "no campaign completion events found: the scan is broken"
    assert {name: who for name, who in emitters.items() if len(who) != 1} == {}
