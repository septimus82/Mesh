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


def _item(item_id: str, tags: list[str], slot: str | None = None, blocks: list[str] | None = None,
          effects: dict[str, float] | None = None, equipment: bool = True) -> ItemDefinition:
    return ItemDefinition(id=item_id, name=item_id.title(), description="", icon=None, stackable=False,
                          max_stack=1, tags=[*(["equipment"] if equipment else []), *tags], effects=effects or {}, slot=slot, blocks=blocks or [])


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
        _item("belt", ["armor"], effects={"defense_bonus": 3}),
        _item("bow", ["weapon"], effects={"damage": 4}),
        _item("visor", [], slot="head", blocks=["accessory_1"]),
        _item("greaves", [], slot="boots"),
        _item("cap", [], slot="head", equipment=False),
        _item("giant", ["weapon"], blocks=["boots", "offhand"]),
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
    assert eq["armor"] == "belt"  # a slot the config lacks survives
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


def test_slots_the_config_lacks_are_inert_but_kept() -> None:
    gs = _gs(SLOTS, "belt")
    base = gs.get_player_stats()["defense"]
    gs.import_state({"equipment": {"armor": "belt"}, "values": gs.state.values})
    assert gs.get_equipment()["armor"] == "belt" and "tail" not in gs.get_equipment()
    assert gs.get_player_stats()["defense"] == base  # no bonus from a slot the config lacks
    result = gs.equip_item("belt", slot="body")  # its copy isn't counted against another slot
    assert result["ok"] and gs.get_player_stats()["defense"] == base + 3
    # ...and the leftover in the inert slot comes out, reported like any other removal
    assert result["unequipped"] == [{"slot": "armor", "item": "belt"}]
    assert "armor" not in gs.get_equipment() and gs.get_equipment()["body"] == "belt"


def test_unequip_clears_a_save_only_slot() -> None:
    gs = _gs(SLOTS, "ring_a")
    gs.import_state({"equipment": {"tail": "ring_a"}, "values": gs.state.values})
    assert gs.unequip("tail")["unequipped"] == [{"slot": "tail", "item": "ring_a"}]
    assert "tail" not in gs.get_equipment()


def test_one_copy_fills_one_slot() -> None:
    gs = _gs(SLOTS, "ring_a")
    assert gs.equip_item("ring_a", slot="accessory_1")["ok"]
    assert gs.equip_item("ring_a", slot="accessory_2") == {"ok": False, "reason": "no_spare_copy"}


def test_weapon_bonus_comes_from_first_weapon_kind_slot() -> None:
    gs = _gs(["main", "weapon_1", "weapon_2"], "bow", "sword")
    assert gs.equipped_in_kind("weapon") is None
    gs.equip_item("sword", slot="weapon_2")
    assert gs.equipped_in_kind("weapon") == "sword"
    gs.equip_item("bow")  # first free weapon slot: weapon_1
    assert gs.get_equipment()["weapon_1"] == "bow" and gs.equipped_in_kind("weapon") == "bow"


def test_kind_skips_slots_a_blocker_holds() -> None:
    gs = _gs(SLOTS, "visor", "ring_a")
    gs.equip_item("visor")  # head, blocks accessory_1
    result = gs.equip_item("ring_a")
    assert (result["slot"], result["unequipped"]) == ("accessory_2", [])
    assert gs.get_equipment()["head"] == "visor"


def test_unequipped_follows_slot_order() -> None:
    gs = _gs(SLOTS, "giant", "shield", "greaves")
    gs.equip_item("greaves")
    gs.equip_item("shield")
    result = gs.equip_item("giant")
    assert [u["slot"] for u in result["unequipped"]] == ["offhand", "boots"]  # config order, not alphabetical


def test_config_validation() -> None:
    from engine.config import _validate_config_value as check

    assert check("equipment_slots", []) is not None
    assert check("equipment_slots", ["Weapon", "weapon"]) is not None
    assert check("equipment_slots", ["weapon", "armor"]) is None


def test_panel_labels_and_height_follow_slots() -> None:
    from engine.ui_overlays.character_panel import CharacterPanel, panel_height

    labels = CharacterPanel._resolve_equipment_labels(cast(Any, None), {"weapon": "sword"}, SLOTS)
    assert list(labels) == SLOTS and labels["weapon"] == "Sword" and labels["head"] == "<empty>"
    # the last slot line (16 px high, first one 220 below the top) sits inside the panel, above the 14 px close hint
    for n in (3, 8):
        last_bottom = 220.0 + 20.0 * (n - 1) + 16.0
        assert last_bottom + 14.0 < panel_height(n)
    assert panel_height(8) - panel_height(3) == 100.0


def test_panel_rect_keeps_the_top_on_screen_and_draw_uses_it(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    import engine.ui_overlays.character_panel as cp

    assert cp.panel_rect(1280, 720, 8)[2:] == (72.0, 72.0 + cp.panel_height(8))
    _, _, bottom, top = cp.panel_rect(480, 270, 8)
    assert top == 270.0 - 8.0 and bottom < 0.0  # too short: the title and stats stay, the bottom is cut

    gs = _gs(SLOTS, "sword")
    gs.equip_item("sword")
    rects: list[tuple[float, float]] = []
    texts: dict[str, float] = {}
    spied: list[tuple[float, float, float, float]] = []
    real_rect = cp.panel_rect

    def spy(*a: Any) -> tuple[float, float, float, float]:
        spied.append(real_rect(*a))
        return spied[-1]

    monkeypatch.setattr(cp, "panel_rect", spy)
    monkeypatch.setattr(cp, "_draw_rectangle_filled", lambda **k: rects.append((k["center_y"], k["height"])))
    monkeypatch.setattr(cp, "_draw_tb_rectangle_outline", lambda *a: None)
    monkeypatch.setattr(cp, "draw_text_cached", lambda text, x, y, **k: texts.setdefault(text, y))
    drawn = SimpleNamespace(draw=lambda: None)
    panel = cp.CharacterPanel(cast(Any, SimpleNamespace(width=1280, height=720, game_state_controller=gs, get_counter=lambda *a: 0)))
    panel.visible = True
    setattr(panel, "_title", drawn)
    setattr(panel, "_hint", drawn)
    panel.draw()
    left, right, bottom, top = spied[0]
    assert rects == [((top + bottom) / 2.0, top - bottom)]
    assert [t for t in texts if t.endswith(": <empty>") or t.endswith("Sword")][:2] == ["Weapon: Sword", "Offhand: <empty>"]
    assert min(texts.values()) > bottom + 14.0  # the last slot line sits above the close hint


def test_inventory_e_key_accepts_a_slot_only_item_and_marks_only_configured_slots() -> None:
    from types import SimpleNamespace

    from engine.ui import InventoryOverlay

    gs = _gs(SLOTS, "cap")
    window = SimpleNamespace(game_state_controller=gs, player_hud=None)
    InventoryOverlay._equip_selected_item(cast(Any, SimpleNamespace(window=window, selected_index=0)), [("cap", 1)])
    assert gs.get_equipment()["head"] == "cap"  # no `equipment` tag, but it names its slot


def test_save_only_slots_never_block() -> None:
    gs = _gs(SLOTS, "giant", "shield")
    gs.import_state({"equipment": {"tail": "giant"}, "values": gs.state.values})
    result = gs.equip_item("shield")  # the inert "tail" giant blocks offhand on paper only
    assert result["ok"] and result["unequipped"] == []
    assert gs.get_equipment()["tail"] == "giant" and gs.get_equipment()["offhand"] == "shield"


def test_combat_weapon_bonus_comes_from_weapon_kind_slot() -> None:
    from types import SimpleNamespace

    from engine.behaviours.combat import Combat

    gs = _gs(["main", "weapon_1"], "bow")
    gs.equip_item("bow")
    assert gs.get_equipment()["weapon_1"] == "bow"
    made: list[dict[str, Any]] = []
    scene = SimpleNamespace(_create_sprite=lambda data: made.append(data), add_sprite_to_layer=lambda *a: None)
    window = SimpleNamespace(game_state_controller=gs, scene_controller=scene, engine_config=None)
    player = SimpleNamespace(mesh_tag="player", mesh_name="P", center_x=0.0, center_y=0.0)
    Combat(cast(Any, player), cast(Any, window), damage=2.0, range=10.0)._spawn_hitbox()
    assert made[0]["behaviour_config"]["Hitbox"]["damage"] == 6.0  # 2 + the bow's 4


def test_inventory_marker_only_for_items_in_configured_slots(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    import engine.ui as ui

    gs = _gs(SLOTS, "sword", "belt")
    gs.equip_item("sword")
    gs.import_state({"equipment": {"weapon": "sword", "armor": "belt"}, "values": gs.state.values})  # belt: save-only
    monkeypatch.setattr(ui, "_draw_rectangle_filled", lambda *a: None)
    overlay = SimpleNamespace(visible=True, selected_index=0, _text=SimpleNamespace(
        content_width=100, content_height=50, y=0, draw=lambda: None, text=""),
        window=SimpleNamespace(game_state=gs.state, game_state_controller=gs, height=400))
    ui.InventoryOverlay.draw(cast(Any, overlay))
    lines = overlay._text.text.splitlines()
    assert any("Sword" in line and "[E]" in line for line in lines)
    assert not any("Belt" in line and "[E]" in line for line in lines)


def test_inert_slot_blocker_does_not_steer_a_kind() -> None:
    gs = _gs(SLOTS, "visor", "ring_a")
    gs.import_state({"equipment": {"tail": "visor"}, "values": gs.state.values})  # visor blocks accessory_1, inert here
    assert gs.equip_item("ring_a")["slot"] == "accessory_1"
