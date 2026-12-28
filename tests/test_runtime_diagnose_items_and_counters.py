"""The interaction debugger says why a conversation's answer is refused for a missing item or a short counter: which one,
how many it needs, how many the player holds (D3A: ``engine.runtime_diagnose``; the same rule the game greys the choice by)."""

from __future__ import annotations

import copy
from typing import Any

import pytest

import engine.optional_arcade as optional_arcade
from engine.inventory import get_or_create_inventory
from tests.test_runtime_diagnose import GUIDE, HERO, _diag, made  # noqa: F401  (made: the fixture)

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")]


def _shop(fee: Any) -> dict[str, Any]:
    dialogue = copy.deepcopy(GUIDE["behaviour_config"]["Dialogue"])
    dialogue["dialogue"]["nodes"]["root"]["choices"] = [
        {"id": "trade", "text": "Trade.", "require_items": [{"id": "healing_potion", "count": 2}], "take_item": ["rusty_sword"],
         "require_counters": {"gold": fee}, "next": "bye"},
        {"id": "free", "text": "Just talk.", "next": "bye"}]
    return dict(GUIDE, x=150, y=100, behaviour_config={"Dialogue": dialogue})


def _choices(studio: Any) -> dict[str, Any]:
    return {c["id"]: c for c in _diag(studio, "guide")["dialogue"]["choices"]}


def test_a_refused_choice_says_which_item_and_which_counter_and_how_many(made: Any) -> None:  # noqa: F811
    studio = made(HERO, _shop(50))
    state = studio.window.game_state_controller
    get_or_create_inventory(state.state.values).add_item("healing_potion", 1)
    state.set_counter("gold", 20)
    trade = _choices(studio)["trade"]
    assert trade["conditions_met"] is False
    assert trade["items_short"] == [{"item": "healing_potion", "needed": 2, "held": 1}, {"item": "rusty_sword", "needed": 1, "held": 0}]
    assert trade["counters_short"] == [{"counter": "gold", "needed": 50.0, "held": 20.0}]
    assert "items_short" not in _choices(studio)["free"] and "counters_short" not in _choices(studio)["free"]


def test_what_is_held_clears_the_reason(made: Any) -> None:  # noqa: F811
    studio = made(HERO, _shop(50))
    state = studio.window.game_state_controller
    inventory = get_or_create_inventory(state.state.values)
    inventory.add_item("healing_potion", 2)
    inventory.add_item("rusty_sword", 1)
    state.set_counter("gold", 50)
    trade = _choices(studio)["trade"]
    assert trade["conditions_met"] is True and "items_short" not in trade and "counters_short" not in trade
