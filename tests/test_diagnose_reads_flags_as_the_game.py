"""``mesh diagnose`` says which places set or clear a flag: it reads their settings with the behaviours' own readers, so it
names the flags the game really sets (TD4 X-b)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from engine.behaviours.dialogue import Dialogue
from engine.behaviours.set_game_state_on_event import SetGameStateOnEvent
from engine.runtime_diagnose import _flag_sources

pytestmark = [pytest.mark.fast]

FLAGS = {"a", "b", "a,b", "a;b"}


def _sources(behaviour_config: dict[str, Any]) -> dict[str, bool]:
    """flag -> what the search says it is set to, for a project whose one object has ``behaviour_config``."""
    entity = {"id": "npc", "name": "Npc", "behaviour_config": behaviour_config}
    project = SimpleNamespace(rooms=lambda: [("hall", "Hall", "hall.json")], scene=lambda _key: {"entities": [entity]})
    found = _flag_sources(project, SimpleNamespace(quest_manager=None), FLAGS)
    return {flag: where[-1]["sets_to"] for flag, where in found.items() if where}


CASES = [{"clear_flags": "a,b"}, {"clear_flags": "a;b"}, {"clear_flags": ["a", " b "]}, {"set_flags": {" a ": 1, "b": 0}},
         {"set_flags": ["a"]}, {"set_flags": "a"}, {"flags": {"a": True}}, {"set_flags": None}]


@pytest.mark.parametrize("settings", CASES, ids=str)
def test_an_events_flags_are_the_ones_it_sets_in_the_game(settings: dict[str, Any]) -> None:
    window: Any = SimpleNamespace(event_bus=SimpleNamespace(subscribe=lambda *_a, **_k: (lambda: None)))
    behaviour = SetGameStateOnEvent(SimpleNamespace(), window, event_type="x", **settings)  # type: ignore[arg-type]
    in_game = {**behaviour.flags_to_set, **dict.fromkeys(behaviour.flags_to_clear, False)}
    assert _sources({"SetGameStateOnEvent": {"event_type": "x", **settings}}) == in_game


@pytest.mark.parametrize("settings", [c for c in CASES if "flags" not in c], ids=str)
def test_a_choices_flags_are_the_ones_it_sets_in_the_game(settings: dict[str, Any]) -> None:
    choice = {"text": "Yes", **settings}
    reader: Any = object.__new__(Dialogue)
    (kept,) = reader._normalize_choices("root", [choice])
    in_game = {**kept["set_flags"], **dict.fromkeys(kept["clear_flags"], False)}
    assert _sources({"Dialogue": {"dialogue": {"nodes": {"root": {"text": "?", "choices": [choice]}}}}}) == in_game


def test_what_those_readers_say() -> None:
    """The tests above compare two callers of one reader; this pins the reader."""
    assert _sources({"SetGameStateOnEvent": {"flags": {"a": True}, "clear_flags": "b"}}) == {"a": True, "b": False}
    assert _sources({"SetGameStateOnEvent": {"set_flags": "a,b"}}) == {"a,b": True}
    talk = {"nodes": {"root": {"choices": [{"set_flags": {"a": True}, "clear_flags": "b"}]}}}
    assert _sources({"Dialogue": {"dialogue": talk}}) == {"a": True, "b": False}
