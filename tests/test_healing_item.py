"""Using a healing item from the bag heals the player (TD6 PR 1). It never had: the bag looked for a behaviour with
``heal``, and none had one; and for a player named "Player", not by the engine's one player rule.

The whole of it in a game made by ``mesh new``, with real keys, hidden windows and a process per session
(tests/_e2e_creator_driver.py); then the edges on the bag alone, with the real Health, player rule and inventory.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

import engine.optional_arcade as optional_arcade
import engine.ui as ui
from engine.behaviours.health import Health
from engine.editor.item_editor_model import validate_item
from engine.hud_model import find_player
from engine.inventory import Inventory, ItemDatabase, ItemDefinition
from engine.player_identity import find_player_sprite
from tests.test_e2e_creator_workflow import SIGN, _child, _mesh

FULL = "Health is already full"
NO_HEALTH = "It has no effect: the player has no Health behaviour"


@pytest.mark.integration
@pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")
def test_a_potion_from_the_bag_heals_and_the_save_keeps_it(tmp_path: Path) -> None:
    assert _mesh("new", "game", "--template", "starter", "--dest", str(tmp_path))[0] == 0
    root = tmp_path / "game"
    plan = tmp_path / "changes.json"

    def place(name: str, x: float, behaviour: str, params: dict[str, Any], ref: str) -> list[dict[str, Any]]:
        thing = {"room": "start", "entity_id": ref}
        return [{"op": "place_blank", "room": "start", "name": name, "x": x, "y": 320},
                {"op": "set_picture", "sprite": SIGN, **thing},
                {"op": "add_behaviour", "behaviour": behaviour, **thing},
                *({"op": "set_behaviour_param", "behaviour": behaviour, "param": k, "value": v, **thing}
                  for k, v in params.items())]

    plan.write_text(json.dumps([
        *place("Potion", 150, "PickupCollectible", {"item_id": "healing_potion", "item_amount": 4}, "@0"),
        *place("Thorns", 450, "DamageOnTouch", {"target_name": "Hero", "damage": 7, "once": True}, "@5"),
        {"op": "add_behaviour", "room": "start", "entity_id": "Player", "behaviour": "Health"},
        {"op": "set_entity_fields", "room": "start", "entity_id": "Player", "fields": {"name": "Hero"}},
    ]), encoding="utf-8")
    code, out = _mesh("author", "apply", str(plan), "--project", str(root))
    assert code == 0 and json.loads(out)["ok"], out

    def shown(state: dict[str, Any]) -> tuple[float, int, str]:
        return state["hp"], state["potions"], state["hud"]

    first = _child("potion", root, tmp_path)
    full = first["start"]["max_hp"]
    assert shown(first["start"]) == (full, 4, f"{full:.0f} / {full:.0f}")
    assert shown(first["hurt"]) == (full - 5, 4, f"{full - 5:.0f} / {full:.0f}")  # (7, less defence 2)
    assert first["used"]["opened"] and first["used"]["closed"]
    assert shown(first["used"]) == (full - 3, 3, f"{full - 3:.0f} / {full:.0f}")  # (a starter potion heals 2)

    second = _child("potion_resume", root, tmp_path)
    assert shown(second["fresh"])[:2] == (full, 0)
    assert shown(second["loaded"]) == shown(first["used"])
    again, topped, refused = second["used"]
    assert shown(again)[:2] == (full - 1, 2)
    assert shown(topped) == (full, 1, f"{full:.0f} / {full:.0f}") and FULL not in topped["toasts"]
    assert shown(refused) == shown(topped) and FULL in refused["toasts"]


# ------------------------------------------------------------------------------------------------ the bag alone
def _bag(monkeypatch: pytest.MonkeyPatch, effects: dict[str, Any], *, count: int = 3, tag: str = "Player",
         **health: Any) -> SimpleNamespace:
    """The bag with ``count`` of one item, in a room of a decoy named "Player" and the player, "Hero", tagged ``tag``."""
    item = ItemDefinition("brew", "Brew", "", None, True, 10, [], effects)
    monkeypatch.setattr(ui, "load_item_database", lambda: ItemDatabase({"brew": item}))
    decoy, hero = (SimpleNamespace(mesh_name=n, mesh_tag=t, mesh_entity_data={}) for n, t in (("Player", ""), ("Hero", tag)))
    room = SimpleNamespace(all_sprites=[decoy, hero])
    room._find_player_sprite = lambda: find_player_sprite(room)
    toasts: list[str] = []
    sounds: list[str] = []
    window = SimpleNamespace(
        engine_config=None, scene_controller=room, audio=SimpleNamespace(play_sound=sounds.append),
        game_state=SimpleNamespace(values={"inventory": {"items": {"brew": count}}}),
        find_sprite_by_name=lambda name: next((s for s in room.all_sprites if s.mesh_name == name), None),
        player_hud=SimpleNamespace(enqueue_toast=lambda text, **_: toasts.append(text)))
    for sprite in (decoy, hero):
        sprite.mesh_behaviours_runtime = [Health(cast(Any, sprite), cast(Any, window), **{"hp": 4, "max_hp": 10, **health})]
    window.player = find_player(window)
    mine = hero.mesh_behaviours_runtime[0]
    bag = SimpleNamespace(window=window, selected_index=0)

    def use() -> tuple[float, int, list[str], int]:
        inventory = Inventory(window.game_state.values["inventory"])
        ui.InventoryOverlay._use_selected_item(cast(Any, bag), list(inventory.list_items()))
        assert decoy.mesh_behaviours_runtime[0].hp == health.get("hp", 4), "only the player is healed"
        return mine.hp, inventory.get_count("brew"), toasts, len(sounds)

    return SimpleNamespace(use=use, hero=hero, room=room, window=window, health=mine)


@pytest.mark.fast
def test_it_heals_up_to_the_maximum_and_then_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    bag = _bag(monkeypatch, {"heal": 4})
    assert bag.use() == (8.0, 2, [], 1)
    assert bag.use() == (10.0, 1, [], 2)  # (never past the maximum)
    assert bag.use() == (10.0, 1, [FULL], 2)


@pytest.mark.fast
def test_health_above_its_maximum_is_full_and_stays(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _bag(monkeypatch, {"heal": 4}, hp=12).use() == (12.0, 3, [FULL], 0)


@pytest.mark.fast
@pytest.mark.parametrize("effects", [{}, {"speed_boost": 3}, *({"heal": v} for v in (
    None, 0, -2, "4", "lots", True, [4], float("nan"), float("inf")))], ids=str)
def test_an_unknown_effect_or_bad_heal_does_nothing(monkeypatch: pytest.MonkeyPatch, effects: dict[str, Any]) -> None:
    assert _bag(monkeypatch, effects).use() == (4.0, 3, [], 0)
    errors = validate_item({"id": "brew", "effects": effects}, [])
    assert errors == (["effects.heal must be a number above 0"] if "heal" in effects else [])


@pytest.mark.fast
def test_a_defeated_player_is_not_healed(monkeypatch: pytest.MonkeyPatch) -> None:
    bag = _bag(monkeypatch, {"heal": 4})
    bag.health.hp = 0.0  # (still in the room)
    assert bag.use() == (0.0, 3, [], 0)
    bag.room.all_sprites.remove(bag.hero)  # (as a defeat leaves the room)
    bag.window.player = find_player(bag.window)
    assert bag.use() == (0.0, 3, [], 0)


@pytest.mark.fast
@pytest.mark.parametrize(("mode", "said"), [
    (None, "It has no effect"), ("play", NO_HEALTH), ("editor", NO_HEALTH)], ids=["game", "mesh play", "Studio"])
def test_a_player_without_health_is_told_and_a_creator_learns_why(monkeypatch: pytest.MonkeyPatch, mode: str | None,
                                                                 said: str) -> None:
    monkeypatch.delenv("MESH_LEGACY_EDITOR", raising=False)
    bag = _bag(monkeypatch, {"heal": 4})
    bag.window.engine_config = SimpleNamespace(_mesh_launch_mode=mode)
    bag.hero.mesh_behaviours_runtime.clear()  # (as a new project's player)
    assert bag.use() == (4.0, 3, [said], 0)


@pytest.mark.fast
def test_a_games_own_behaviour_with_heal_still_gets_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """What the bag has always called; it returns nothing, so the item counts as used."""
    bag = _bag(monkeypatch, {"heal": 4})
    healed: list[float] = []
    bag.hero.mesh_behaviours_runtime.insert(0, SimpleNamespace(heal=healed.append))
    assert bag.use() == (4.0, 2, [], 1) and healed == [4.0]
    bag.hero.mesh_behaviours_runtime[0].heal = lambda _amount: 0  # (or says it healed nothing: kept)
    assert bag.use() == (4.0, 2, [], 1)


@pytest.mark.fast
def test_heal_never_hurts(monkeypatch: pytest.MonkeyPatch) -> None:
    health = _bag(monkeypatch, {}).health
    assert (health.heal(-3), health.heal(float("nan")), health.hp) == (0.0, 0.0, 4.0)
    assert (health.heal(1), health.hp, health.heal(99), health.hp) == (1, 5.0, 5.0, 10.0)
