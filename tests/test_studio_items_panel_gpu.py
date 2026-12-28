"""The Items panel of Mesh Studio (engine.studio_items) in a real hidden window: items made, changed, put in the room and
deleted with Studio's own clicks and typing (tests/_studio_forms.py), then picked up, drunk and worn. GL-gated
(MESH_GL_SMOKE=1, the gpu lane)."""

from __future__ import annotations

import json
import os
from typing import Any

import pytest

from engine import optional_arcade
from tests import _studio_forms as forms
from tests import test_studio_items_gpu as items_gpu
from tests._studio_forms import ITEMS, Game, made, panel

pytestmark = [pytest.mark.integration,  # (a real hidden window: the gpu lane runs this)
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens a real hidden window: the gpu lane runs this on MESH_GL_SMOKE=1"),
              pytest.mark.filterwarnings("ignore:UIInputText is now a UIStyledWidget:DeprecationWarning")]

opened = items_gpu.opened  # (Studio on a new project)
DAGGER = {"id": "dagger", "name": "Healing Dagger", "icon": None, "stackable": False, "max_stack": 1, "tags": ["weapon", "holy"],
          "effects": {"heal": 3, "damage": 4, "speed": 2}, "slot": "offhand", "blocks": ["armor"]}


def _item(d: Any, name: str) -> dict[str, Any] | None:
    return next((e for e in d.studio.project.data[ITEMS]["items"] if e["name"] == name), None)


def _new(d: Any, name: str, use: str) -> None:
    """The Objects tools, Items..., + New item, its name, what it is for: its form is open."""
    d.button("Objects")
    if not (d.studio.item_forms.listing() or d.studio.panel == "item"):
        d.button("Items...")
    if d.studio.panel == "item":
        d.button("< Items")
    d.button("+ New item")
    d.type_into("item_name", name)
    d.button(use)
    d.button("Make it")
    assert d.studio.panel == "item" and d.studio._focusable["item_called"].text == name


def _picture(d: Any) -> None:
    d.button("Choose picture...")
    d.button("sprites/starter_sign.png")
    assert d.studio.panel == "item"


def test_a_drink_and_a_sword_made_in_the_panel_are_found_drunk_and_worn(opened: Any) -> None:
    d = opened()
    s, k = d.studio, d.arcade.key
    _new(d, "Berry Juice", "Eat/drink")
    d.type_into("item_amount", "12")
    d.type_into("item_carry", "3")
    d.button("Put one in this room")
    assert "Choose a picture first: the player can't pick up what isn't drawn." in panel(d) and s.place_prefab is None
    _picture(d)
    d.type_into("item_called", "Blackberry Juice")
    juice = _item(d, "Blackberry Juice")
    assert juice is not None and (juice["id"], juice["effects"], juice["max_stack"], juice["icon"]) == (
        "berry_juice", {"heal": 12}, 3, "assets/sprites/starter_sign.png")
    d.button("Put one in this room")
    d.click(*forms.spot(d, 200, 200))
    pickup = made(d, "Blackberry Juice")
    assert pickup["behaviour_config"]["PickupCollectible"]["item_id"] == "berry_juice" and pickup["sprite"] == juice["icon"]
    d.key(k.Z, k.MOD_CTRL)
    assert all(e.get("name") != "Blackberry Juice" for e in s.project.scene()["entities"]), "one undo step"
    d.key(k.Y, k.MOD_CTRL)
    _new(d, "Long Sword", "Weapon")
    d.type_into("item_amount", "9")
    _picture(d)
    d.button("Put one in this room")
    d.click(*forms.spot(d, 420, 200))
    d.key(k.S, k.MOD_CTRL)
    saved = json.loads((s.project.root / ITEMS).read_text(encoding="utf-8"))["items"]
    assert [e["name"] for e in saved][-2:] == ["Blackberry Juice", "Long Sword"] and not s.project.is_dirty
    with Game(d) as game:
        game.use("Blackberry Juice")
        game.use("Long Sword")
        assert game.bag() == {"berry_juice": 1, "long_sword": 1}
        state = game.window.game_state_controller
        hero = game.window.scene_controller._find_player_sprite()
        health = next(b for b in hero.mesh_behaviours_runtime if type(b).__name__ == "Health")
        health.hp -= 20
        hurt, attack = health.hp, state.get_player_stats()["attack"]
        game.press(k.TAB)  # (the bag: the drink first, then the sword)
        game.press(k.ENTER)
        assert health.hp == hurt + 12 and "berry_juice" not in game.bag()
        game.press(k.E)
        assert state.get_equipment()["weapon"] == "long_sword" and state.get_player_stats()["attack"] == attack + 9
        game.press(k.TAB)


def test_an_item_still_used_isnt_deleted_and_an_unused_one_comes_back(opened: Any) -> None:
    d = opened([], [items_gpu._person("Smith", {"text": "Deal", "take_item": [{"id": "old_key", "count": 2}]})])
    s, k = d.studio, d.arcade.key
    d.button("Objects")
    d.button("Items...")
    d.button("Old Key")
    forms.resize(d, 480, 270)
    d.button("Delete")
    assert any(t.startswith("'Old Key' is still used in") for t in panel(d)), "scrolled into view in a small window"
    forms.resize(d, 1280, 720)
    assert {"Used in", "Start: Smith's answer", "Start: Smith asks for Old Key x2, but only 1 can be carried."} <= set(panel(d))
    d.button("Delete")
    assert any(t.startswith("'Old Key' is still used in: Start: Smith's answer. It wasn't removed") for t in panel(d))
    assert _item(d, "Old Key") is not None and not s.project.is_dirty
    d.button("< Items")
    d.button("Rusty Sword")
    assert "Used in: nothing yet" in panel(d)
    d.button("Delete")
    assert _item(d, "Rusty Sword") is None and s.item_forms.listing() and "Rusty Sword" not in panel(d)
    d.key(k.Z, k.MOD_CTRL)
    assert _item(d, "Rusty Sword") is not None and "Rusty Sword" in panel(d)
    d.button("Items...")
    assert s.panel == "inspect", "the button closes it again"


def test_a_change_of_use_says_first_what_it_takes_away(opened: Any) -> None:
    d = opened([DAGGER])
    s, k = d.studio, d.arcade.key
    before = (s.project.root / ITEMS).read_bytes()
    forms.resize(d, 480, 270)
    s.item_forms.open_items()
    d.type_into("item_search", "dagger")
    d.button("> More")
    text = forms.scrolled(d)
    assert "Its id, which never changes: dagger" in text and not any('"' in t or "{" in t for t in text)
    assert "Also in the file, kept: damage 4, speed 2, tag holy, blocks" in text
    d.button("Weapon")
    assert 'As "Weapon" it loses this: Heals 3, worn in: Offhand.' in forms.scrolled(d)
    d.button("Keep it as it is")
    assert not s.project.is_dirty and s.save() and (s.project.root / ITEMS).read_bytes() == before, "looked at, not changed"
    d.button("Weapon")
    d.button("Change it")
    dagger = _item(d, "Healing Dagger")
    want = {**DAGGER, "tags": ["holy", "equipment", "weapon"], "effects": {"damage": 4, "speed": 2}}
    del want["slot"]
    assert dagger == want
    d.button("Accessory")
    assert _item(d, "Healing Dagger")["slot"] == "accessory"  # type: ignore[index]
    for key, text_, why in (("item_called", "Old Key", "There is already an item called 'Old Key'"),
                            ("item_called", "", "An item needs a name."), ("item_amount", "strong", "Attack must be a number, like 5."),
                            ("item_carry", "0", "How many can be carried must be a whole number from 1")):
        d.type_into(key, text_)
        assert any(t.startswith(why) for t in panel(d)) and s._focusable[key].text == text_, (key, panel(d))
        d.key(k.ESCAPE)
        assert not any(t.startswith(why) for t in panel(d))
    d.key(k.ESCAPE)
    assert s.item_forms.listing(), "Esc: back to the list"


def test_pictures_can_be_left_without_losing_the_form(opened: Any) -> None:
    d = opened()
    s, k = d.studio, d.arcade.key
    _new(d, "Rope", "Just an item")
    d.button("Choose picture...")
    d.button("Cancel")
    assert s.panel == "item"
    d.button("Choose picture...")
    d.key(k.ESCAPE)
    assert s.panel == "item" and _item(d, "Rope")["icon"] is None  # type: ignore[index]
    _picture(d)
    assert _item(d, "Rope")["icon"] == "assets/sprites/starter_sign.png"  # type: ignore[index]
    d.button("No picture")
    assert _item(d, "Rope")["icon"] is None and s.panel == "item"  # type: ignore[index]
    for _ in range(3):  # (picture, picture, the item itself)
        d.key(k.Z, k.MOD_CTRL)
    assert "This item isn't there (it was undone, or deleted)." in panel(d)
    d.button("< Items")
    assert s.item_forms.listing() and "Rope" not in panel(d)
    d.button("Close")
    assert s.panel == "inspect"
