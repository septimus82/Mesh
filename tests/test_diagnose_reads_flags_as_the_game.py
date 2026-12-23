"""``mesh diagnose`` says which places set or clear a flag. An object's flags are read as the game reads them when it builds the
object (TD4 X-b): its listed behaviours only, each setting made its declared type and merged over the object's own fields, by the
behaviours' readers."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from engine.behaviours import create_behaviour, get_behaviour_info
from engine.behaviours.utils import build_behaviour_config_map, prepare_behaviour_configs
from engine.runtime_diagnose import _flag_sources

pytestmark = [pytest.mark.fast]

FLAGS = {"a", "b", "a,b", "a;b"}
WINDOW: Any = SimpleNamespace(event_bus=SimpleNamespace(subscribe=lambda *_a, **_k: (lambda: None)))


def _sources(entity: dict[str, Any]) -> dict[str, bool]:
    """flag -> what the search says it is set to, in a project whose one object is ``entity``."""
    room = {"entities": [{"id": "npc", "name": "Npc", **entity}]}
    project = SimpleNamespace(rooms=lambda: [("hall", "Hall", "hall.json")], scene=lambda _key: room)
    found = _flag_sources(project, SimpleNamespace(quest_manager=None), FLAGS)
    return {flag: where[-1]["sets_to"] for flag, where in found.items() if where}


def _in_game(entity: dict[str, Any]) -> dict[str, bool]:
    """The same, from the behaviours the game makes for ``entity`` (entity_factory's steps). Each is known by its registered
    name, not its class: a test that re-imports the behaviours leaves second copies of the classes in the registry."""
    listed = prepare_behaviour_configs(entity.get("behaviours") or [])
    configs = build_behaviour_config_map(entity, listed)
    sprite: Any = SimpleNamespace(mesh_entity_data=entity, mesh_name="Npc")
    out: dict[str, bool] = {}
    for name in (row["type"] for row in listed):
        info = get_behaviour_info(name)
        made: Any = create_behaviour(name, sprite, WINDOW, config=configs.get(name, {}))
        assert info is not None and made is not None, name
        if info.name == "SetGameStateOnEvent":
            out |= {**made.flags_to_set, **dict.fromkeys(made.flags_to_clear, False)}
        if info.name == "Dialogue":
            for node in made._graph_nodes.values():
                for choice in node["choices"]:
                    out |= {**choice["set_flags"], **dict.fromkeys(choice["clear_flags"], False)}
    return {flag: value for flag, value in out.items() if flag in FLAGS}


def _talk(**flags: Any) -> dict[str, Any]:
    return {"nodes": {"root": {"text": "?", "choices": [{"text": "Yes", **flags}]}}}


FLAG_SETTINGS: list[dict[str, Any]] = [
    {"clear_flags": "a,b"}, {"clear_flags": "a;b"}, {"clear_flags": ["a", " b "]}, {"set_flags": {" a ": 1, "b": 0}},
    {"set_flags": ["a"]}, {"set_flags": "a"}, {"set_flags": "a,b"}, {"flags": {"a": True}}, {"set_flags": None}]
EVENT, DIALOGUE = {"behaviours": ["SetGameStateOnEvent"]}, {"behaviours": ["Dialogue"]}
OBJECTS = {
    **{f"event {s}": {**EVENT, "behaviour_config": {"SetGameStateOnEvent": s}} for s in FLAG_SETTINGS},
    **{f"choice {s}": {**DIALOGUE, "behaviour_config": {"Dialogue": {"dialogue": _talk(**s)}}} for s in FLAG_SETTINGS},
    "event, on the object": {**EVENT, "set_flags": {"a": True}, "clear_flags": "b", "behaviour_config": {"SetGameStateOnEvent": {"event_type": "e"}}},
    "event, older name on the object": {**EVENT, "flags": {"b": True}},
    "event, the config wins": {**EVENT, "set_flags": {"a": True}, "behaviour_config": {"SetGameStateOnEvent": {"set_flags": {"a": False}}}},
    "event, in the list": {"behaviours": [{"type": "SetGameStateOnEvent", "params": {"set_flags": {"a": True}}, "clear_flags": ["b"]}]},
    "event, a list as flags on the object": {**EVENT, "set_flags": ["a"], "clear_flags": "a;b"},
    "event, by its name in small letters": {"behaviours": ["setgamestateonevent"], "clear_flags": "a,b"},
    "talk, a list as the conversation": {**DIALOGUE, "dialogue": [{"text": "?", "choices": [{"text": "Yes", "clear_flags": ["a"]}]}]},
    "event, not listed": {"behaviours": [], "set_flags": {"a": True}, "behaviour_config": {"SetGameStateOnEvent": {"clear_flags": ["b"]}}},
    "talk, on the object": {**DIALOGUE, "dialogue": _talk(set_flags={"a": True}, clear_flags="b")},
    "talk, older field": {**DIALOGUE, "dialogue_nodes": _talk(set_flags={"a": True})["nodes"]},
    "talk, nodes in a list": {**DIALOGUE, "dialogue": {"nodes": [{"id": "x", "text": "?", "choices": [{"text": "Yes", "clear_flags": ["a"]}]}]}},
    "talk, a line without text": {**DIALOGUE, "dialogue": {"nodes": {"root": {"choices": [{"text": "Yes", "clear_flags": ["a"]}]}}}},
}


@pytest.mark.parametrize("entity", OBJECTS.values(), ids=OBJECTS)
def test_the_flags_are_the_ones_the_game_sets(entity: dict[str, Any]) -> None:
    assert _sources(entity) == _in_game(entity)


def test_what_those_objects_set() -> None:
    """The test above compares two users of the same readers; this pins what they say."""
    said = {name: _sources(OBJECTS[name]) for name in OBJECTS if not name.startswith(("event {", "choice {"))}
    assert said == {
        "event, on the object": {"a": True, "b": False}, "event, older name on the object": {"b": True},
        "event, the config wins": {"a": False},
        "event, a list as flags on the object": {"a;b": False}, "event, by its name in small letters": {"a": False, "b": False},
        "talk, a list as the conversation": {},
        "event, in the list": {"a": True, "b": False}, "event, not listed": {},
        "talk, on the object": {"a": True, "b": False}, "talk, older field": {"a": True},
        "talk, nodes in a list": {"a": False}, "talk, a line without text": {}}
    assert _sources(OBJECTS["event {'flags': {'a': True}}"]) == {"a": True}
    assert _sources(OBJECTS["event {'set_flags': 'a,b'}"]) == {}  # (text isn't an object of flags: the game sets none)
    assert _sources(OBJECTS["event {'clear_flags': 'a;b'}"]) == {"a;b": False}
    assert _sources(OBJECTS["event {'clear_flags': 'a,b'}"]) == {"a": False, "b": False}


def test_an_object_with_malformed_settings_is_passed_over() -> None:
    for entity in ({"behaviours": 5}, {"behaviours": ["Dialogue"], "dialogue": {"nodes": 5}},
                   {"behaviours": ["Dialogue"], "behaviour_config": 5}, {"behaviours": [None, {}, {"type": 3}]},
                   {**DIALOGUE, "dialogue": {"nodes": {"root": {"text": "?", "choices": [5, {"text": "Yes", "set_flags": 5}]}}}}):
        assert _sources(entity) == {}


def test_an_object_has_its_prefabs_behaviours(monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.prefabs import get_prefab_manager

    prefab = {**EVENT, "behaviour_config": {"SetGameStateOnEvent": {"event_type": "e", "clear_flags": ["a"]}}}
    monkeypatch.setattr(get_prefab_manager(), "resolve_with_variant", lambda _id, _variant: {"entity": prefab})
    assert _sources({"prefab_id": "lever"}) == {"a": False}
