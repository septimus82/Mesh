from __future__ import annotations

from typing import TYPE_CHECKING, Any

from engine.event_runtime.normalize import normalize_event_name, normalize_payload
from engine.events import MeshEvent

if TYPE_CHECKING:
    from engine.behaviour_window import BehaviourWindow


def emit_event(window: BehaviourWindow, name: str, payload: dict[str, Any] | None = None) -> None:
    event_name = normalize_event_name(name)
    normalized_payload = normalize_payload(payload)
    event = MeshEvent(type=event_name, payload=normalized_payload)

    emitter = window.emit_event
    if callable(emitter):
        emitter(event)
        return

    bus = window.event_bus
    emit_event_method = getattr(bus, "emit_event", None) if bus is not None else None
    if callable(emit_event_method):
        emit_event_method(event)

