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


def test_a_combat_event_names_its_emitter_and_keeps_the_attacker_apart() -> None:
    """``source_entity``/``source_behaviour`` name the emitter unless the caller set them (above); the attacker's behaviour has its own key."""
    from types import SimpleNamespace as NS

    from engine.behaviours.health import Health

    window, seen = _window()
    window.engine_config = SimpleNamespace(player_stats_enabled=False)
    window.scene_controller = None
    target = NS(mesh_id="goblin_1", mesh_name="Goblin", mesh_tag="enemy", mesh_tags=["enemy"], mesh_entity_data={},
                remove_from_sprite_lists=lambda: None)
    health = Health(target, window, max_hp=4.0, hp=4.0)
    health.apply_damage(1.5, source_entity="archer", source_behaviour="Projectile")
    hit = next(e for e in seen if e.type == "combat_hit")
    assert hit.payload["source_behaviour"] == "Health"
    assert hit.payload["source_entity"] == "goblin_1"
    assert hit.payload["attacker_behaviour"] == "Projectile"
    assert hit.payload["attacker"] == "archer"
