"""The sample rooms' hint meant for a second visit: not shown on the first (the room's "hint" listener stands before its
"visit" one, so the visit's flag isn't there yet when the hint asks), shown on the second, once."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from engine.behaviours.set_game_state_on_event import SetGameStateOnEvent
from engine.events import MeshEventBus

pytestmark = [pytest.mark.fast]

SCENES = Path(__file__).resolve().parents[1] / "packs" / "core_regions" / "scenes"
ROOMS = sorted(path for path in SCENES.glob("Act*.json") if "ReentryHintStateSync" in path.read_text(encoding="utf-8"))


def _play(path: Path) -> list[list[str]]:
    """Enter the room's probe zone three times with the room's own listeners (in the file's order): the toasts of each."""
    entities = json.loads(path.read_text(encoding="utf-8"))["entities"]
    flags: dict[str, bool] = {}
    toasts: list[str] = []
    window: Any = SimpleNamespace(
        event_bus=MeshEventBus(), get_flag=lambda name, default=False: flags.get(name, default),
        set_flag=lambda name, value=True: flags.__setitem__(name, bool(value)), inc_counter=lambda *a, **k: None,
        player_hud=SimpleNamespace(enqueue_toast=lambda text, seconds=0.0: toasts.append(text)))
    zone = ""
    for entity in entities:
        config = (entity.get("behaviour_config") or {}).get("SetGameStateOnEvent")
        if config and "ReentryProbeZone" in str(config.get("payload_value")):
            zone = str(config["payload_value"])
            SetGameStateOnEvent(SimpleNamespace(mesh_name=entity.get("name"), mesh_entity_data={}), window, **config)
    assert zone
    seen = []
    for _ in range(3):
        before = len(toasts)
        window.event_bus.emit("entered_zone", zone=zone)
        seen.append(toasts[before:])
    return seen


@pytest.mark.parametrize("room", ROOMS, ids=[p.stem for p in ROOMS])
def test_the_second_visits_hint_is_not_shown_on_the_first(room: Path) -> None:
    first, second, third = _play(room)
    assert first == [] and len(second) == 1 and third == []
