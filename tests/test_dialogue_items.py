"""E22 (#806): dialogue choices that give and take items (``give_item``, ``take_item``) and need them (``require_items``)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from engine.behaviours.dialogue import Dialogue, items_missing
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


def test_take_item_implies_its_own_requirement_so_it_never_goes_below_zero() -> None:
    dialogue, window = _talk([{"id": "a", "text": "Pay", "take_item": {"id": "healing_potion", "count": 2}, "end": True}])
    _inv(window).add_item("healing_potion", 1)
    assert _disabled(window) == {"a": True}  # (holds 1, the take wants 2: no require_items needed)
    _pick(dialogue, window, "a")
    assert _inv(window).get_count("healing_potion") == 1 and window.toasts == [] and dialogue._active
    _inv(window).add_item("healing_potion", 1)
    _pick(dialogue, window, "a")
    assert _inv(window).get_count("healing_potion") == 0


def test_a_refused_give_refuses_the_whole_choice_and_spends_nothing() -> None:
    """The once-conversation reward: the player already holds the non-stackable crate (#652/#627, D7)."""
    dialogue, window = _talk([{"id": "reward", "text": "Accept reward", "give_item": "supply_crate",
                               "set_flags": {"rewarded": True}, "inc_counters": {"gold": 5}, "end": True}])
    dialogue.once = True
    window.set_flag = lambda name, value: window.game_state.flags.__setitem__(name, value)
    window.inc_counter = lambda name, step: window.game_state.values.__setitem__(name, step)
    _inv(window).add_item("supply_crate")
    _pick(dialogue, window, "reward")
    assert window.toasts == ["Can't carry any more Supply Crate"]
    assert window.game_state.flags == {} and "gold" not in window.game_state.values
    assert dialogue._choice_history == set() and not dialogue._active  # (not spent; the talk ended, not completed)
    assert not dialogue._has_played


def test_a_shop_choice_with_a_full_bag_charges_nothing() -> None:
    dialogue, window = _talk([{"id": "buy", "text": "Buy a potion", "inc_counters": {"gold": -10},
                               "give_item": "healing_potion", "end": True}])
    window.set_flag = lambda *_: None
    window.inc_counter = lambda name, step: window.game_state.values.__setitem__(name, step)
    _inv(window).add_item("healing_potion", 10)  # (a full stack)
    _pick(dialogue, window, "buy")
    assert "gold" not in window.game_state.values and window.toasts == ["Can't carry any more Healing Potion"]
    assert _inv(window).get_count("healing_potion") == 10


def test_a_take_makes_room_for_a_give_in_the_same_choice() -> None:
    dialogue, window = _talk([{"id": "swap", "text": "Swap", "take_item": "supply_crate",
                               "give_item": "supply_crate", "end": True}])
    _inv(window).add_item("supply_crate")
    _pick(dialogue, window, "swap")
    assert _inv(window).get_count("supply_crate") == 1
    assert window.toasts == ["Handed over: Supply Crate", "Received: Supply Crate"]


def test_an_unknown_item_refuses_the_choice_but_is_not_toasted_to_players(caplog: pytest.LogCaptureFixture,
                                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.behaviours import dialogue as dialogue_module

    monkeypatch.setattr(dialogue_module._LOG, "propagate", True)  # (engine loggers don't propagate: let caplog see it)
    dialogue, window = _talk([{"id": "b", "text": "Bogus", "give_item": "no_such_item", "end": True}])
    with caplog.at_level("WARNING"):
        _pick(dialogue, window, "b")
    assert window.toasts == [] and not dialogue._active and not dialogue._has_played
    assert "no_such_item" in caplog.text  # (the creator's log)


def test_items_missing_is_the_one_rule() -> None:
    held = {"rope": 1}.get
    assert items_missing([("rope", 1)], lambda i: held(i, 0)) == []
    assert items_missing([("rope", 2), ("coin", 1)], lambda i: held(i, 0)) == [("rope", 2), ("coin", 1)]


def test_availability_tolerates_a_window_without_game_state() -> None:
    dialogue, window = _talk([{"id": "a", "text": "x", "require_items": "rope", "end": True}])
    del window.game_state
    assert dialogue._choice_is_available(dialogue._graph_nodes["root"]["choices"][0])


def test_malformed_values_are_ignored_at_runtime_and_raise_in_the_parser() -> None:
    dialogue, window = _talk([{"id": "a", "text": "x", "give_item": {"id": "healing_potion", "count": 0}, "end": True}])
    _pick(dialogue, window, "a")
    assert _inv(window).get_count("healing_potion") == 0 and window.toasts == []
    assert parse_item_specs(None) == [] and parse_item_specs(["a", {"id": "b", "count": 2}]) == [("a", 1), ("b", 2)]
    for bad in (5, {"count": 2}, {"id": "a", "count": 0}, {"id": "a", "count": 1.5}, {"id": "a", "count": True}, [""], [None]):
        with pytest.raises(ValueError):
            parse_item_specs(bad)


def test_duplicate_entries_are_summed_before_checking() -> None:
    assert items_missing([("rope", 1), ("rope", 1)], lambda _i: 1) == [("rope", 2)]
    dialogue, window = _talk([{"id": "a", "text": "Pay", "take_item": ["rope", "rope"], "end": True}])
    _inv(window)._state["rope"] = 1  # (an item the database may not know: held directly)
    assert not dialogue._choice_is_available(dialogue._graph_nodes["root"]["choices"][0])


def test_asking_what_a_choice_needs_creates_no_inventory() -> None:
    dialogue, window = _talk([{"id": "a", "text": "x", "require_items": "rope", "end": True}])
    window.game_state.values.pop("inventory", None)
    assert not dialogue._choice_is_available(dialogue._graph_nodes["root"]["choices"][0])
    assert "inventory" not in window.game_state.values  # (reading changes nothing: the runtime diagnose relies on it)
