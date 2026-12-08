"""Configurable equipment slots (config ``equipment_slots``): kinds, blocks, saves, the config key."""

from __future__ import annotations

import json
from typing import Any, cast
from unittest.mock import patch

import pytest

from engine.config import EngineConfig, load_config
from engine.game_state_controller import GameStateController, slot_kind
from engine.inventory import ItemDatabase, ItemDefinition, get_or_create_inventory

pytestmark = [pytest.mark.fast]

SLOTS = ["weapon", "offhand", "head", "body", "cloak", "boots", "accessory_1", "accessory_2"]


def _item(item_id: str, tags: list[str], slot: str | None = None, blocks: list[str] | None = None) -> ItemDefinition:
    return ItemDefinition(id=item_id, name=item_id.title(), description="", icon=None, stackable=False,
                          max_stack=1, tags=["equipment", *tags], effects={}, slot=slot, blocks=blocks or [])


class _Window:
    def __init__(self, slots: list[str] | None = None) -> None:
        self.engine_config = EngineConfig()
        if slots is not None:
            self.engine_config.equipment_slots = slots


@pytest.fixture(autouse=True)
def _db():
    import engine.inventory

    engine.inventory._ITEM_DB_CACHE = None
    items = [
        _item("sword", ["weapon"]),
        _item("greatsword", ["weapon"], blocks=["offhand"]),
        _item("shield", ["offhand"]),
        _item("ring_a", ["accessory"]),
        _item("ring_b", ["accessory"]),
        _item("ring_c", ["accessory"]),
        _item("hood", [], slot="head"),
        _item("belt", ["armor"]),
    ]
    with patch("engine.inventory.ItemDatabase.load", return_value=ItemDatabase({i.id: i for i in items})):
        yield
    engine.inventory._ITEM_DB_CACHE = None


def _gs(slots: list[str] | None = SLOTS, *owned: str) -> GameStateController:
    gs = GameStateController(cast(Any, _Window(slots)))
    inv = get_or_create_inventory(gs.state.values)
    for item in owned:
        inv.add_item(item, 1)
    return gs


def test_default_slots_unchanged() -> None:
    gs = _gs(None, "sword")
    assert gs.equipment_slots() == ["weapon", "armor", "accessory"]
    assert gs.equip_item("sword")["slot"] == "weapon"
    assert gs.get_equipment() == {"weapon": "sword", "armor": None, "accessory": None}


def test_slot_kind_rule() -> None:
    assert [slot_kind(s) for s in ("accessory_2", "weapon", "off_hand", "ring_x")] == ["accessory", "weapon", "off_hand", "ring_x"]


def test_kind_picks_first_free_then_replaces_first() -> None:
    gs = _gs(SLOTS, "ring_a", "ring_b", "ring_c")
    assert gs.equip_item("ring_a")["slot"] == "accessory_1"
    assert gs.equip_item("ring_b")["slot"] == "accessory_2"
    result = gs.equip_item("ring_c")
    assert (result["slot"], result["previous"]) == ("accessory_1", "ring_a")
    assert result["unequipped"] == [{"slot": "accessory_1", "item": "ring_a"}]
    assert gs.get_equipment()["accessory_2"] == "ring_b"
    # the displaced ring is still in the bag
    assert get_or_create_inventory(gs.state.values).has_item("ring_a", 1)


def test_explicit_slot_and_item_slot_field() -> None:
    gs = _gs(SLOTS, "ring_a", "hood")
    assert gs.equip_item("ring_a", slot="accessory_2")["slot"] == "accessory_2"
    assert gs.equip_item("hood")["slot"] == "head"
    assert gs.equip_item("ring_a", slot="nowhere")["reason"] == "invalid_slot"


def test_two_handed_returns_offhand_and_blocked_slot_unequips_blocker() -> None:
    gs = _gs(SLOTS, "shield", "greatsword", "sword")
    gs.equip_item("shield")
    result = gs.equip_item("greatsword")
    assert result["ok"] and result["unequipped"] == [{"slot": "offhand", "item": "shield"}]
    assert gs.get_equipment()["offhand"] is None
    result = gs.equip_item("shield")
    assert result["unequipped"] == [{"slot": "weapon", "item": "greatsword"}]
    assert gs.get_equipment()["weapon"] is None and gs.get_equipment()["offhand"] == "shield"
    result = gs.equip_item("sword")
    assert result["unequipped"] == [] and gs.get_equipment()["weapon"] == "sword"


def test_unequip_reports_item() -> None:
    gs = _gs(SLOTS, "sword")
    gs.equip_item("sword")
    assert gs.unequip("weapon")["unequipped"] == [{"slot": "weapon", "item": "sword"}]
    assert gs.unequip("weapon")["unequipped"] == []
    assert gs.unequip("nowhere")["reason"] == "invalid_slot"


def test_save_missing_slots_empty_and_unknown_slots_kept() -> None:
    gs = _gs(SLOTS, "sword", "belt")
    old = {"weapon": "sword", "armor": "belt", "accessory": None, "tail": None}
    gs.import_state({"equipment": old, "values": gs.state.values})
    eq = gs.get_equipment()
    assert [eq[s] for s in SLOTS] == ["sword", None, None, None, None, None, None, None]
    assert "tail" in eq and eq["armor"] == "belt"  # unknown slots survive
    # an old save under the default slots loads unchanged
    plain = _gs(None, "sword")
    plain.import_state({"equipment": {"weapon": "sword", "armor": None, "accessory": None}, "values": plain.state.values})
    assert plain.get_equipment() == {"weapon": "sword", "armor": None, "accessory": None}


def test_config_key(tmp_path) -> None:
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"equipment_slots": SLOTS}), encoding="utf-8")
    assert load_config(str(cfg)).equipment_slots == SLOTS
    cfg.write_text(json.dumps({"equipment_slots": ["a", "a"]}), encoding="utf-8")
    with pytest.raises(Exception):  # noqa: B017  # the schema refuses duplicates
        load_config(str(cfg))
    assert EngineConfig().equipment_slots == ["weapon", "armor", "accessory"]
