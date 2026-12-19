from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

from engine.event_emit import emit_gameplay_event


@dataclass
class _LegacyBusStub:
    calls: list[tuple[str, dict[str, Any]]]

    def emit(self, event_type: str, **payload: Any) -> dict[str, Any]:
        captured = dict(payload)
        self.calls.append((event_type, captured))
        return {"event_type": event_type, "payload": captured}


@pytest.mark.fast
def test_adapter_emits_on_the_event_bus() -> None:
    legacy_bus = _LegacyBusStub(calls=[])
    ctx = type("Ctx", (), {"event_bus": legacy_bus})()

    payload = {"zone": "hall_a"}
    emit_gameplay_event(
        ctx,
        "entered_zone",
        payload,
        source_entity_id="trigger_01",
        source_behaviour="MigrationContract",
    )

    assert legacy_bus.calls == [
        ("entered_zone", {"zone": "hall_a", "source_entity": "trigger_01", "source_behaviour": "MigrationContract"})
    ]


def test_adapter_does_not_mutate_payload_identity_or_keys() -> None:
    legacy_bus = _LegacyBusStub(calls=[])
    ctx = type("Ctx", (), {"event_bus": legacy_bus})()
    payload = {"nested": {"value": 1}, "items": [1, 2, 3]}
    payload_before = {"nested": {"value": 1}, "items": [1, 2, 3]}

    emit_gameplay_event(
        ctx,
        "dialogue_started",
        payload,
        source_entity_id="npc_mentor",
        source_behaviour="MigrationContract",
    )

    assert payload == payload_before
    assert legacy_bus.calls == [
        (
            "dialogue_started",
            {
                "nested": {"value": 1},
                "items": [1, 2, 3],
                "source_entity": "npc_mentor",
                "source_behaviour": "MigrationContract",
            },
        )
    ]
