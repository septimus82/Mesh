"""T3g-2: the game's one event record (type, payload) and its one naming rule.

``emit_gameplay_event`` ends in ``MeshEventBus``: names are stripped and may not be empty (``normalize_event_name``),
and a named source goes inside the payload, for every emitter alike.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.event_emit import emit_gameplay_event
from engine.events import MeshEvent, MeshEventBus

pytestmark = pytest.mark.fast


def _window() -> tuple[SimpleNamespace, list[MeshEvent]]:
    bus = MeshEventBus()
    seen: list[MeshEvent] = []
    bus.subscribe_all(seen.append)
    return SimpleNamespace(event_bus=bus), seen


def test_a_name_is_stripped_at_the_dispatch_point() -> None:
    window, seen = _window()
    emit_gameplay_event(window, "  quest_done ", {"n": 1})
    assert [e.type for e in seen] == ["quest_done"]


def test_an_empty_name_is_refused() -> None:
    window, seen = _window()
    with pytest.raises(ValueError):
        emit_gameplay_event(window, "   ", {})
    assert seen == []


def test_the_source_rides_in_the_payload_and_a_callers_own_entry_wins() -> None:
    window, seen = _window()
    emit_gameplay_event(window, "hit", {"source_behaviour": "Mine"}, source_entity_id="e1", source_behaviour="Health")
    emit_gameplay_event(window, "plain", {"a": 1})
    assert seen[0].payload == {"source_behaviour": "Mine", "source_entity": "e1"}
    assert seen[1].payload == {"a": 1}


def test_an_event_built_by_the_caller_gets_the_same_name_rule() -> None:
    """``window.emit_event`` and ``bus.emit(MeshEvent)`` end in ``emit_event``: no engine path skips the rule."""
    window, seen = _window()
    window.event_bus.emit_event(MeshEvent(" built ", {}))
    window.event_bus.emit(MeshEvent("\tbuilt_again\n", {}))
    assert [e.type for e in seen] == ["built", "built_again"]
    with pytest.raises(ValueError):
        window.event_bus.emit_event(MeshEvent("  ", {}))
    assert len(seen) == 2
