"""An event bus for tests that read back what behaviours sent (T3g-2C).

The retired ``GameplayEventBus`` kept a queue the tests peeked at and drained, with the source of each event in fields
of its own. The game has one bus, ``MeshEventBus``, whose record carries the source inside the payload. ``EventLog`` is
that bus plus a log: what a test asserts on is what the game's bus carried, shown the way the old tests read it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from engine.events import MeshEvent, MeshEventBus
from engine.quests import QuestManager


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

    @property
    def log(self) -> list[LoggedEvent]:
        """Everything the bus carried, in order (drained or not)."""
        return list(self._log_history)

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


class HistoryBusStub:
    """The bus the editor's event monitor and debug bundle are written against: ``get_history(limit)`` of records with
    ``event_type``, ``sequence``, ``source_entity``. The game's ``MeshEventBus`` has no history, so in the game those
    panels show no events (a recorded defect); this stub is for testing the panel models, never a stand-in for the game's bus.
    """

    def __init__(self) -> None:
        self._rows: list[LoggedEvent] = []

    def emit(self, event_type: str, *, source_entity: str = "", source_behaviour: str = "", **payload: Any) -> None:
        self._rows.append(LoggedEvent(event_type, payload, len(self._rows), source_entity, source_behaviour))

    def get_history(self, limit: int = 10) -> list[LoggedEvent]:
        return self._rows[-limit:] if limit else []


def attach_quest_manager(window: Any, quest_id: str) -> QuestManager:
    """The game's own ``QuestManager`` on a room-harness window, fed by the window's bus as in ``GameWindow``.

    The harness windows are mocks, so what the manager reads from the window is given here: the game state, the
    signal that puts a quest event on the bus, and counters that read zero. The quest is started once, as the
    campaign does; a restored game state brings its own progress back.
    """
    window.game_state = window.game_state_controller.state
    window.emit_signal = lambda name, **payload: window.event_bus.emit(name, **payload)
    window.get_counter = lambda name, default=0.0: 0.0
    window.game_state_controller.get_quest_counter = lambda *_a, **_k: 0.0
    manager = QuestManager(window)
    manager.start_quest(quest_id)
    window.event_bus.subscribe_all(manager.handle_event)
    window.quest_manager = manager
    return manager

