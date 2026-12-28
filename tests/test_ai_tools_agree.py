"""AI tools that name an object, or change a behaviour, agree: whichever tool is asked, alone or in a batch, with the
same room, the answer is the same (the audit of 2026-12-28).

One reference means one object. An id is found first, then a name that only one object has; a reference that could
mean two objects is refused, naming both. ``inspect_entity``, ``read_dialogue``, ``delete_entity``,
``set_behaviour_params`` (alone, in a batch of Studio-able operations, in a mixed batch), ``apply_changes`` and the
interaction debugger all resolve it so; an object that is *named* like another's id is reached by its own id, and
the tools never inspect one and edit the other.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from engine import project_ops as ops
from engine.mcp_server import tools
from engine.project_scaffold import create_project

pytestmark = pytest.mark.fast

ROOM = "packs/core_regions/scenes/start.json"
PICTURE = "assets/placeholder.png"
MIXED = {"type": "add_quest_definition", "quest_id": "side_quest", "quest": {"title": "Side"}}  # (not a Studio-able op)


def _person(entity_id: str, name: str, says: str) -> dict[str, Any]:
    return {"id": entity_id, "name": name, "x": 300, "y": 200, "sprite": PICTURE, "behaviours": ["Dialogue"],
            "behaviour_config": {"Dialogue": {"once": False, "dialogue": {"speaker": name, "start": "root",
                                                                          "nodes": {"root": {"text": says}}}}}}


def _project(tmp_path: Path, name: str, *people: dict[str, Any]) -> Path:
    root = tmp_path / name
    create_project(root, "Game", template_id="blank")
    path = root / ROOM
    room = json.loads(path.read_text(encoding="utf-8"))
    room["entities"] = [e for e in room["entities"] if e.get("tag") == "player"] + [dict(p) for p in people]
    path.write_bytes(json.dumps(room, indent=2).encode("utf-8"))
    return root


def _entities(root: Path) -> dict[str, dict[str, Any]]:
    return {e["id"]: e for e in json.loads((root / ROOM).read_text(encoding="utf-8"))["entities"]}


def _digest(root: Path) -> str:
    return hashlib.sha256((root / ROOM).read_bytes()).hexdigest()


def _text(result: Any) -> str:
    return json.dumps(result, default=str)


# The guide's id is "guide"; the other person is only *called* "guide" (an older room, or a name an agent chose).
GUIDE = _person("guide", "Guide", "I am the guide.")
IMPOSTOR = _person("person_2", "guide", "I only share a word.")
TWIN_A = _person("twin_a", "Twin", "First twin.")
TWIN_B = _person("twin_b", "Twin", "Second twin.")


def _inspect(root: Path, ref: str) -> Any:
    result = tools.inspect_entity(ROOM, ref, str(root))
    return result["id"] if result["ok"] else result


def _read_dialogue(root: Path, ref: str) -> Any:
    result = tools.read_dialogue(ROOM, ref, str(root))
    if not result["ok"]:
        return result
    said = result["dialogue"]["nodes"]["root"]["text"]
    return next(i for i, e in _entities(root).items() if said in _text(e))


def _removed(call: Callable[[Path, str], Any]) -> Callable[[Path, str], Any]:
    def run(root: Path, ref: str) -> Any:
        before = set(_entities(root))
        result = call(root, ref)
        gone = before - set(_entities(root))
        return next(iter(gone)) if len(gone) == 1 and result.get("ok") else result
    return run


def _delete_alone(root: Path, ref: str) -> Any:
    return tools.apply_ops([{"type": "delete_entity", "scene_path": ROOM, "entity_id": ref}], str(root))


def _delete_mixed(root: Path, ref: str) -> Any:
    return tools.apply_ops([{"type": "delete_entity", "scene_path": ROOM, "entity_id": ref}, MIXED], str(root))


def _delete_changes(root: Path, ref: str) -> Any:
    return tools.apply_changes([{"op": "remove_entity", "entity_id": ref}], str(root))


def _set_once(call: Callable[[Path, list[dict[str, Any]]], Any]) -> Callable[[Path, str], Any]:
    def run(root: Path, ref: str) -> Any:
        before = _entities(root)
        result = call(root, [{"type": "set_behaviour_params", "scene_path": ROOM, "entity_id": ref,
                              "behaviour_name": "Dialogue", "params": {"once": True}}])
        changed = [i for i, e in _entities(root).items() if e != before.get(i)]
        return changed[0] if len(changed) == 1 and result.get("ok") else result
    return run


def _batch(root: Path, operations: list[dict[str, Any]]) -> Any:
    return tools.apply_ops(operations, str(root))


def _batch_mixed(root: Path, operations: list[dict[str, Any]]) -> Any:
    return tools.apply_ops([*operations, MIXED], str(root))


# Each: (what it is, the tool that reads or writes; it answers the id of the one object it reached, else its refusal)
INTERFACES: dict[str, Callable[[Path, str], Any]] = {
    "inspect_entity": _inspect,
    "read_dialogue": _read_dialogue,
    "delete_entity (alone)": _removed(_delete_alone),
    "delete_entity (mixed batch)": _removed(_delete_mixed),
    "apply_changes remove_entity": _removed(_delete_changes),
    "set_behaviour_params (alone)": _set_once(_batch),
    "set_behaviour_params (mixed batch)": _set_once(_batch_mixed),
}


@pytest.mark.parametrize("label", sorted(INTERFACES))
def test_an_id_is_found_first_and_every_tool_reaches_the_same_object(tmp_path: Path, label: str) -> None:
    """The audit's case: the one the agent inspected is the one it deleted or edited, not another."""
    root = _project(tmp_path, "id_first", GUIDE, IMPOSTOR)
    assert INTERFACES[label](root, "guide") == "guide"
    root = _project(tmp_path, "name_then", GUIDE, IMPOSTOR)
    assert INTERFACES[label](root, "Guide") == "guide"  # (a name only one object has)


@pytest.mark.parametrize("label", sorted(INTERFACES))
def test_a_name_that_two_objects_have_is_refused_naming_both(tmp_path: Path, label: str) -> None:
    root = _project(tmp_path, "twins", TWIN_A, TWIN_B)
    before = _digest(root)
    answer = INTERFACES[label](root, "Twin")
    assert isinstance(answer, dict), f"{label} reached one of two objects called Twin: {answer!r}"
    assert not answer["ok"]
    assert "twin_a" in _text(answer) and "twin_b" in _text(answer), answer
    assert _digest(root) == before  # (byte-identical: nothing was written)


def test_a_name_that_is_another_objects_id_cannot_be_given(tmp_path: Path) -> None:
    root = _project(tmp_path, "rename", GUIDE, TWIN_A)
    result = tools.apply_changes([{"op": "rename_entity", "entity_id": "twin_a", "name": "guide"}], str(root))
    assert not result["ok"] and "id of another object" in _text(result)
    assert _entities(root)["twin_a"]["name"] == "Twin"
    own = tools.apply_changes([{"op": "rename_entity", "entity_id": "twin_a", "name": "twin_a"}], str(root))
    assert own["ok"]  # (its own id is no one else's)


def test_the_one_rule_is_ops_find_by_ref() -> None:
    room = {"entities": [GUIDE, IMPOSTOR, TWIN_A, TWIN_B]}
    assert ops.find_by_ref(ops.entities(room), "guide")["id"] == "guide"
    assert ops.entity_ref(room, "Guide") == "guide"
    with pytest.raises(ops.OpError, match="2 objects are called 'Twin'; use an id. They are id 'twin_a'.*id 'twin_b'"):
        ops.entity_ref(room, "Twin")
    with pytest.raises(ops.OpError, match="2 objects have the id 'dup'"):
        ops.entity_ref({"entities": [{"id": "dup", "name": "A"}, {"id": "dup", "name": "B"}]}, "dup")
