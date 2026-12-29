"""Items picked, never typed as ids, in Mesh Studio (engine.studio_items), in a real hidden window: what a conversation's
answer takes, gives, costs and asks for, a pickup's item, a chest's, the conversation tester; made with Studio's own clicks
and typing (tests/_studio_forms.py), then played. GL-gated (MESH_GL_SMOKE=1, the gpu lane)."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from engine import optional_arcade, paths
from engine import project_ops as ops
from tests import _studio_forms as forms
from tests._studio_forms import ITEMS, START, Game, beside, made, panel

pytestmark = [pytest.mark.integration,  # (a real hidden window: the gpu lane runs this)
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens a real hidden window: the gpu lane runs this on MESH_GL_SMOKE=1"),
              pytest.mark.filterwarnings("ignore:UIInputText is now a UIStyledWidget:DeprecationWarning")]

REFUSED = "How many must be a whole number from 1 to 1,000,000, like 5."
MANY = [{"id": f"thing_{i}", "name": f"Thing {i:02}", "icon": None, "stackable": True, "max_stack": 9} for i in range(40)]
ODD = {"text": "Odd", "take_item": 5, "give_item": ["old_key", {"id": ""}, {"id": "healing_potion", "count": 2, "note": "keep"}],
       "require_counters": {"gold": 50, "fame": 3}, "inc_counters": {"gold": -20}}


@pytest.fixture
def opened(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """``opened(items, entities)``: Studio on a new project with these beside the starter's own."""
    monkeypatch.setenv("MESH_STUDIO_NO_AI_BRIDGE", "1")
    monkeypatch.setenv("MESH_SAVE_DIR", str(tmp_path / "saves"))
    running: list[Any] = []

    def go(*args: Any) -> Any:
        running.append(forms.studio(forms.project(tmp_path / "game", *args)))
        return running[-1]

    yield go
    for d in running:
        d.close()
    paths._project_changed()  # (Studio's items were the game's item database)


def _answer(d: Any) -> dict[str, Any]:
    return dict(made(d, "Guide")["behaviour_config"]["Dialogue"]["dialogue"]["nodes"]["root"]["choices"][0])


def _guide_with_an_answer(d: Any) -> None:
    d.click(*forms.spot(d, 320, 128))
    d.type_into("says", "Five pelts for this sword.")
    d.button("1. Five", prefix=True)
    d.button("+ Choice")
    d.type_into("choice_text", "Here they are")


def _person(name: str, choice: dict[str, Any]) -> dict[str, Any]:
    return {"id": name.lower(), "name": name, "tag": "npc", "x": 400, "y": 240, "behaviours": ["Dialogue"], "behaviour_config": {
        "Dialogue": {"dialogue": {"speaker": name, "start": "root", "nodes": {"root": {"text": "Hi", "choices": [choice]}}}}}}


def test_five_pelts_for_a_sword_made_by_clicks_undone_saved_and_played(opened: Any) -> None:
    d = opened()
    s, k = d.studio, d.arcade.key
    _guide_with_an_answer(d)
    d.button("+ Choice")
    d.type_into("choice_text", "Later")
    d.button("  a) Here", prefix=True)
    # an item nobody made yet, typed where it is asked for: made and used there, one undo step
    beside(d, "Takes", "+ Item")
    forms.types(d, "Wolf Pelt")
    d.button('+ Make "Wolf Pelt"')
    d.button("Make it")
    assert s.message == "New item: Wolf Pelt. Up to 99 can be carried." and _answer(d)["take_item"] == ["wolf_pelt"]
    d.key(k.Z, k.MOD_CTRL)
    assert "take_item" not in _answer(d) and [e["name"] for e in s.project.data[ITEMS]["items"]][-1] == "Old Key"
    d.key(k.Y, k.MOD_CTRL)
    d.type_into("choice_take_item_0", "5")
    beside(d, "Gives", "+ Item")
    d.type_into("item_search", "sword")  # (Enter: the first one listed)
    d.type_into("choice_gold", "50")
    beside(d, "Must have", "+ Item")
    d.button("Old Key")
    want = {"text": "Here they are", "take_item": [{"id": "wolf_pelt", "count": 5}], "give_item": ["rusty_sword"],
            "require_counters": {"gold": 50}, "inc_counters": {"gold": -50}, "require_items": ["old_key"]}
    assert _answer(d) == want
    d.key(k.Z, k.MOD_CTRL)
    d.key(k.Z, k.MOD_CTRL)
    assert _answer(d) == {key: want[key] for key in ("text", "take_item", "give_item")}
    d.key(k.Y, k.MOD_CTRL)
    d.key(k.Y, k.MOD_CTRL)
    # where they come from: a pickup and a treasure chest
    forms.place(d, "Empty object", (200, 200), "Pelts")
    forms.give_behaviour(d, "Can be picked up")
    assert "It has no picture, so the player can't use it: choose one under Look." in panel(d)
    d.button("Look")
    d.button("Choose picture...")
    d.button("sprites/starter_sign.png")
    d.button("Behaviours")
    d.button("Choose an item...")
    d.button("Wolf Pelt")
    d.type_into("param_PickupCollectible_item_id", "5")
    pickup = made(d, "Pelts")["behaviour_config"]["PickupCollectible"]
    assert (pickup["item_id"], pickup["item_amount"]) == ("wolf_pelt", 5)
    forms.place(d, "Empty object", (450, 200), "Chest", "sprites/starter_sign.png")
    forms.give_behaviour(d, "Treasure chest")
    d.button("Choose an item...")
    d.button("Old Key")
    d.type_into("param_RewardChest_gold", "60")
    d.key(k.S, k.MOD_CTRL)
    root = s.project.root
    assert not s.project.is_dirty and json.loads((root / ITEMS).read_text(encoding="utf-8"))["items"][-1]["name"] == "Wolf Pelt"
    with Game(d) as game:
        game.use("Guide")
        assert game.answers() == {"Here they are": False, "Later": True}, "greyed: nothing in the bag yet"
        game.answer("Later")
        game.use("Pelts")
        game.use("Chest")
        assert (game.bag(), game.gold()) == ({"old_key": 1, "wolf_pelt": 5}, 60)
        game.use("Guide")
        assert game.answers() == {"Here they are": True, "Later": True}
        game.answer("Here they are")
        assert (game.bag(), game.gold()) == ({"old_key": 1, "rusty_sword": 1}, 10), "the key is only shown, the rest is paid"
    assert not s.project.is_dirty


def test_the_picker_searches_as_you_type_scrolls_and_goes_back_step_by_step(opened: Any) -> None:
    d = opened(MANY + [{"id": "key_2", "name": "Old Key", "icon": "assets/sprites/starter_sign.png"}])
    s, k = d.studio, d.arcade.key
    _guide_with_an_answer(d)
    beside(d, "Gives", "+ Item")
    where = s.item_forms.pick["scroll"]
    assert s.panel == "pick_item" and s._panel_more[1] > 10 and "Thing 00" in panel(d) and "Thing 39" not in panel(d)
    d.button("Thing 39")  # (found with the wheel, as a person would)
    assert _answer(d)["give_item"] == ["thing_39"] and (s.panel, s.panel_scroll) == ("inspect", where), "back where it was"
    beside(d, "Gives", "Thing 39")  # (another instead)
    box = s._focusable["item_search"]
    for letter in "ld k":
        forms.types(d, letter)
    assert s._focusable["item_search"] is box and box.active and box.text == "ld k", "the box stays the one typed in"
    shown = panel(d)
    assert "Old Key (old_key)" in shown and "Old Key (key_2)" in shown and "Thing 00" not in shown, "two of one name are told apart"
    assert [path for _space, path in s._thumbs if "starter_sign" in path], "its picture"
    d.key(k.ESCAPE)  # (out of the box)
    d.button("+ New item")
    assert s._focusable["item_name"].text == "ld k"
    d.key(k.ESCAPE)
    d.key(k.ESCAPE)  # (out of the new item, back to the list)
    assert s.panel == "pick_item" and "item_search" in s._focusable
    d.key(k.ESCAPE)
    d.key(k.ESCAPE)
    assert s.panel == "inspect" and _answer(d)["give_item"] == ["thing_39"] and s.project.can_undo()


def test_a_new_items_name_is_refused_beside_it_and_nothing_is_made(opened: Any) -> None:
    d = opened()
    s = d.studio
    _guide_with_an_answer(d)
    beside(d, "Takes", "+ Item")
    d.button("+ New item")
    d.button("Weapon")
    for name, why in (("Old Key", "There is already an item called 'Old Key'; give this one another name."),
                      (" ", "An item needs a name.")):
        d.type_into("item_name", name)
        assert why in panel(d) and s._focusable["item_name"].text == name
        d.button("Make it")
        assert s.panel == "pick_item" and why in panel(d) and not s.message_ok
        assert len(s.project.data[ITEMS]["items"]) == 3 and "take_item" not in _answer(d)
    d.type_into("item_name", "Iron Sword")
    d.button("Make it")
    entry = s.project.data[ITEMS]["items"][-1]
    assert (entry["id"], entry["effects"], entry["max_stack"]) == ("iron_sword", {"damage": 5}, 1)
    assert _answer(d)["take_item"] == ["iron_sword"]


def test_a_number_that_cant_work_is_refused_beside_its_box_and_stays_to_correct(opened: Any) -> None:
    d = opened()
    s, k = d.studio, d.arcade.key
    _guide_with_an_answer(d)
    forms.resize(d, 480, 270)  # (the smallest window Mesh allows: everything is reached by scrolling)
    beside(d, "Takes", "+ Item")
    d.type_into("item_search", "key")
    for text in ("none", "0", "-2", "1.5", ""):
        d.type_into("choice_take_item_0", text)
        assert REFUSED in panel(d) and s._focusable["choice_take_item_0"].text == text, text
        assert s._focusable["choice_take_item_0"].active, "still the box typed in"
    assert _answer(d)["take_item"] == ["old_key"]
    d.key(k.S, k.MOD_CTRL)
    assert s.message.startswith("Not saved.") and s.project.is_dirty
    d.key(k.ESCAPE)
    assert REFUSED not in panel(d) and s._focusable["choice_take_item_0"].text == "1", "Esc puts back what it was"
    d.type_into("choice_take_item_0", "3")
    assert _answer(d)["take_item"] == [{"id": "old_key", "count": 3}]
    assert "This answer asks for Old Key x3, but only 1 can be carried." in forms.scrolled(d), "odd, so said; not refused"
    d.type_into("choice_gold", "a lot")
    assert any(line.startswith("What it costs must be a whole number from 0") for line in panel(d))
    d.type_into("choice_gold", "")
    beside(d, "Takes", "")
    assert _answer(d) == {"text": "Here they are"}


def test_a_refused_box_typed_back_to_what_it_was_is_no_longer_refused(opened: Any) -> None:
    d = opened()
    s, k = d.studio, d.arcade.key
    _guide_with_an_answer(d)
    beside(d, "Takes", "+ Item")
    d.type_into("item_search", "key")
    d.key(k.S, k.MOD_CTRL)

    def saved_and_played() -> None:
        d.key(k.S, k.MOD_CTRL)
        assert s.message == "Nothing to save.", s.message
        with Game(d):
            pass

    d.type_into("choice_take_item_0", "five")
    assert REFUSED in panel(d)
    d.type_into("choice_take_item_0", "1")  # (what the row started with)
    assert REFUSED not in panel(d) and s.message_ok and s._focusable["choice_take_item_0"].text == "1"
    saved_and_played()
    d.type_into("choice_take_item_0", "five")
    beside(d, "Takes", "+ Another item")  # (that waits; typed back, it goes on)
    assert s.panel == "inspect"
    d.type_into("choice_take_item_0", "1")
    beside(d, "Takes", "+ Another item")
    assert s.panel == "pick_item"
    d.key(k.ESCAPE)
    d.key(k.ESCAPE)
    assert s._focusable["choice_take_item_0"].text == "1" and REFUSED not in panel(d)
    saved_and_played()
    # a box that says why only in the status line: the same
    d.button("Look")
    for text in ("big", "1"):
        d.type_into("look_scale", text)
    assert s.message_ok
    s._rebuild()
    assert s._focusable["look_scale"].text == "1"
    saved_and_played()
    d.type_into("name", "")
    assert not s.message_ok
    d.type_into("name", "Guide")
    s._rebuild()
    assert s._focusable["name"].text == "Guide"
    saved_and_played()


def test_what_the_file_holds_in_another_way_is_named_and_kept(opened: Any) -> None:
    things = [{"id": name, "name": name.title(), "x": 40 * i + 100, "y": 300, "behaviours": [behaviour], "behaviour_config": config}
              for i, (name, behaviour, config) in enumerate([
                  ("bag", "InventoryHolder", {"InventoryHolder": {"items": ["old_key", {"item": "healing_potion", "amount": 2, "x": 1}, 7]}}),
                  ("hand", "PickupCollectible", {"PickupCollectible": {"item": "old_key"}}),
                  ("inline", {"type": "PickupCollectible", "params": {"item_id": "old_key"}}, {}),
                  ("chest", "RewardChest", {"RewardChest": {"item_id": "lost_ring"}})])]
    d = opened([], [_person("Odd", ODD), _person("Five", {"text": "Go", "require_counters": 5, "inc_counters": [1]}), *things])
    s, k, room = d.studio, d.arcade.key, d.studio.project.root / START
    before = room.read_bytes()
    said = {}
    for name, label in (("bag", "Carries items"), ("hand", "Can be picked up"), ("inline", "Can be picked up"), ("chest", "Treasure chest")):
        s.select(name)
        d.button("Behaviours")
        d.button("> " + label)
        said[name] = panel(d)
    assert said["bag"].count("Made in the file, kept as it is") == 1 and "Healing Potion" in said["bag"]
    assert any(t.startswith("It gives Old Key: made in the file") for t in said["hand"]) and "Choose an item..." in said["hand"]
    assert "Item: made in the file, kept as it is." in said["inline"] and "Choose an item..." not in said["inline"]
    assert "This chest names the item 'lost_ring', but this project has no such item." in said["chest"]
    s.select("five")
    d.button("1. Hi", prefix=True)
    d.button("  a) Go", prefix=True)
    assert "Counts up: made in the file, kept as it is. What you type there replaces it." in forms.scrolled(d)
    d.button("Test conversation")
    d.button("Go")
    d.button("Back to editing")
    s.select("odd")
    d.button("1. Hi", prefix=True)
    d.button("  a) Odd", prefix=True)
    text = forms.scrolled(d)
    assert "Made in the file, kept as it is" in text and "It also needs fame 3 (made in the file, kept as it is)." in text
    assert any(t.startswith("It needs 50 gold and changes gold by -20 (set in the file or under Counts up)") for t in text)
    assert not s.project.is_dirty and s.save() and room.read_bytes() == before, "looked at, not a byte different"
    # one of its rows changed: every other entry, and what else that one holds, stays
    d.type_into("choice_give_item_2", "3")
    odd = made(d, "Odd")["behaviour_config"]["Dialogue"]["dialogue"]["nodes"]["root"]["choices"][0]
    assert odd == {**ODD, "give_item": ["old_key", {"id": ""}, {"id": "healing_potion", "count": 3, "note": "keep"}]}
    s.select("bag")
    d.button("Behaviours")
    d.button("> Carries items")
    d.type_into("param_InventoryHolder_items_1", "4")
    assert made(d, "Bag")["behaviour_config"]["InventoryHolder"]["items"] == [
        "old_key", {"item": "healing_potion", "amount": 4, "x": 1}, 7]
    d.key(k.Z, k.MOD_CTRL)
    d.key(k.Z, k.MOD_CTRL)
    assert not s.project.is_dirty


def test_a_damaged_items_file_is_said_and_never_replaced(opened: Any) -> None:
    d = opened([], [_person("Odd", {"text": "Deal", "give_item": "rusty_sword"})])
    s, k, file = d.studio, d.arcade.key, d.studio.project.root / ITEMS
    file.write_bytes(b'{"items": [')
    s.select("odd")
    d.button("1. Hi", prefix=True)
    d.button("  a) Deal", prefix=True)
    assert "rusty_sword" in panel(d) and not any("no such item" in t for t in forms.scrolled(d)), "nothing is known against it"
    beside(d, "Gives", "+ Another item")
    assert any(t.startswith("assets/data/items.json can't be used as it is") for t in panel(d))
    d.button("+ New item")
    d.type_into("item_name", "Rope")
    d.button("Make it")
    assert s.panel == "pick_item" and any("items.json can't be used" in t for t in panel(d)) and not s.project.is_dirty
    d.key(k.ESCAPE)
    d.key(k.ESCAPE)
    d.key(k.ESCAPE)
    d.key(k.ESCAPE)
    assert s.panel == "inspect" and file.read_bytes() == b'{"items": ['


def test_a_refused_pick_goes_back_with_the_reason_and_the_list_is_never_dead(opened: Any) -> None:
    d = opened()
    s, k = d.studio, d.arcade.key
    forms.place(d, "Empty object", (200, 200), "Chest")
    forms.give_behaviour(d, "Treasure chest")
    d.button("Choose an item...")
    d.key(k.ESCAPE)  # (out of the search box)
    while any(e.get("name") in ("Chest", "Object") for e in s.project.scene()["entities"]):
        d.key(k.Z, k.MOD_CTRL)
    d.button("Old Key")
    assert s.panel == "inspect" and "There is no object" in s.message and not s.message_ok
    assert "Old Key" not in panel(d) and "Nothing selected" in panel(d), "the list is gone with it"
    # the item that is there already: no undo step that changes nothing
    _guide_with_an_answer(d)
    beside(d, "Takes", "+ Item")
    d.button("Old Key")
    before = s.project.revision
    beside(d, "Takes", "Old Key")
    d.button("Old Key")
    assert s.project.revision == before and _answer(d)["take_item"] == ["old_key"] and s.panel == "inspect"


def test_a_comma_is_a_decimal_point_in_studios_number_boxes(opened: Any) -> None:
    d = opened()
    s, k = d.studio, d.arcade.key
    _guide_with_an_answer(d)
    d.type_into("choice_gold", "1,000")
    assert "'1,000' could be 1000 or 1: write one of those." in panel(d) and "require_counters" not in _answer(d)
    d.type_into("choice_gold", "1000")
    assert _answer(d)["require_counters"] == {"gold": 1000}
    d.button("Look")
    d.type_into("look_scale", "2,5")
    assert made(d, "Guide")["scale"] == 2.5 and s._focusable["look_scale"].text == "2.5"
    d.type_into("look_scale", "2,125")
    assert made(d, "Guide")["scale"] == 2.125, "the same as 2.125"
    d.type_into("look_scale", "2.5")
    d.type_into("look_scale", "3.000")
    assert not s.message_ok and made(d, "Guide")["scale"] == 2.5 and s._focusable["look_scale"].text == "3.000", "kept to correct"
    d.key(k.ESCAPE)


def test_counts_up_leaves_the_gold_cost_to_its_own_box(opened: Any) -> None:
    d = opened()
    s = d.studio
    _guide_with_an_answer(d)
    s._edit(lambda room: ops.set_choice(room, s.selected, "root", 0, require_counters={"fame": 3}))
    d.type_into("choice_gold", "20")
    assert _answer(d)["require_counters"] == {"fame": 3, "gold": 20}, "what else it needs stays"
    s._edit(lambda room: ops.set_choice(room, s.selected, "root", 0, require_counters={"gold": 20}))
    d.type_into("choice_counters", "graves, fame+2")
    assert _answer(d)["inc_counters"] == {"graves": 1, "fame": 2, "gold": -20} and _answer(d)["require_counters"] == {"gold": 20}
    assert s._focusable["choice_counters"].text == "graves, fame+2", "the gold is said once, in its own box"
    d.type_into("choice_counters", "gold+5")
    assert s.message.startswith("What it costs in gold is set in Costs gold.") and _answer(d)["inc_counters"]["gold"] == -20
    d.type_into("choice_counters", "")
    d.type_into("choice_gold", "")
    assert _answer(d) == {"text": "Here they are"}
    d.type_into("choice_counters", "gold+5")
    d.type_into("choice_gold", "3")
    assert "This answer gives 5 gold (under Counts up). Take that out first." in panel(d) and _answer(d)["inc_counters"] == {"gold": 5}


def test_the_tester_follows_items_and_gold_by_name(opened: Any) -> None:
    d = opened([], [_person("Smith", {"text": "Deal", "take_item": [{"id": "old_key", "count": 2}], "give_item": "rusty_sword",
                                      "require_counters": {"gold": 5}, "inc_counters": {"gold": -5}})])
    s = d.studio
    before = s.project.scene()
    s.select("smith")
    d.button("Test conversation")
    assert "Needs Old Key x2, 5 gold." in panel(d)
    beside(d, "Pretend items", "+ Item")
    d.button("Old Key")
    d.type_into("preview_items_0", "2")
    d.type_into("preview_gold", "7")
    assert not any(t.startswith("Needs") for t in panel(d))
    d.button("Deal")
    d.button("Restart")
    shown = panel(d)
    assert "Rusty Sword" in shown and "Old Key" not in shown and "Needs Old Key x2, 5 gold." in shown and s.preview["counters"] == {"gold": 2}
    assert s.project.scene() == before and not s.project.is_dirty, "only pretended"
