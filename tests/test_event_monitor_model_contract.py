from __future__ import annotations

import pytest

from engine.editor.event_monitor_model import (
    build_event_log_view_model,
    build_event_log_view_model_from_settings,
    build_event_monitor_lines,
)
from engine.events import MeshEventBus
from engine.workspace_settings import WorkspaceSettings
from tests._event_log import HistoryBusStub


def test_event_monitor_filters_and_orders_events() -> None:
    bus = HistoryBusStub()
    bus.emit("alpha", source_entity="hero", source_behaviour="Test", foo=1)
    bus.emit("beta", source_entity="hero", source_behaviour="Test", bar=2)
    bus.emit("gamma", source_entity="npc", source_behaviour="Test", baz=3)
    bus.emit("delta", source_entity="hero", source_behaviour="Test")

    view_model = build_event_log_view_model(bus, event_type_filter="a", limit=2)
    assert [row.event_type for row in view_model.rows] == ["gamma", "delta"]

    entity_model = build_event_log_view_model(bus, entity_id="hero", limit=10)
    assert [row.event_type for row in entity_model.rows] == ["alpha", "beta", "delta"]

    lines = build_event_monitor_lines(entity_model)
    assert lines[0] == "Event Monitor"
    assert lines[1].startswith("Type Filter")
    assert lines[4].startswith("Events: 3/")


def test_event_monitor_reads_filters_from_workspace_settings() -> None:
    bus = HistoryBusStub()
    bus.emit("alpha", source_entity="hero", source_behaviour="Test")
    bus.emit("beta", source_entity="npc", source_behaviour="Test")

    settings = WorkspaceSettings(
        debug_event_type_filter="b",
        debug_event_entity_id="npc",
        debug_event_limit=5,
    )
    view_model = build_event_log_view_model_from_settings(bus, settings)
    assert view_model.event_type_filter == "b"
    assert view_model.entity_id == "npc"
    assert view_model.limit == 5
    assert [row.event_type for row in view_model.rows] == ["beta"]


@pytest.mark.fast
def test_the_games_event_bus_shows_the_event_monitor_no_events() -> None:
    """Recorded defect: the editor's event monitor reads ``get_history``, which ``MeshEventBus`` (the game's one bus)
    does not have, so in the game the panel is empty however many events were sent. Fixing it is a feature of its own."""
    bus = MeshEventBus()
    bus.emit("alpha", source_entity="hero", source_behaviour="Test")
    assert not hasattr(bus, "get_history")
    view_model = build_event_log_view_model(bus, limit=10)
    assert view_model.rows == ()
