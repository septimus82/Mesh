"""A shop's stock and what an enemy drops, made in Mesh Studio's rows (engine.studio_items), in a real hidden window: with
Studio's own clicks and typing (tests/_studio_forms.py), then played. GL-gated (MESH_GL_SMOKE=1, the gpu lane)."""

from __future__ import annotations

import os
from typing import Any

import pytest

from engine import optional_arcade
from tests import _studio_forms as forms
from tests import test_studio_items_gpu as items_gpu
from tests._studio_forms import START, Game, beside, made, panel

pytestmark = [pytest.mark.integration,  # (a real hidden window: the gpu lane runs this)
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens a real hidden window: the gpu lane runs this on MESH_GL_SMOKE=1"),
              pytest.mark.filterwarnings("ignore:UIInputText is now a UIStyledWidget:DeprecationWarning")]

opened = items_gpu.opened  # (Studio on a new project)
PICTURE = "sprites/starter_sign.png"
STOCK, DROPS = "param_Vendor_stock", "param_DropTable_drops"


def _thing(name: str, behaviour: str, config: dict[str, Any], **more: Any) -> dict[str, Any]:
    return {"id": name.lower(), "name": name, "x": 400, "y": 300, "sprite": "assets/sprites/starter_sign.png",
            "behaviours": [behaviour], "behaviour_config": {behaviour: config}, **more}


def _open(d: Any, name: str, label: str) -> None:
    d.studio.select(name.lower())
    d.button("Behaviours")
    if not d.has_button("v " + label):
        d.button("> " + label)


def test_a_shop_made_by_clicks_sells_until_it_runs_out(opened: Any) -> None:
    d = opened([], [_thing("Purse", "RewardChest", {"gold": 25}, y=200)])
    s, k = d.studio, d.arcade.key
    forms.place(d, "Empty object", (200, 200), "Shop", PICTURE)
    forms.give_behaviour(d, "Shopkeeper")
    stock = lambda: made(d, "Shop")["behaviour_config"]["Vendor"]["stock"]  # noqa: E731
    beside(d, "Items for sale", "+ Item")
    d.type_into("item_search", "potion")
    assert stock() == [{"item_id": "healing_potion", "price": 10}] and s._focusable[f"{STOCK}_0_left"].text == "unlimited"
    d.type_into(f"{STOCK}_0_left", "2")
    beside(d, "Items for sale", "+ Another item")
    forms.types(d, "Cheese")  # (a new item, straight into the shop)
    d.button('+ Make "Cheese"')
    d.button("Make it")
    d.type_into(f"{STOCK}_1_price", "3")
    want = [{"item_id": "healing_potion", "price": 10, "quantity": 2}, {"item_id": "cheese", "price": 3}]
    assert stock() == want
    left = "How many are left must be a whole number from 1 up, or empty: it never runs out."
    for box, text, why in ((f"{STOCK}_0_price", "cheap", "The price must be a whole number from 0 to 1,000,000, like 5."),
                           (f"{STOCK}_0_left", "none", left), (f"{STOCK}_0_left", "0", left)):
        d.type_into(box, text)
        assert why in panel(d) and s._focusable[box].text == text and stock() == want
        d.key(k.ESCAPE)
    forms.resize(d, 480, 270)
    d.type_into(f"{STOCK}_1_price", "cheap")  # (its row the last one in view, or not: why it is refused is scrolled in)
    assert "The price must be a whole number from 0 to 1,000,000, like 5." in panel(d) and "Cheese" in panel(d)
    d.key(k.ESCAPE)
    forms.resize(d, 1280, 720)
    beside(d, "Items for sale", "")
    assert stock() == want[1:]
    d.key(k.Z, k.MOD_CTRL)
    assert stock() == want
    with Game(d) as game:
        game.use("Purse")
        game.use("Shop")
        shop = game.window.ui_controller.shop_panel
        assert shop.visible
        for _ in range(3):
            game.press(k.ENTER)
        assert (game.bag(), game.gold()) == ({"healing_potion": 2}, 5), "two were there: the third isn't sold"
        game.press(k.DOWN)
        game.press(k.ENTER)
        assert (game.bag(), game.gold()) == ({"cheese": 1, "healing_potion": 2}, 2)
        game.press(k.ESCAPE)


def test_loot_made_by_clicks_drops_and_its_numbers_follow_each_other(opened: Any) -> None:
    d = opened([], [_thing("Wolf", "Health", {"max_hp": 5})])
    s, k = d.studio, d.arcade.key
    s.select("wolf")
    forms.give_behaviour(d, "Drops items when defeated")
    drops = lambda: made(d, "Wolf")["behaviour_config"]["DropTable"]["drops"]  # noqa: E731
    beside(d, "Drops", "+ Item")
    d.type_into("item_search", "potion")
    d.button("+ Gold")
    assert drops() == [{"item_id": "healing_potion", "chance": 1.0}, {"gold": 5, "chance": 1.0}]
    d.type_into(f"{DROPS}_1_gold", "7")
    d.type_into(f"{DROPS}_0_from", "3")
    assert drops()[0] == {"item_id": "healing_potion", "chance": 1.0, "min_quantity": 3, "max_quantity": 3}, "the end follows"
    assert s.message == "It drops 3."
    d.type_into(f"{DROPS}_0_to", "2")
    assert 'It can\'t be from 3 to 2: type a "to" of 3 or more, or a smaller "from".' in panel(d) and drops()[0]["max_quantity"] == 3
    d.type_into(f"{DROPS}_0_from", "2")  # (and what waited is taken with it)
    assert drops()[0] == {"item_id": "healing_potion", "chance": 1.0, "min_quantity": 2, "max_quantity": 2}
    d.type_into(f"{DROPS}_0_chance", "12,5")
    assert drops()[0]["chance"] == 0.125
    for text in ("150", "-1", "often", "nan"):
        d.type_into(f"{DROPS}_0_chance", text)
        assert "The chance must be a number from 0 to 100, like 12.5." in panel(d) and drops()[0]["chance"] == 0.125
    d.type_into(f"{DROPS}_0_chance", "0")
    assert "A chance of 0 never drops." in panel(d)
    d.type_into(f"{DROPS}_0_chance", "100%")
    d.key(k.S, k.MOD_CTRL)
    with Game(d) as game:
        health = next(b for b in game.named("Wolf").mesh_behaviours_runtime if type(b).__name__ == "Health")
        health.apply_damage(99)
        game.step(10)
        assert game.named("Wolf") is None and (game.bag(), game.gold()) == ({"healing_potion": 2}, 7)
    beside(d, "Drops", "")
    assert drops() == [{"gold": 7, "chance": 1.0}] and s.project.is_dirty


def test_from_and_to_typed_box_after_box_are_what_was_typed(opened: Any) -> None:
    d = opened([], [_thing("Wolf", "DropTable", {"drops": [{"item_id": "old_key", "chance": 1.0}]})])
    s, k = d.studio, d.arcade.key
    _open(d, "Wolf", "Drops items when defeated")

    def click_and_type(box: str, text: str) -> None:
        rect = s._focusable[f"{DROPS}_0_{box}"].rect
        d.click(rect.x, rect.y)
        forms.types(d, text, over=True)

    for boxes, saved in (([("from", "3"), ("to", "5")], (3, 5)), ([("from", "6"), ("to", "9")], (6, 9)),
                         ([("to", "2"), ("from", "1")], (1, 2)), ([("to", "8"), ("from", "4")], (4, 8))):
        for box, text in boxes:  # (a click into the next box, no Enter between)
            click_and_type(box, text)
        d.key(k.ENTER)
        drop = made(d, "Wolf")["behaviour_config"]["DropTable"]["drops"][0]
        assert (drop["min_quantity"], drop["max_quantity"]) == saved and s.message == f"It drops {saved[0]} to {saved[1]}.", boxes
        assert (s._focusable[f"{DROPS}_0_from"].text, s._focusable[f"{DROPS}_0_to"].text) == tuple(map(str, saved))
    click_and_type("from", "7")
    click_and_type("to", "5")
    d.key(k.ENTER)
    assert any(t.startswith("It can't be from 7 to 5") for t in panel(d)) and s._focusable[f"{DROPS}_0_to"].text == "5"
    d.key(k.ESCAPE)


def test_buys_only_says_that_a_shop_buys_what_it_sells(opened: Any) -> None:
    d = opened([], [_thing("Shop", "Vendor", {"stock": [{"item_id": "old_key", "price": 4}], "sell_whitelist": ["old_key"]})])
    _open(d, "Shop", "Shopkeeper")
    d.button("> More settings", prefix=True)
    text = forms.scrolled(d)
    assert "A shop only buys what it also sells above, for part of that price." in text and not any("isn't for sale" in t for t in text)
    beside(d, "Buys only", "+ Another item")
    d.type_into("item_search", "potion")
    assert "Healing Potion isn't for sale here, so this shop won't buy it." in forms.scrolled(d)


def test_stock_and_loot_the_rows_cant_show_are_named_and_kept(opened: Any) -> None:
    stock = [{"item_id": "old_key", "price": "ten"}, {"item_id": "rusty_sword", "price": 4, "quantity": -1, "note": "x"}, "old_key"]
    drops = [{"item_id": "old_key", "gold": 3}, {"gold": 2, "min_quantity": 2}, {"item_id": "lost", "chance": 0.5, "quantity": 2, "note": "y"}]
    d = opened([], [_thing("Shop", "Vendor", {"stock": stock, "sell_whitelist": ["old_key"]}), _thing("Wolf", "DropTable", {"drops": drops}),
                    _thing("Odd", "DropTable", {"drops": {"item_id": "old_key"}})])
    s, room = d.studio, d.studio.project.root / START
    before = room.read_bytes()
    _open(d, "Shop", "Shopkeeper")
    assert panel(d).count("Made in the file, kept as it is") == 2 and "Rusty Sword" in panel(d)
    d.button("> More settings", prefix=True)
    assert {"Buys only", "Old Key"} <= set(forms.scrolled(d))
    _open(d, "Wolf", "Drops items when defeated")
    shown = panel(d)
    assert shown.count("Made in the file, kept as it is") == 2 and "50" in shown and shown.count("2") == 2
    assert "This names the item 'lost', but this project has no such item." in shown
    _open(d, "Odd", "Drops items when defeated")
    assert "Made in the file, kept as it is" in panel(d) and "+ Item" not in panel(d)
    assert not s.project.is_dirty and s.save() and room.read_bytes() == before
    _open(d, "Wolf", "Drops items when defeated")
    d.type_into(f"{DROPS}_2_to", "4")
    assert made(d, "Wolf")["behaviour_config"]["DropTable"]["drops"] == [
        *drops[:2], {"item_id": "lost", "chance": 0.5, "note": "y", "min_quantity": 2, "max_quantity": 4}]
    _open(d, "Shop", "Shopkeeper")
    d.type_into(f"{STOCK}_1_price", "6")
    beside(d, "Buys only", "+ Another item")
    d.type_into("item_search", "potion")
    assert made(d, "Shop")["behaviour_config"]["Vendor"] == {
        "stock": [stock[0], {**stock[1], "price": 6}, stock[2]], "sell_whitelist": ["old_key", "healing_potion"]}  # type: ignore[dict-item]
