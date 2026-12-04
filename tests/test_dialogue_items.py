"""E22 (#806): dialogue choices that give and take items (``give_item``, ``take_item``) and need them (``require_items``)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from engine.behaviours.dialogue import Dialogue
from engine.inventory import get_or_create_inventory, parse_item_specs
from tests.test_dialogue_interaction import DummyEntity, DummyWindow

pytestmark = pytest.mark.fast


class _Window(DummyWindow):
    def __init__(self) -> None:
        super().__init__()
        self.game_state = SimpleNamespace(values={}, flags={})
        self.toasts: list[str] = []
        self.player_hud = SimpleNamespace(enqueue_toast=lambda text, seconds=4.0: self.toasts.append(text))


def _talk(choices: list[dict[str, Any]]) -> tuple[Dialogue, _Window]:
    window = _Window()
    entity = DummyEntity("Trader", [])
    entity.mesh_entity_data = {"dialogue": {"start": "root", "once": False, "nodes": {"root": {"text": "Well?", "choices": choices}}}}
    dialogue = Dialogue(entity, window)
    assert dialogue._start_dialogue(trigger="interact")
    return dialogue, window


def _pick(dialogue: Dialogue, window: _Window, choice_id: str) -> None:
    dialogue._handle_submitted_choice({"id": choice_id})


def _disabled(window: _Window) -> dict[str, bool]:
    return {c["id"]: c["disabled"] for c in window.dialogue_box.get_current_entry()["choices"]}


def _inv(window: _Window) -> Any:
    return get_or_create_inventory(window.game_state.values)


def test_give_item_adds_it_and_toasts_the_item_name() -> None:
    dialogue, window = _talk([{"id": "a", "text": "Take", "give_item": "healing_potion", "end": True}])
    _pick(dialogue, window, "a")
    assert _inv(window).get_count("healing_potion") == 1
    assert window.toasts == ["Received: Healing Potion"]


def test_counts_default_to_one_and_a_list_of_objects_works() -> None:
    dialogue, window = _talk([{"id": "a", "text": "Take", "end": True,
                               "give_item": [{"id": "healing_potion", "count": 3}, "supply_crate"]}])
    _pick(dialogue, window, "a")
    assert _inv(window).get_count("healing_potion") == 3 and _inv(window).get_count("supply_crate") == 1
    assert window.toasts == ["Received: Healing Potion x3", "Received: Supply Crate"]


def test_require_items_greys_the_choice_until_held_then_take_item_spends_it() -> None:
    dialogue, window = _talk([{"id": "give", "text": "Take", "give_item": "healing_potion", "next": "root"},
                              {"id": "swap", "text": "Hand over", "require_items": "healing_potion",
                               "take_item": "healing_potion", "end": True}])
    assert _disabled(window) == {"give": False, "swap": True}
    _pick(dialogue, window, "swap")  # (not held: refused, as a flag-gated choice is)
    assert window.toasts == [] and dialogue._active
    _pick(dialogue, window, "give")
    assert _disabled(window) == {"give": False, "swap": False}
    _pick(dialogue, window, "swap")
    assert _inv(window).get_count("healing_potion") == 0
    assert window.toasts == ["Received: Healing Potion", "Handed over: Healing Potion"]


def test_take_item_never_goes_below_zero_and_takes_what_is_held() -> None:
    dialogue, window = _talk([{"id": "a", "text": "Pay", "take_item": {"id": "healing_potion", "count": 5}, "end": True}])
    _inv(window).add_item("healing_potion", 2)
    _pick(dialogue, window, "a")
    assert _inv(window).get_count("healing_potion") == 0
    assert window.toasts == ["Handed over: Healing Potion x2"]


def test_a_give_that_does_not_fit_gives_what_fits_and_says_why() -> None:
    dialogue, window = _talk([{"id": "a", "text": "Take", "give_item": {"id": "supply_crate", "count": 2}, "end": True},
                              {"id": "b", "text": "Bogus", "give_item": "no_such_item", "end": True}])
    _pick(dialogue, window, "a")
    assert _inv(window).get_count("supply_crate") == 1
    assert window.toasts == ["Received: Supply Crate", "Can't carry any more Supply Crate"]


def test_an_unknown_item_is_refused_with_a_toast() -> None:
    dialogue, window = _talk([{"id": "b", "text": "Bogus", "give_item": "no_such_item", "end": True}])
    _pick(dialogue, window, "b")
    assert window.toasts == ["Unknown item 'no_such_item' (not in assets/data/items.json)"]


def test_malformed_values_are_ignored_at_runtime_and_raise_in_the_parser() -> None:
    dialogue, window = _talk([{"id": "a", "text": "x", "give_item": {"id": "healing_potion", "count": 0}, "end": True}])
    _pick(dialogue, window, "a")
    assert _inv(window).get_count("healing_potion") == 0 and window.toasts == []
    assert parse_item_specs(None) == [] and parse_item_specs(["a", {"id": "b", "count": 2}]) == [("a", 1), ("b", 2)]
    for bad in (5, {"count": 2}, {"id": "a", "count": 0}, {"id": "a", "count": 1.5}, {"id": "a", "count": True}, [""], [None]):
        with pytest.raises(ValueError):
            parse_item_specs(bad)
