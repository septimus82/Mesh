"""The Items panel of Mesh Studio (engine.studio_items) in a real hidden window: items made, changed, put in the room and
deleted with Studio's own clicks and typing (tests/_studio_forms.py), then picked up, drunk and worn. GL-gated
(MESH_GL_SMOKE=1, the gpu lane)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from engine import optional_arcade, paths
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
    d.type_into("item_amount", "2,5")
    assert _item(d, "Healing Dagger")["effects"]["damage"] == 2.5  # type: ignore[index]
    d.type_into("item_amount", "4")
    for key, text_, why in (("item_called", "Old Key", "There is already an item called 'Old Key'"),
                            ("item_called", "", "An item needs a name."), ("item_amount", "strong", "Attack must be a number, like 2.5."),
                            ("item_carry", "0", "How many can be carried must be a whole number from 1")):
        d.type_into(key, text_)
        assert any(t.startswith(why) for t in panel(d)) and s._focusable[key].text == text_, (key, panel(d))
        d.key(k.ESCAPE)
        assert not any(t.startswith(why) for t in panel(d))
    d.key(k.ESCAPE)
    assert s.item_forms.listing(), "Esc: back to the list"


def _armed(d: Any, item: str) -> None:
    """The item's form open, "Put one in this room" clicked: a click on the map would place it."""
    s = d.studio
    if not s.item_forms.listing():
        s.item_forms.open_items()
    d.type_into("item_search", item)
    d.button("Put one in this room")
    assert s.place_prefab is not None and "Esc cancels" in s.message


def test_leaving_the_item_in_any_way_ends_putting_one_in_the_room(opened: Any) -> None:
    d = opened([{"id": "gem", "name": "Gem", "icon": "assets/sprites/starter_sign.png", "stackable": True, "max_stack": 9}])
    s, k = d.studio, d.arcade.key
    before = len(s.project.scene()["entities"])
    ways = {"Esc": lambda: d.key(k.ESCAPE), "< Items": lambda: d.button("< Items"), "the button": lambda: d.button("Items..."),
            "Close": lambda: (d.button("< Items"), d.button("Close")), "another tab": lambda: d.button("Terrain"),
            "Flags": lambda: d.button("Flags"), "Lighting": lambda: d.button("Lighting..."), "the picture browser": lambda: d.button("Choose picture..."),
            "undo": lambda: d.key(k.Z, k.MOD_CTRL), "Delete": lambda: d.button("Delete")}
    for name, leave in ways.items():
        d.button("Objects")
        s.project.add_item(f"Rock {name}") if name == "undo" else None
        _armed(d, "gem")
        leave()
        assert s.place_prefab is None and "Click on the map" not in s.message, (name, s.message)
        if name in ("Esc", "another tab", "Flags", "Lighting", "the button"):
            assert s.message == "Not placed.", (name, s.message)
        if name == "Esc":
            assert s.panel == "item"  # (that first; the next one leaves the item)
        d.click(*forms.spot(d, 230, 230))
        assert len(s.project.scene()["entities"]) == before, f"{name}: placed all the same"
        s.panel = "inspect"
        s._rebuild()
    assert _item(d, "Gem") is None
    d.key(k.Z, k.MOD_CTRL)
    _armed(d, "gem")
    s.project.undo()  # (gone some other way: nothing is placed that isn't there)
    s.project.remove_item("gem")
    s._after_change()
    d.click(*forms.spot(d, 230, 230))
    assert s.place_prefab is None and len(s.project.scene()["entities"]) == before


def test_an_item_ready_to_be_placed_is_placed_as_it_is_now_or_not(opened: Any) -> None:
    sign, other = "assets/sprites/starter_sign.png", "assets/sprites/starter_villager.png"
    d = opened([{"id": "gem", "name": "Gem", "icon": sign}, {"id": "rag", "name": "Rag", "icon": "assets/sprites/gone.png"}])
    s = d.studio
    _armed(d, "gem")
    d.type_into("item_called", "Ruby")
    s.project.set_item("gem", picture=other)  # (as an AI's edit does, the form open)
    s._after_change()
    d.click(*forms.spot(d, 230, 230))
    assert made(d, "Ruby")["sprite"] == other and s.message.startswith("Placed Ruby."), "its name and picture as they are now"
    s.item_forms.open_items()
    d.type_into("item_search", "ruby")
    d.button("Put one in this room")
    d.button("No picture")
    assert s.place_prefab is None, "nothing to draw it with any more"
    before = len(s.project.scene()["entities"])
    d.click(*forms.spot(d, 330, 230))
    assert len(s.project.scene()["entities"]) == before
    s.item_forms.open_items()
    forms.types(d, "rag", over=True)
    d.key(d.arcade.key.ENTER)
    assert "Its picture isn't in the project any more (assets/sprites/gone.png): choose another." in panel(d)
    d.button("Put one in this room")
    assert s.place_prefab is None and "Choose a picture first: the player can't pick up what isn't drawn." in panel(d)


def test_the_list_is_found_again_as_it_was_left(opened: Any) -> None:
    d = opened(items_gpu.MANY)
    s = d.studio
    s.item_forms.open_items()
    forms.types(d, "thing")
    d.button("Thing 30")
    scroll = s.item_forms.last[1]
    d.button("< Items")
    assert scroll > 0 and (s._focusable["item_search"].text, s.panel_scroll) == ("thing", scroll) and "Thing 30" in panel(d)
    s.item_forms.open_items()  # (closed, and opened anew)
    s.item_forms.open_items()
    d.type_into("item_search", "thing 07")
    d.button("< Items")
    assert s._focusable["item_search"].active and s._focusable["item_search"].text == "thing 07", "typing goes on in the search"


def test_a_damaged_room_is_said_and_ends_nothing(opened: Any) -> None:
    from hd2d_studio_demo import WORLD

    d = opened()
    s, root = d.studio, d.studio.project.root
    world = json.loads((root / WORLD).read_text(encoding="utf-8"))
    for key, text in (("village", '{"name": '), ("moor", "[1]")):
        path = f"packs/core_regions/scenes/{key}.json"
        world["scenes"][key] = {**world["scenes"]["start"], "label": key.title(), "path": path}
        (root / path).write_text(text, encoding="utf-8")
    s.project.world["scenes"].update(world["scenes"])
    s._rebuild()
    s.item_forms.open_items()
    d.button("Old Key")
    assert {"Village: can't be read", "Moor: can't be read"} <= set(panel(d))
    d.button("Delete")
    assert any(t.startswith("It wasn't removed: Moor, Village can't be read") for t in panel(d)), panel(d)
    assert _item(d, "Old Key") is not None
    d.button("Flags")
    assert s.panel == "flags"
    d.button("Rooms")
    for name in ("Village", "Moor"):
        d.button(name)
        path = f"packs/core_regions/scenes/{name.lower()}.json"
        assert s.project.current == "start" and not s.message_ok and s.message == (
            f"The room {name} can't be read. It was left as it is: repair or restore {path}. Still editing Start.")
    assert (root / "packs/core_regions/scenes/village.json").read_text(encoding="utf-8") == '{"name": '


def test_an_item_put_on_a_terrace_stands_there(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.project_scaffold import create_project

    monkeypatch.setenv("MESH_STUDIO_NO_AI_BRIDGE", "1")
    create_project(tmp_path / "high", "high", "hd2d_rpg")
    doc = json.loads((tmp_path / "high" / ITEMS).read_text(encoding="utf-8"))
    doc["items"][0]["icon"] = "assets/sprites/starter_sign.png"
    (tmp_path / "high" / ITEMS).write_text(json.dumps(doc), encoding="utf-8")
    d = forms.studio(tmp_path / "high")
    try:
        s = d.studio
        world = d.window.hd2d_world
        x, y, height = next((x / 2, y / 2, h) for y in range(4, 120) for x in range(4, 120)
                            for h, _surface in world.heights_at(x / 2, y / 2)
                            if h > 1.0 and all(any(abs(h - other) < 0.01 for other, _s in world.heights_at(x / 2 + dx, y / 2 + dy))
                                               for dx in (-1.5, 1.5) for dy in (-1.5, 1.5)))
        _armed(d, doc["items"][0]["name"])
        assert s.hd2d.camera is not None
        s.hd2d.camera.target = (x, y, height)
        d.advance(2)
        d.click(*d.screen((x, y, height)))
        placed = s._entity(s.selected)
        assert placed is not None and placed["behaviour_config"]["PickupCollectible"]["item_id"] == doc["items"][0]["id"], s.message
        assert placed["elevation"] == pytest.approx(height * 32, abs=2)
    finally:
        d.close()
        paths._project_changed()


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
