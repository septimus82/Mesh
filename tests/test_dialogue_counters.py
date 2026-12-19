"""E43 (#806): a dialogue choice can need counters (``require_counters``: an apprentice's fee in gold)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from engine.behaviours.dialogue import Dialogue, choice_item_errors, counters_missing, parse_counter_amounts
from tests.test_dialogue_interaction import DummyEntity, DummyWindow

FEE = {"id": "pay", "text": "Pay the fee", "require_counters": {"gold": 50}, "inc_counters": {"gold": -50},
       "set_flags": {"apprenticed": True}, "end": True}


class _Window(DummyWindow):
    def __init__(self, gold: float) -> None:
        super().__init__()
        self.game_state = SimpleNamespace(values={}, flags={})
        self.counters = {"gold": gold}

    def get_counter(self, name: str, default: float = 0.0) -> float:
        return self.counters.get(name, default)

    def inc_counter(self, name: str, amount: float = 1.0) -> float:
        self.counters[name] = self.counters.get(name, 0.0) + amount
        return self.counters[name]

    def set_flag(self, name: str, value: bool) -> None:
        self.game_state.flags[name] = value


def _talk(gold: float, choices: list[dict[str, Any]]) -> tuple[Dialogue, _Window]:
    window = _Window(gold)
    entity = DummyEntity("Smith", [])
    entity.mesh_entity_data = {"dialogue": {"start": "root", "once": False,
                                            "nodes": {"root": {"text": "Fifty gold.", "choices": choices}}}}
    dialogue = Dialogue(entity, window)
    assert dialogue._start_dialogue(trigger="interact")
    return dialogue, window


def _disabled(window: _Window) -> dict[str, bool]:
    return {c["id"]: c["disabled"] for c in window.dialogue_box.get_current_entry()["choices"]}


@pytest.mark.fast
def test_a_fee_is_greyed_and_refused_while_short_and_charged_once_paid() -> None:
    dialogue, window = _talk(49, [FEE, {"id": "leave", "text": "Later", "end": True}])
    assert _disabled(window) == {"pay": True, "leave": False}
    dialogue._handle_submitted_choice({"id": "pay"})  # (short by 1: nothing charged, nothing set, still talking)
    assert window.counters["gold"] == 49 and window.game_state.flags == {} and dialogue._active

    dialogue, window = _talk(50, [FEE])
    assert _disabled(window) == {"pay": False}
    dialogue._handle_submitted_choice({"id": "pay"})
    assert window.counters["gold"] == 0 and window.game_state.flags == {"apprenticed": True}


@pytest.mark.fast
def test_every_counter_must_reach_its_amount_and_a_negative_inc_alone_needs_nothing() -> None:
    dialogue, window = _talk(80, [{"id": "a", "text": "x", "require_counters": {"gold": 50, "favour": 1}, "end": True},
                                  {"id": "debt", "text": "On credit", "inc_counters": {"gold": -100}, "end": True}])
    assert _disabled(window) == {"a": True, "debt": False}  # (no favour; counters may go below 0)
    window.counters["favour"] = 1
    assert dialogue._choice_is_available(dialogue._graph_nodes["root"]["choices"][0])


@pytest.mark.fast
def test_a_malformed_require_counters_is_ignored_by_the_game_and_named_by_the_validator() -> None:
    dialogue, window = _talk(0, [{"id": "a", "text": "x", "require_counters": {"gold": "lots"}, "end": True}])
    assert _disabled(window) == {"a": False}
    nodes = {"root": {"text": "Hi", "choices": [{"text": "x", "require_counters": {"gold": "lots"}},
                                                {"text": "y", "require_counters": 50},
                                                {"text": "z", "require_counters": {"gold": 50, "favour": 1.5}}]}}
    errors = choice_item_errors({"nodes": nodes})
    assert len(errors) == 2 and all("require_counters" in e for e in errors)
    assert "choice 'x'" in errors[0] and "choice 'y'" in errors[1]


@pytest.mark.fast
def test_the_parser_and_the_one_rule() -> None:
    assert parse_counter_amounts(None) == {} and parse_counter_amounts({" gold ": 5}) == {"gold": 5.0}
    for bad in ([], "gold", {"": 1}, {"gold": True}, {"gold": None}):
        with pytest.raises(ValueError):
            parse_counter_amounts(bad)
    have = {"gold": 10.0}
    assert counters_missing({"gold": 10}, lambda n: have.get(n, 0.0)) == []
    assert counters_missing({"gold": 11, "favour": 1}, lambda n: have.get(n, 0.0)) == [("gold", 11), ("favour", 1)]


@pytest.mark.integration
def test_studios_conversation_tester_greys_a_fee_by_pretend_counters() -> None:
    from engine import studio_inspector as si

    cls = next(c for c in vars(si).values() if isinstance(c, type) and hasattr(c, "_preview_counters_missing"))
    state: dict[str, Any] = {"counters": {}}
    assert cls._preview_counters_missing(FEE, state) == [("gold", 50.0)]
    state["counters"]["gold"] = 50.0  # (as an earlier choice's inc_counters leaves it)
    assert cls._preview_counters_missing(FEE, state) == []
    assert cls._preview_counters_missing({"text": "x", "require_counters": 5}, state) == []  # (malformed: ignored)
