"""How Mesh Studio's item rows read and write what a room holds (engine.studio_items), and what ``set_choice`` and the item
warnings do for them. No window: the panels themselves are worked in tests/test_studio_items_gpu.py."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from engine import optional_arcade
from engine import project_ops as ops

pytestmark = pytest.mark.fast
needs_gui = pytest.mark.skipif(not optional_arcade.has_arcade(), reason="engine.studio_items builds its rows with arcade.gui")


def _scene(choice: dict[str, Any]) -> dict[str, Any]:
    return {"name": "R", "schema_version": 1, "version": 1, "layers": [], "entities": [
        {"id": "n", "name": "N", "x": 0, "y": 0, "behaviours": ["Dialogue"], "behaviour_config": {
            "Dialogue": {"dialogue": {"start": "root", "nodes": {"root": {"text": "Hi", "choices": [choice]}}}}}}]}


def _set(choice: dict[str, Any], **fields: Any) -> dict[str, Any]:
    scene = _scene(choice)
    out = ops.set_choice(scene, "n", "root", 0, **fields)
    assert scene == _scene(choice), "the room given is not touched"
    return dict(ops.conversation(out["entities"][0])["nodes"]["root"]["choices"][0])


def test_set_choice_keeps_what_an_item_entry_holds_besides_and_entries_it_cant_read() -> None:
    had = {"text": "a", "give_item": ["rope", {"id": ""}, {"id": "key", "count": 1, "note": "brass"}]}
    new = ["rope", {"id": ""}, {"id": "key", "count": 2, "note": "brass"}, {"id": "axe", "count": 1}]
    assert _set(copy.deepcopy(had), give_item=new)["give_item"] == [*new[:3], "axe"]
    with pytest.raises(ops.OpError, match="needs an id"):  # (one the answer doesn't have already is refused, as ever)
        _set({"text": "a"}, give_item=new)
    with pytest.raises(ops.OpError, match="at least 1"):
        _set(had, give_item=[{"id": "rope", "count": 0}])
    assert "give_item" not in _set(had, give_item=[])


def test_an_emptied_counts_up_box_takes_the_counters_out() -> None:
    assert ops.counter_steps("") == {} and ops.counter_steps("fame+2, ") == {"fame": 2}
    assert "inc_counters" not in _set({"text": "a", "inc_counters": {"fame": 1}}, add_counters="")
    with pytest.raises(ops.OpError):
        ops.counter_steps("fame ++")


def test_an_answer_that_gives_more_than_can_be_carried_is_warned_about() -> None:
    items: list[dict[str, Any]] = [{"id": "axe", "name": "Axe"}, {"id": "log", "name": "Log", "stackable": True, "max_stack": 5}]
    uses = ops.item_uses({"r": _scene({"text": "a", "give_item": [{"id": "axe", "count": 2}, {"id": "log", "count": 5}]})}, {"r": "Room"})
    assert ops.item_warnings(items, uses) == ["Room: N gives Axe x2, but only 1 can be carried."]


def test_a_setting_written_beside_the_behaviour_or_on_the_object_is_found() -> None:
    inline = {"behaviours": [{"type": "DropTable", "params": {"drops": [{"gold": 1}]}}, "RewardChest"], "item_id": "axe",
              "behaviour_config": {"DropTable": {"drops": [{"gold": 2}]}, "RewardChest": {"item_id": "log"}}}
    assert ops.setting_in_file(inline, "DropTable", "drops") == [{"gold": 1}]
    assert ops.setting_in_file(inline, "RewardChest", "item_id") == "axe"
    assert ops.setting_in_file({"behaviours": ["DropTable"], "behaviour_config": {"DropTable": {"drops": [1]}}}, "DropTable", "drops") is None


@needs_gui
def test_a_row_reads_every_form_the_game_reads_and_changes_only_what_it_shows() -> None:
    from engine.behaviours.inventory_holder import InventoryHolder
    from engine.studio_items import ANSWER, CHEST, _list_of, _read, _with

    forms = ["axe", {"id": "axe", "count": 2}, {"item": "axe", "amount": 3, "x": 1}, {"item_id": "axe"}, ["axe", 2], 7, {"id": 5},
             {"id": "axe", "amount": "2"}]
    assert [_read(entry, CHEST) for entry in forms] == [("axe", 1), ("axe", 2), ("axe", 3), ("axe", 1), None, None, None, None]
    holder = InventoryHolder.__new__(InventoryHolder)
    for entry in forms[:4]:  # (what a row shows is what the game gives, before and after a change)
        game = lambda raw: [(held.item_id, held.amount) for held in holder._normalize_items([raw])]  # noqa: E731
        assert game(entry) == [_read(entry, CHEST)] and game(_with(entry, CHEST, "log")) == [("log", _read(entry, CHEST)[1])]  # type: ignore[index]
        assert game(_with(entry, CHEST, None, 9)) == [("axe", 9)]
    assert _with({"item": "axe", "amount": 3, "x": 1}, CHEST, "log") == {"item": "log", "amount": 3, "x": 1}
    assert _with({"id": "axe", "count": 2}, CHEST, None, 4) == {"id": "axe", "count": 4}
    assert (_with("axe", ANSWER, "log"), _with("axe", ANSWER, None, 2)) == ("log", {"id": "axe", "count": 2})
    assert _list_of({"axe": 2}, CHEST) == [{"id": "axe", "amount": 2}] and _list_of({"axe": 2}, ANSWER) is None
    assert _list_of(None, ANSWER) == [] and _list_of("axe", ANSWER) == ["axe"] and _list_of(5, ANSWER) is None


@needs_gui
def test_what_an_answer_costs_is_what_it_needs_and_takes_alike() -> None:
    from engine.studio_items import gold_cost

    cases: list[tuple[dict[str, Any], int, str]] = [({}, 0, ""), ({"require_counters": {"gold": 5}, "inc_counters": {"gold": -5}}, 5, ""),
             ({"inc_counters": {"gold": 5}}, 0, ""), ({"require_counters": {"fame": 5}}, 0, ""),
             ({"require_counters": {"gold": 5}}, 0, "needs 5 gold"), ({"inc_counters": {"gold": -5}}, 0, "changes gold by -5"),
             ({"require_counters": {"gold": 9}, "inc_counters": {"gold": -5}}, 0, "needs 9 gold and changes gold by -5"),
             ({"require_counters": {"gold": 1.5}, "inc_counters": {"gold": -1.5}}, 0, "needs 1.5 gold"),
             ({"require_counters": ["gold"]}, 0, "made in the file")]
    for choice, cost, said in cases:
        got, note = gold_cost(choice)
        assert got == cost and (said in note if said else note == ""), (choice, got, note)


@needs_gui
def test_a_shop_or_loot_row_shows_what_the_game_does_with_it() -> None:
    from engine.combat_model import drop_odds
    from engine.studio_items import drop_of, stock_of

    assert [stock_of(e) for e in ({"item_id": "axe"}, {"item_id": "axe", "price": 3.0, "quantity": -1},
                                  {"item_id": "axe", "price": 3, "quantity": 2, "x": 1})] == [("axe", 0, None), ("axe", 3, None), ("axe", 3, 2)]
    assert [stock_of(e) for e in ("axe", {}, {"item_id": "axe", "price": "3"}, {"item_id": "axe", "price": -1},
                                  {"item_id": "axe", "quantity": None}, {"item_id": "axe", "price": 1.5})] == [None] * 6
    shown: list[tuple[dict[str, Any], Any]] = [
        ({"item_id": "axe"}, ("axe", 100, 1, 1)), ({"item_id": "axe", "chance": 0.07, "quantity": 2}, ("axe", 7, 2, 2)),
        ({"item_id": "axe", "min_quantity": 3, "max_quantity": 1}, ("axe", 100, 3, 3)), ({"gold": 7, "chance": 0.5}, (7, 50, 1, 1)),
        ({"gold": 7, "item_id": "axe"}, None), ({"gold": 7, "max_quantity": 3}, None), ({}, None), ({"item_id": "axe", "chance": "x"}, None)]
    for entry, want in shown:
        assert drop_of(entry) == want, entry
        if want is not None:
            chance, low, high = drop_odds(entry)
            assert (chance * 100, low, high) == pytest.approx(want[1:]), "what the game rolls"
