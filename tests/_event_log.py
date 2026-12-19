"""An event bus for tests that read back what behaviours sent (T3g-2C).

The retired ``GameplayEventBus`` kept a queue the tests peeked at and drained, with the source of each event in fields
of its own. The game has one bus, ``MeshEventBus``, whose record carries the source inside the payload. ``EventLog`` is
that bus plus a log: what a test asserts on is what the game's bus carried, shown the way the old tests read it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from engine.events import MeshEvent, MeshEventBus


@dataclass(frozen=True)
class LoggedEvent:
    event_type: str
    payload: dict[str, Any]
    sequence: int
    source_entity: str = ""
    source_behaviour: str = ""


class EventLog(MeshEventBus):
    """``window.event_bus`` that also keeps what it carried, in order, until drained."""

    def __init__(self) -> None:
        super().__init__()
        self._log_pending: list[LoggedEvent] = []
        self._log_history: list[LoggedEvent] = []
        self._log_seq = 0
        self.subscribe_all(self._record)

    def _record(self, event: MeshEvent) -> None:
        payload = dict(event.payload or {})
        logged = LoggedEvent(
            event_type=str(event.type),
            payload={k: v for k, v in payload.items() if k not in ("source_entity", "source_behaviour")},
            sequence=self._log_seq,
            source_entity=str(payload.get("source_entity", "")),
            source_behaviour=str(payload.get("source_behaviour", "")),
        )
        self._log_seq += 1
        self._log_pending.append(logged)
        self._log_history.append(logged)

    def peek(self) -> list[LoggedEvent]:
        return list(self._log_pending)

    def drain(self) -> list[LoggedEvent]:
        taken, self._log_pending = self._log_pending, []
        return taken

    def clear(self) -> int:
        count = len(self._log_pending)
        self._log_pending = []
        return count

    def pending_count(self) -> int:
        return len(self._log_pending)

    def get_history(self, limit: int = 10) -> list[LoggedEvent]:
        return self._log_history[-limit:] if limit else []
