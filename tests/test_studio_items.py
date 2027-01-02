"""How Mesh Studio's item rows read and write what a room holds (engine.studio_items), and what ``set_choice`` and the item
warnings do for them. No window: the panels themselves are worked in tests/test_studio_items_gpu.py."""

from __future__ import annotations

import copy
import re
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
    alone = {"id": "key", "count": "2"}  # (one entry, not in a list)
    assert _set({"text": "a", "give_item": alone}, give_item=[alone, "rope"])["give_item"] == [alone, "rope"]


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


def test_openings_and_picture_changes_made_in_the_file_stay_beside_an_edited_one() -> None:
    scene = _scene({"text": "a"})
    graph = scene["entities"][0]["behaviour_config"]["Dialogue"]["dialogue"]
    graph["starts"] = [5, {"node": "root", "require_flags": ["met"], "note": "x"}, {"node": "gone"}]
    out = ops.set_start_rules(scene, "n", [*graph["starts"], {"node": "root", "require_flags": "late"}])
    assert out["entities"][0]["behaviour_config"]["Dialogue"]["dialogue"]["starts"] == [
        *graph["starts"], {"node": "root", "require_flags": ["late"], "forbid_flags": []}]
    with pytest.raises(ops.OpError, match="no line 'gone2'"):
        ops.set_start_rules(scene, "n", [{"node": "gone2"}])
    graph["starts"] = 5
    with pytest.raises(ops.OpError, match="openings are made in the file"):
        ops.set_start_rules(scene, "n", [{"node": "root"}])
    graph["nodes"] = [{"id": "root", "text": "Hi"}]  # (the game reads a list too; an edit would have replaced it)
    with pytest.raises(ops.OpError, match="without losing it"):
        ops.add_line(scene, "n", text="More")


def test_a_comma_is_a_decimal_point_and_a_thousand_is_never_guessed() -> None:
    from engine.studio_ui import typed_number

    for typed, means in (("2,5", "2.5"), (" -0,125 ", "-0.125"), (",5", "0.5"), ("12,5%", "12.5%"), ("1234,567", "1234.567"),
                         ("0,000", "0.000"), ("2.5", "2.5"), ("7", "7"), ("", ""), ("2.125", "2.125"),
                         ("0.000", "0.000"), ("1234.000", "1234.000"), ("1.0000", "1.0000"), (".5", ".5"),
                         ("auto", "auto"), ("1,2,3", "1,2,3"), ("nan", "nan")):
        assert typed_number(typed) == means, typed
    for typed in ("1,000", "12,500", "2,125", "1.000", "12.000", "-1,000", "-1.000", " 100.000 ", "1.000,5", "1,000.5", "1,000,000", "1.000.000", "1 000 000"):
        with pytest.raises(ValueError, match="write"):
            typed_number(typed)
    for typed, words in (("1.000", "1000 or 1"), ("1,500", "1500 or 1.5"), ("-100,000", "-100000 or -100"), ("+2,125", "+2125 or +2.125")):
        with pytest.raises(ValueError, match=re.escape(f"'{typed}' could be {words}: write one of those.")):
            typed_number(typed)


def test_every_box_of_studio_for_a_number_says_so() -> None:
    """The boxes made without ``number=True`` are these, for words (or several numbers): a new box for a number goes unnoticed
    otherwise, and refuses the comma that every other one takes."""
    import ast
    from pathlib import Path

    words = {"picker", "room_name", "room_label", "tileset_path", "tileset_name", "name", "water_colour", "water_deep", "water_sound", "says",
             "dlg_speaker", "line_text", "line_speaker", "choice_text", "choice_counters", "preview_flags", "self.box", "item_name",
             "quest_title", "quest_first_step", "template_name", "template_new",
             "light_rgb", "model_search", "model_path", "reimport_path", "f'model_import_{key}'", "key",
             "f'points_{behaviour}_{name}'", "f'param_{behaviour}_{name}'",  # (names, points and structured settings)
             "dlg_start", "choice_next", "line_next", "f'open_node_{i}'"}  # (a line's number)
    found = set()
    for path in sorted((Path(__file__).resolve().parents[1] / "engine").glob("studio*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "_field":
                given = {k.arg: k.value for k in node.keywords}
                if "number" not in given:
                    key = given["key"]
                    found.add(key.value if isinstance(key, ast.Constant) else ast.unparse(key))
    assert found == words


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
