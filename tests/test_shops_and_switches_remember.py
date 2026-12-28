"""A shop's limited stock and a switch's position are remembered (owner decision of 2026-12-28): after leaving the room,
in a save, until a new game. `restock` makes a shop refill as it always did.

Real hidden GameWindow, its own tick, the production SaveManager (tests/_b01_arena.py); the item rules are the repo's own
assets/data/items.json (healing_potion).
"""
from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import engine.inventory as inventory_module
from engine import optional_arcade
from engine.inventory import ItemDatabase
from engine.prefabs import get_prefab_manager
from tests._b01_arena import PIC, Arena, close_window, hero, make_window

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens real hidden windows: the gpu lane runs this on MESH_GL_SMOKE=1")]

REPO = Path(__file__).resolve().parents[1]
POTION = "healing_potion"


class Play(Arena):
    def frame(self, n: int = 1) -> None:
        for _ in range(n):
            self.window.on_update(0.05)

    def start(self, *entities: dict[str, Any]) -> None:
        self.write_room(hero(), *entities)
        self.enter()
        self.frame()

    def leave_and_return(self) -> None:
        other, mine = self.root / "other.json", self.room
        other.write_text(json.dumps({"name": "Other", "schema_version": 1, "version": 1, "layers": [],
                                     "entities": [hero()]}), encoding="utf-8")
        self.room = other
        self.enter()
        self.frame()
        self.room = mine
        self.enter()
        self.frame()

    def behaviour(self, eid: str, kind: str) -> Any:
        return next(b for b in self.by_id(eid).mesh_behaviours_runtime if type(b).__name__ == kind)

    def left(self, eid: str = "shop", item: int = 0) -> int:
        return int(self.behaviour(eid, "Vendor").stock[item]["quantity"])

    def buy(self, eid: str = "shop", item: int = 0) -> Any:
        vendor = self.behaviour(eid, "Vendor")
        return vendor.handle_buy_request(vendor.stock[item])


@pytest.fixture()
def play(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Play]:
    monkeypatch.setattr(inventory_module, "_ITEM_DB_CACHE", ItemDatabase.load(REPO))
    window = make_window()
    window.paused = False
    window.game_state_controller.set_counter("gold", 1000)
    try:
        yield Play(window, tmp_path)
    finally:
        close_window(window)
        get_prefab_manager().load(force=True)


def new_game(play: Play) -> None:
    """New Game: a new game state, the room built afresh."""
    play.window.game_state_controller.replace_state({})
    play.window.game_state_controller.set_counter("gold", 1000)
    play.enter()
    play.frame()


def shop(eid: str | None = "shop", quantity: int = 3, *, x: float = 200, **settings: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"name": eid or "Stall", "x": x, "y": 50, "sprite": PIC, "layer": "entities",
                           "behaviours": ["Vendor"],
                           "behaviour_config": {"Vendor": {"shop_id": "s", "stock": [
                               {"item_id": POTION, "price": 10, "quantity": quantity},
                               {"item_id": "iron_sword", "price": 1, "quantity": -1}], **settings}}}
    if eid is not None:
        out["id"] = eid
    return out


def lever(eid: str = "lever", **fields: Any) -> dict[str, Any]:
    return {"id": eid, "name": eid, "x": 300, "y": 50, "sprite": PIC, "layer": "entities", "behaviours": ["ToggleSwitch"],
            "behaviour_config": {"ToggleSwitch": {"allowed_tag": ""}}, **fields}


def pull(play: Play, eid: str = "lever") -> None:
    play.behaviour(eid, "ToggleSwitch").on_interact(play.window, play.by_id("hero"))


# --- shops ------------------------------------------------------------------------------------------------------------

def test_what_was_bought_stays_sold_out_after_leaving_and_in_a_save(play: Play) -> None:
    play.start(shop())
    assert play.buy().ok and play.buy().ok and play.left() == 1
    play.leave_and_return()
    assert play.left() == 1
    assert play.buy().ok and play.left() == 0
    assert not play.buy().ok and play.left() == 0  # (out of stock)
    play.save("a")
    new_game(play)
    assert play.left() == 3  # (a new game: as authored)
    assert play.load("a")
    play.frame()
    assert play.left() == 0


def test_unlimited_stock_stays_unlimited_and_another_item_is_not_touched(play: Play) -> None:
    play.start(shop())
    assert play.buy(item=1).ok
    play.leave_and_return()
    assert play.left(item=1) == -1 and play.left() == 3


def test_restock_refills_as_it_always_did(play: Play) -> None:
    play.start(shop(restock=True))
    assert play.buy().ok and play.left() == 2
    play.leave_and_return()
    assert play.left() == 3
    assert play.buy().ok
    play.save("a")
    new_game(play)
    assert play.load("a")
    play.frame()
    assert play.left() == 3  # (it does not keep what it sold)


def test_a_restocking_shop_records_nothing(play: Play) -> None:
    play.start(shop(restock=True))
    assert play.buy().ok
    memory = play.window.game_state_controller.state.variables.get("room_memory") or {}
    assert "bought" not in json.dumps(memory)  # (not even to be counted if `restock` is turned off by a later update)


def test_what_is_bought_from_a_list_the_game_opened_does_not_empty_the_shelf(play: Play) -> None:
    play.start(shop())
    vendor = play.behaviour("shop", "Vendor")
    own = {"item_id": POTION, "price": 10, "quantity": 5}  # (a game's own list, as ui_controller.open_shop is given)
    for _ in range(3):
        assert vendor.handle_buy_request(own).ok
    assert own["quantity"] == 2 and play.left() == 3
    play.leave_and_return()
    assert play.left() == 3  # (the shelf was never sold from)


def test_a_new_game_starts_full(play: Play) -> None:
    play.start(shop())
    assert play.buy().ok
    new_game(play)
    assert play.left() == 3


def test_an_older_save_without_the_fact_starts_full_once(play: Play) -> None:
    play.start(shop())
    assert play.buy().ok
    saved = play.save("old")
    stripped = 0
    for holder in (saved["game_state"], saved["state"]):  # (a save from before the fact: none of it)
        for room in (holder["variables"].get("room_memory") or {}).values():
            stripped += room.get("facts", {}).pop("shop", None) is not None
    assert stripped == 2
    play.slot("old").write_text(json.dumps(saved), encoding="utf-8")
    assert play.load("old")
    play.frame()
    assert play.left() == 3
    assert play.buy().ok
    play.leave_and_return()
    assert play.left() == 2  # (and from then on it remembers)


def test_two_shops_with_one_id_or_none_refill(play: Play) -> None:
    play.start(shop("twin", x=100), shop("twin", x=150), shop(None, x=250), shop("own", x=350))
    twins = [s for s in play.sprites() if getattr(s, "mesh_id", None) == "twin"]
    for sprite in (*twins, next(s for s in play.sprites() if s.mesh_name == "Stall"), play.by_id("own")):
        vendor = next(b for b in sprite.mesh_behaviours_runtime if type(b).__name__ == "Vendor")
        assert vendor.handle_buy_request(vendor.stock[0]).ok
    play.leave_and_return()
    quantities = sorted(
        next(b for b in s.mesh_behaviours_runtime if type(b).__name__ == "Vendor").stock[0]["quantity"]
        for s in play.sprites() if s.mesh_name in ("twin", "Stall", "own"))
    assert quantities == [2, 3, 3, 3]  # (only the one with an id of its own remembers)


def test_a_game_update_that_changes_the_stock_counts_from_the_new_number(play: Play) -> None:
    play.start(shop(quantity=3))
    assert play.buy().ok
    play.write_room(hero(), shop(quantity=5))  # (the game's update)
    play.leave_and_return()
    assert play.left() == 4
    play.write_room(hero(), shop(quantity=1))
    play.leave_and_return()
    assert play.left() == 0  # (never below nothing)
    only_swords = shop()
    only_swords["behaviour_config"]["Vendor"]["stock"] = [{"item_id": "iron_sword", "price": 1, "quantity": 2}]
    play.write_room(hero(), only_swords)  # (the potions are gone from the list)
    play.leave_and_return()
    assert play.left() == 2


def test_what_is_sold_to_a_shop_is_not_put_on_its_shelf(play: Play) -> None:
    play.start(shop(quantity=1))
    assert play.buy().ok and play.left() == 0
    vendor = play.behaviour("shop", "Vendor")
    assert vendor.handle_sell_request({"item_id": POTION}).ok
    assert play.left() == 0 and not play.buy().ok
    play.leave_and_return()
    assert play.left() == 0


def test_shops_are_remembered_each_by_itself(play: Play) -> None:
    play.start(shop("one", x=100), shop("two", x=200))
    assert play.buy("one").ok
    play.leave_and_return()
    assert (play.left("one"), play.left("two")) == (2, 3)


# --- switches ---------------------------------------------------------------------------------------------------------

def test_a_switch_keeps_its_position_after_leaving_in_a_save_and_resends_nothing(play: Play) -> None:
    play.start(lever())
    heard: list[Any] = []
    play.window.event_bus.subscribe("switch_toggled", heard.append)
    pull(play)
    assert play.behaviour("lever", "ToggleSwitch").state is True and len(heard) == 1
    play.leave_and_return()
    assert play.behaviour("lever", "ToggleSwitch").state is True and len(heard) == 1
    pull(play)  # (off again)
    play.leave_and_return()
    assert play.behaviour("lever", "ToggleSwitch").state is False
    pull(play)
    play.save("a")
    new_game(play)
    assert play.behaviour("lever", "ToggleSwitch").state is False
    assert play.load("a")
    play.frame()
    assert play.behaviour("lever", "ToggleSwitch").state is True


def test_a_switch_that_starts_on_and_was_turned_off_stays_off(play: Play) -> None:
    on = lever()
    on["behaviour_config"]["ToggleSwitch"]["initial_state"] = True
    play.start(on)
    assert play.behaviour("lever", "ToggleSwitch").state is True
    pull(play)
    play.leave_and_return()
    assert play.behaviour("lever", "ToggleSwitch").state is False


def test_a_new_game_and_an_object_without_an_id_start_afresh(play: Play) -> None:
    play.start(lever())
    pull(play)
    keyless = lever("x")
    keyless.pop("id")
    play.start(keyless)
    sprite = next(s for s in play.sprites() if s.mesh_name == "x")
    next(b for b in sprite.mesh_behaviours_runtime if type(b).__name__ == "ToggleSwitch").on_interact(play.window, play.by_id("hero"))
    play.leave_and_return()
    sprite = next(s for s in play.sprites() if s.mesh_name == "x")
    assert next(b for b in sprite.mesh_behaviours_runtime if type(b).__name__ == "ToggleSwitch").state is False
    play.start(lever())
    pull(play)
    new_game(play)
    assert play.behaviour("lever", "ToggleSwitch").state is False


def test_what_follows_a_switch_through_a_flag_comes_back_with_it(play: Play) -> None:
    """A lever sets a flag (SetGameStateOnEvent); a door only exists while the flag is set (its condition)."""
    follower = {"id": "relay", "name": "relay", "x": 10, "y": 10, "sprite": PIC, "layer": "entities",
                "behaviours": ["SetGameStateOnEvent"],
                "behaviour_config": {"SetGameStateOnEvent": {"event_type": "switch_toggled", "set_flags": {"lever_on": True}}}}
    door = {"id": "door", "name": "door", "x": 400, "y": 50, "sprite": PIC, "layer": "entities", "require_flags": ["lever_on"]}
    play.start(lever(), follower, door)
    assert not any(s.mesh_id == "door" for s in play.sprites())
    pull(play)
    play.frame(2)
    assert play.behaviour("lever", "ToggleSwitch").state and play.by_id("door")
    play.save("a")
    new_game(play)
    assert not any(s.mesh_id == "door" for s in play.sprites())
    assert play.load("a")
    play.frame(2)
    assert play.behaviour("lever", "ToggleSwitch").state is True and play.by_id("door")
