from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from engine.event_emit import emit_gameplay_event


class _LegacyBus:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def emit(self, event_type: str, **payload: Any) -> dict[str, Any]:
        captured = dict(payload)
        self.calls.append((event_type, captured))
        return {"event_type": event_type, "payload": captured}


def test_emit_gameplay_event_falls_back_to_legacy_event_bus() -> None:
    legacy_bus = _LegacyBus()
    ctx = SimpleNamespace(event_bus=legacy_bus)

    payload = {"alpha": 1}
    emit_gameplay_event(ctx, "legacy_event", payload, source_entity_id="e1", source_behaviour="B")

    assert legacy_bus.calls == [("legacy_event", {"alpha": 1, "source_entity": "e1", "source_behaviour": "B"})]


def test_emit_gameplay_event_payload_is_not_mutated() -> None:
    legacy_bus = _LegacyBus()
    payload = {"nested": {"x": 1}, "list": [1, 2, 3]}
    snapshot = {"nested": {"x": 1}, "list": [1, 2, 3]}

    emit_gameplay_event(
        SimpleNamespace(event_bus=legacy_bus),
        "payload_event",
        payload,
        source_entity_id="source_entity",
        source_behaviour="PayloadContract",
    )

    assert payload == snapshot
    assert legacy_bus.calls == [
        ("payload_event", {**snapshot, "source_entity": "source_entity", "source_behaviour": "PayloadContract"})
    ]
