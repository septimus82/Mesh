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

pytestmark = pytest.mark.integration  # (one case of each rule is also marked fast: the lane every push waits for)


def _one_fast(values: list[Any], chosen: Any) -> list[Any]:
    """``values`` for a parametrize, the one ``chosen`` also marked fast: the family runs in full in the default suite (every CI
    shard), and one case of it in the fast lane."""
    return [pytest.param(v, marks=pytest.mark.fast) if v == chosen else v for v in values]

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


@pytest.mark.parametrize("label", _one_fast(sorted(INTERFACES), "inspect_entity"))
def test_an_id_is_found_first_and_every_tool_reaches_the_same_object(tmp_path: Path, label: str) -> None:
    """The audit's case: the one the agent inspected is the one it deleted or edited, not another."""
    root = _project(tmp_path, "id_first", GUIDE, IMPOSTOR)
    assert INTERFACES[label](root, "guide") == "guide"
    root = _project(tmp_path, "name_then", GUIDE, IMPOSTOR)
    assert INTERFACES[label](root, "Guide") == "guide"  # (a name only one object has)


@pytest.mark.parametrize("label", _one_fast(sorted(INTERFACES), "inspect_entity"))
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


@pytest.mark.fast
def test_the_one_rule_is_ops_find_by_ref() -> None:
    room = {"entities": [GUIDE, IMPOSTOR, TWIN_A, TWIN_B]}
    assert ops.find_by_ref(ops.entities(room), "guide")["id"] == "guide"
    assert ops.entity_ref(room, "Guide") == "guide"
    with pytest.raises(ops.OpError, match="2 objects are called 'Twin'; use an id. They are id 'twin_a'.*id 'twin_b'"):
        ops.entity_ref(room, "Twin")
    with pytest.raises(ops.OpError, match="2 objects have the id 'dup'"):
        ops.entity_ref({"entities": [{"id": "dup", "name": "A"}, {"id": "dup", "name": "B"}]}, "dup")


# --------------------------------------------------------------------------------------- one change, every way

DIALOGUE = {"speaker": "Guide", "start": "root", "nodes": {
    "root": {"text": "I am the guide.", "choices": [{"id": "ask", "text": "Who are you?", "next": "who"}]},
    "who": {"text": "A guide."}}}


def _talker(root_dir: Path, name: str, **extra: Any) -> Path:
    person = _person("guide", "Guide", "I am the guide.")
    person["behaviour_config"]["Dialogue"]["dialogue"] = json.loads(json.dumps(DIALOGUE))
    person.update(extra)
    return _project(root_dir, name, person)


def _set_params(params: dict[str, Any], behaviour: str = "Dialogue") -> dict[str, Any]:
    return {"type": "set_behaviour_params", "scene_path": ROOM, "entity_id": "guide", "behaviour_name": behaviour,
            "params": params}


def _the_room_after(root: Path, how: str, operations: list[dict[str, Any]]) -> dict[str, Any]:
    """The room after ``operations`` (``set_behaviour_params`` and the like) run the way ``how`` says."""
    from engine import authoring, authoring_session
    from engine.ai_ops import AIOps

    if how == "apply_ops, alone":  # (Studio closed: the authoring path)
        result = tools.apply_ops(operations, str(root))
    elif how == "apply_ops, mixed batch":  # (an operation Studio can't take: the file path, operation by operation)
        result = tools.apply_ops([*operations, MIXED], str(root))
    elif how == "AIOps":
        result = AIOps(base_dir=root).apply_job({"operations": operations})
    elif how == "proposal, accepted":  # (Studio open: the translated changes are staged, then run on its project)
        changes = tools._studio_changes(operations, str(root))
        assert changes is not None
        project = authoring_session.open_project(root)
        result = authoring.apply(project, changes)
        project.save()
    else:
        raise AssertionError(how)
    json.dumps(result, default=str)
    return json.loads((root / ROOM).read_text(encoding="utf-8"))


HOWS = ["apply_ops, alone", "apply_ops, mixed batch", "AIOps", "proposal, accepted"]


@pytest.mark.parametrize("how", _one_fast(HOWS, "apply_ops, alone"))
def test_a_partial_change_keeps_the_rest_of_the_conversation(tmp_path: Path, how: str) -> None:
    """The audit's case: {"dialogue": {"speaker": "Captain"}} changed the speaker and erased every line."""
    root = _talker(tmp_path, "partial")
    room = _the_room_after(root, how, [_set_params({"dialogue": {"speaker": "Captain"}})])
    dialogue = next(e for e in room["entities"] if e["id"] == "guide")["behaviour_config"]["Dialogue"]["dialogue"]
    assert dialogue == {**DIALOGUE, "speaker": "Captain"}


@pytest.mark.parametrize("how", _one_fast(HOWS, "apply_ops, alone"))
def test_objects_merge_at_every_depth_and_lists_are_replaced_whole(tmp_path: Path, how: str) -> None:
    root = _talker(tmp_path, "deep")
    patch = {"dialogue": {"nodes": {"root": {"text": "Welcome.", "choices": [{"id": "bye", "text": "Bye", "next": "who"}]},
                                    "end": {"text": "Goodbye."}}}}
    room = _the_room_after(root, how, [_set_params(patch)])
    nodes = next(e for e in room["entities"] if e["id"] == "guide")["behaviour_config"]["Dialogue"]["dialogue"]["nodes"]
    assert nodes["who"] == {"text": "A guide."}  # (a node the patch didn't name stays)
    assert nodes["end"] == {"text": "Goodbye."}  # (a new one is added)
    assert nodes["root"] == {"text": "Welcome.", "choices": [{"id": "bye", "text": "Bye", "next": "who"}]}  # (a list: whole)


def test_the_ways_to_make_one_change_leave_the_same_room(tmp_path: Path) -> None:
    """Whatever carries it, one change gives one room: the same bytes on disk, however it came."""
    patches = [{"dialogue": {"speaker": "Captain"}}, {"dialogue": {"nodes": {"who": {"text": "Someone."}}}},
               {"once": True, "dialogue": {"start": "who"}}, {"dialogue": {"nodes": {"extra": {"text": "More."}}}}]
    rooms = []
    for index, how in enumerate(HOWS):
        root = _talker(tmp_path, f"same_{index}")
        for patch in patches:
            _the_room_after(root, how, [_set_params(patch)])
        rooms.append((root / ROOM).read_bytes())
    assert len(set(rooms)) == 1


@pytest.mark.fast
def test_set_behaviour_param_replaces_a_whole_setting_and_says_so() -> None:
    from engine import authoring

    summary = next(row["summary"] for row in authoring.describe() if row["op"] == "set_behaviour_param")
    assert "REPLACES" in summary and "set_behaviour_params" in summary
    merged = next(row["summary"] for row in authoring.describe() if row["op"] == "set_behaviour_params")
    assert "MERGED" in merged
    mine = _person("guide", "Guide", "Hi.")
    room = {"entities": [mine]}
    replaced = ops.set_behaviour_param(room, "guide", "Dialogue", "dialogue", {"speaker": "Captain"})
    assert replaced["entities"][0]["behaviour_config"]["Dialogue"]["dialogue"] == {"speaker": "Captain"}


@pytest.mark.parametrize("how", _one_fast(HOWS, "apply_ops, alone"))
def test_several_settings_of_a_new_behaviour_in_one_batch(tmp_path: Path, how: str) -> None:
    """Two operations on an object that lacks Health: the second sees the first's behaviour (it was "already has Health")."""
    root = _talker(tmp_path, "health")
    room = _the_room_after(root, how, [_set_params({"max_hp": 9}, "Health"), _set_params({"invulnerable": True}, "Health")])
    config = next(e for e in room["entities"] if e["id"] == "guide")["behaviour_config"]["Health"]
    assert config["max_hp"] == 9.0 and config["invulnerable"] is True
    assert next(e for e in room["entities"] if e["id"] == "guide")["behaviours"].count("Health") == 1


@pytest.mark.fast
def test_a_batch_that_has_a_bad_setting_still_changes_nothing(tmp_path: Path) -> None:
    root = _talker(tmp_path, "atomic")
    before = _digest(root)
    result = tools.apply_ops([_set_params({"max_hp": 9}, "Health"), _set_params({"no_such_setting": 1}, "Health")], str(root))
    assert not result["ok"] and "no_such_setting" in _text(result)
    assert _digest(root) == before  # (all or nothing)


def _random_operations(rng: Any, count: int) -> list[dict[str, Any]]:
    """Random batches of the operations both paths run: conversation patches (partial, deep, new nodes, lists), settings
    of behaviours (good and bad), deletions by id and by name, lights."""
    patches = [{"speaker": "X"}, {"nodes": {"b": {"text": "new"}}}, {"nodes": {"root": {"choices": []}}}, {"start": "b"},
               {"nodes": {"z": {"text": "z"}}}, {"nodes": {"root": {"choices": [{"id": "d", "text": "d", "next": "b"}]}}}]
    out: list[dict[str, Any]] = []
    for _ in range(count):
        kind = rng.choice(["dialogue", "dialogue", "health", "delete", "light", "update_light"])
        ref = rng.choice(["p0", "p1", "p2", "Ann", "Bob", "nobody"])
        base = {"scene_path": ROOM}
        if kind == "dialogue":
            params = rng.choice([{"dialogue": rng.choice(patches)}, {"once": True, "dialogue": rng.choice(patches)}])
            out.append({"type": "set_behaviour_params", **base, "entity_id": ref, "behaviour_name": "Dialogue", "params": params})
        elif kind == "health":
            params = rng.choice([{"max_hp": 9}, {"hp": 3}, {"invulnerable": True}, {"max_hp": "abc"}, {"bogus": 1}])
            out.append({"type": "set_behaviour_params", **base, "entity_id": ref, "behaviour_name": "Health", "params": params})
        elif kind == "delete":
            out.append({"type": "delete_entity", **base, "entity_id": ref})
        elif kind == "light":
            out.append({"type": "add_light", **base, "light": rng.choice([{"x": 10, "y": 10}, {"x": 5, "y": 6, "radius": 50}])})
        else:
            out.append({"type": "update_light", **base, "index": rng.randint(0, 1), "patch": rng.choice([{"radius": 99}, {"color": "#abc"}])})
    return out


def test_both_paths_agree_over_many_random_batches(tmp_path: Path) -> None:
    """The same batch, Studio-able alone (the authoring path: all or nothing) or with an operation Studio can't take
    (each operation on the files): when the first applies, so does the second, to the same room; when the first
    refuses and writes nothing, the second refused something too (it may have kept the operations before it)."""
    import random

    twins = [_person(f"p{i}", ["Ann", "Bob", "Ann"][i], "hi") for i in range(3)]
    for person in twins:
        person["behaviour_config"]["Dialogue"]["dialogue"]["nodes"]["root"]["choices"] = [{"id": "c", "text": "c", "next": "b"}]
        person["behaviour_config"]["Dialogue"]["dialogue"]["nodes"]["b"] = {"text": "bye"}
    rng = random.Random(20261228)
    outcomes = {"agree": 0, "refused": 0}
    for case in range(40):
        operations = _random_operations(rng, rng.randint(1, 4))
        alone, mixed = _project(tmp_path, f"a{case}", *twins), _project(tmp_path, f"b{case}", *twins)
        before = _digest(alone)
        first = tools.apply_ops(operations, str(alone))
        second = tools.apply_ops([*operations, MIXED], str(mixed))
        files_refused = [r for r in second["results"][:-1] if not r["ok"]]
        if first["ok"]:
            assert not files_refused, (operations, second["results"])
            rooms = [json.loads((r / ROOM).read_text(encoding="utf-8")) for r in (alone, mixed)]
            for room in rooms:
                room["entities"] = room.get("entities") or []
            assert rooms[0] == rooms[1], operations
            outcomes["agree"] += 1
        else:
            assert files_refused or "shift or remove" in _text(first), (operations, first, second["results"])
            assert _digest(alone) == before  # (all or nothing)
            outcomes["refused"] += 1
    assert outcomes["agree"] >= 5 and outcomes["refused"] >= 5, outcomes  # (the draw exercises both)


# --------------------------------------------------------------------------------------- the project it was given


def _two_projects(tmp_path: Path) -> tuple[Path, Path]:
    """``(here, there)``: the folder the tool is run from, and the project it is given (its room is broken)."""
    here, there = tmp_path / "here", tmp_path / "there"
    create_project(here, "Here", template_id="blank")
    create_project(there, "There", template_id="blank")
    room = json.loads((there / ROOM).read_text(encoding="utf-8"))
    room["entities"].append({"id": "x", "name": "X", "x": 1, "y": 1, "sprite": PICTURE, "behaviours": ["NoSuchBehaviour"]})
    (there / ROOM).write_bytes(json.dumps(room).encode("utf-8"))
    return here, there


@pytest.mark.parametrize("working_in", _one_fast(["another project", "the project itself", "the folder above"], "the project itself"))
@pytest.mark.parametrize("path_kind", ["relative", "absolute"])
def test_validate_scene_checks_the_room_of_the_project_it_was_given(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                    working_in: str, path_kind: str) -> None:
    """From the base: a relative path was read in the working folder's project (a broken room passed as ok)."""
    here, there = _two_projects(tmp_path)
    monkeypatch.chdir({"another project": here, "the project itself": there, "the folder above": tmp_path}[working_in])
    path = ROOM if path_kind == "relative" else str(there / ROOM)
    result = tools.validate_scene(path, str(there))
    assert result["ok"] is False and "NoSuchBehaviour" in _text(result)
    clean = tools.validate_scene(ROOM, str(here))
    assert clean["ok"] is True and clean["data"]["errors"] == []


@pytest.mark.fast
def test_validate_scene_reads_the_given_projects_assets_not_the_working_folders(tmp_path: Path,
                                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    here, there = _two_projects(tmp_path)
    room = json.loads((there / ROOM).read_text(encoding="utf-8"))
    room["entities"] = [e for e in room["entities"] if e["id"] != "x"]
    room["lights"] = [{"x": 10, "y": 10, "radius": 100, "color": "#ffffff", "cookie_id": "assets/cookie_there.png"}]
    (there / ROOM).write_bytes(json.dumps(room).encode("utf-8"))
    (there / "assets/cookie_there.png").write_bytes((there / "assets/sprites/door.png").read_bytes())  # (only the given project has it)
    (here / "assets/cookie_there.png").unlink(missing_ok=True)
    monkeypatch.chdir(here)
    assert tools.validate_scene(ROOM, str(there))["data"]["warnings"] == []
    (there / "assets/cookie_there.png").unlink()
    (here / "assets/cookie_there.png").write_bytes((there / "assets/sprites/door.png").read_bytes())  # (only the working folder's has it now)
    assert "cookie_there.png" in _text(tools.validate_scene(ROOM, str(there))["data"]["warnings"])


def test_validate_scene_without_a_room_checks_the_world_or_says_nothing_was_checked(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    here, there = _two_projects(tmp_path)
    monkeypatch.chdir(here)
    world = tools.validate_scene(None, str(there))
    assert world["ok"] is False and world["data"]["checked"] == [ROOM] and "NoSuchBehaviour" in _text(world)
    whole = tools.validate_scene(None, str(here))
    assert whole["ok"] is True and whole["data"]["checked"] == [ROOM] and "1 room" in whole["message"]
    empty = tmp_path / "empty"
    empty.mkdir()
    nothing = tools.validate_scene(None, str(empty))
    assert nothing["ok"] is False and "Nothing was checked" in nothing["message"] and nothing["data"]["checked"] == []


def test_a_prefab_of_the_given_project_is_found_from_any_working_folder(tmp_path: Path,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    """Another tool that took ``root`` and then used the working folder: ``apply_ops``' file path read the prefab
    catalogue of the folder it ran in."""
    here, there = _two_projects(tmp_path)
    catalogue = json.loads((there / "assets/prefabs.json").read_text(encoding="utf-8"))
    catalogue.append({**json.loads(json.dumps(catalogue[1])), "display_name": "Lantern", "id": "lantern"})
    (there / "assets/prefabs.json").write_bytes(json.dumps(catalogue).encode("utf-8"))
    monkeypatch.chdir(here)
    before = len(_entities_all(there))
    result = tools.apply_ops([{"type": "add_entity_from_prefab", "scene_path": ROOM, "prefab_name": "Lantern", "x": 5, "y": 5},
                              MIXED], str(there), validate=False)  # (an operation Studio can't take: the file path)
    assert result["results"][0]["ok"], result
    assert len(_entities_all(there)) == before + 1


def _entities_all(root: Path) -> list[dict[str, Any]]:
    return json.loads((root / ROOM).read_text(encoding="utf-8"))["entities"]


@pytest.mark.fast
def test_a_proposal_pins_the_object_the_reference_meant_when_it_was_made(tmp_path: Path) -> None:
    """Studio open: the proposal keeps the id the reference resolved to then, so accepting it later reaches the same
    object, and the same one a tool that inspected it reached."""
    from engine import authoring, authoring_session

    root = _project(tmp_path, "pinned", GUIDE, IMPOSTOR)
    changes = tools._studio_changes([{"type": "delete_entity", "scene_path": ROOM, "entity_id": "guide"}], str(root))
    assert changes is not None
    pins: list[dict[str, Any]] = []
    authoring.dry_run(authoring_session.open_project(root), changes, pins=pins)
    assert [p["entity_id"] for p in pins] == ["guide"] and _inspect(root, "guide") == "guide"


# --- the review's four forms (2026-12-28 r1) ----------------------------------------------------------------------


SHARED_A = _person("shared", "Cook", "First cook.")
SHARED_B = _person("shared", "Baker", "Second baker.")


@pytest.mark.parametrize("label", _one_fast(sorted(INTERFACES), "inspect_entity"))
@pytest.mark.parametrize("ref", ["shared", "Cook", "Baker"])
def test_two_objects_with_one_id_are_refused_by_every_tool_and_say_how_to_go_on(tmp_path: Path, label: str, ref: str) -> None:
    root = _project(tmp_path, "same_id", SHARED_A, SHARED_B)
    before = _digest(root)
    out = INTERFACES[label](root, ref)
    assert isinstance(out, dict) and not out.get("ok"), out
    text = _text(out)
    assert "'Cook'" in text and "'Baker'" in text and "give_entity_new_id" in text, text  # both named; the step that works
    assert _digest(root) == before  # byte-identical


# What the shared player / a placed prefab object has comes from its prefab; adding or setting keeps it.
PREFABS = [{"id": "elder", "name": "Elder", "sprite": PICTURE, "behaviours": ["Dialogue", "Health"],
            "behaviour_config": {"Dialogue": {"once": False, "dialogue": {"speaker": "Elder", "start": "root",
                                                                          "nodes": {"root": {"text": "Hello."}}}},
                                 "Health": {"max_hp": 5}}}]


def _prefab_project(tmp_path: Path, name: str) -> Path:
    root = _project(tmp_path, name, {"id": "elder_1", "name": "Elder", "prefab_id": "elder", "x": 300, "y": 200})
    path = root / "assets" / "prefabs.json"
    catalogue = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
    path.write_bytes(json.dumps(catalogue + [
        {"id": p["id"], "display_name": "Elder", "tags": [], "entity": {k: v for k, v in p.items() if k != "id"}}
        for p in PREFABS
    ]).encode("utf-8"))
    return root


def _apply_once(how: str, root: Path, ops_: list[dict[str, Any]]) -> Any:
    return tools.apply_ops(ops_ + ([MIXED] if how == "mixed" else []), str(root))


@pytest.mark.parametrize("how", _one_fast(["alone", "mixed"], "alone"))
def test_a_setting_on_a_prefab_object_keeps_the_prefabs_other_settings(tmp_path: Path, how: str) -> None:
    root = _prefab_project(tmp_path, "prefab_set")
    out = _apply_once(how, root, [{"type": "set_behaviour_params", "scene_path": ROOM, "entity_id": "elder_1",
                                   "behaviour_name": "Dialogue", "params": {"once": True}}])
    assert out["ok"], out
    config = _entities(root)["elder_1"]["behaviour_config"]["Dialogue"]
    assert config["once"] is True and config["dialogue"]["nodes"]["root"]["text"] == "Hello."


@pytest.mark.parametrize("how", _one_fast(["alone", "mixed"], "alone"))
def test_a_behaviour_added_to_a_prefab_object_keeps_the_prefabs(tmp_path: Path, how: str) -> None:
    root = _prefab_project(tmp_path, "prefab_add")
    out = _apply_once(how, root, [{"type": "set_behaviour_params", "scene_path": ROOM, "entity_id": "elder_1",
                                   "behaviour_name": "Wander", "params": {"speed": 20}}])
    assert out["ok"], out
    assert _entities(root)["elder_1"]["behaviours"] == ["Dialogue", "Health", "Wander"]


@pytest.mark.fast
def test_the_shared_player_is_not_written_over_through_a_room_file(tmp_path: Path) -> None:
    root = _project(tmp_path, "player")
    room = json.loads((root / ROOM).read_text(encoding="utf-8"))
    room["entities"] = [{"id": "player_1", "name": "Hero", "prefab_id": "player", "x": 10, "y": 10}]
    (root / ROOM).write_bytes(json.dumps(room).encode("utf-8"))
    before = _digest(root)
    out = _apply_once("mixed", root, [{"type": "set_behaviour_params", "scene_path": ROOM, "entity_id": "player_1",
                                       "behaviour_name": "Health", "params": {"max_hp": 9}}])
    assert not out["ok"] and "apply_changes" in _text(out) and _digest(root) == before


# A conversation kept on the object itself (``entity["dialogue"]``: what `mesh plan` writes).
def _own_dialogue_project(tmp_path: Path, name: str) -> Path:
    return _project(tmp_path, name, {"id": "npc", "name": "Npc", "x": 300, "y": 200, "sprite": PICTURE,
                                     "behaviours": ["Dialogue"],
                                     "dialogue": {"speaker": "Npc", "start": "root", "nodes": {"root": {"text": "Own."}}}})


@pytest.mark.parametrize("how", _one_fast(["alone", "mixed"], "alone"))
def test_a_partial_change_to_a_conversation_kept_on_the_object_keeps_the_rest(tmp_path: Path, how: str) -> None:
    root = _own_dialogue_project(tmp_path, f"own_{how}")
    out = _apply_once(how, root, [{"type": "edit_dialogue", "scene_path": ROOM, "entity_id": "npc",
                                   "patch": {"speaker": "Captain"}}])
    assert out["ok"], out
    said = tools.read_dialogue(ROOM, "npc", str(root))["dialogue"]
    assert said["speaker"] == "Captain" and said["nodes"]["root"]["text"] == "Own."  # nothing of it lost


@pytest.mark.fast
def test_a_null_inside_a_patch_is_refused_in_plain_words(tmp_path: Path) -> None:
    root = _project(tmp_path, "null", GUIDE)
    before = _digest(root)
    out = _apply_once("alone", root, [{"type": "edit_dialogue", "scene_path": ROOM, "entity_id": "guide",
                                       "patch": {"nodes": {"root": None}}}])
    assert not out["ok"] and "null" in _text(out) and _digest(root) == before


@pytest.mark.fast
def test_validate_scene_fails_for_a_listed_room_whose_file_is_missing(tmp_path: Path) -> None:
    root = _project(tmp_path, "missing", GUIDE)
    (root / ROOM).unlink()
    out = tools.validate_scene(None, str(root))
    assert not out["ok"] and ROOM in _text(out)


@pytest.mark.fast
def test_validate_scene_on_a_room_that_is_a_list_says_so(tmp_path: Path) -> None:
    root = _project(tmp_path, "listroom", GUIDE)
    (root / ROOM).write_bytes(b"[]")
    out = tools.validate_scene(ROOM, str(root))
    assert not out["ok"] and "object" in _text(out)


# --- the items file's operations (#1094): the same answer alone, in a batch, as an accepted proposal ---------------

ITEMS = "assets/data/items.json"


def _items_after(root: Path, how: str, changes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from engine import authoring, authoring_session

    extra = [{"op": "move_entity", "entity_id": "guide", "x": 11, "y": 12}]  # (another change in the same batch)
    if how == "alone":
        result = tools.apply_changes(changes, str(root))
    elif how == "in a batch":
        result = tools.apply_changes([*extra, *changes], str(root))
    else:  # the changes a proposal holds, run on Studio's project when the person accepts
        project = authoring_session.open_project(root)
        result = authoring.apply(project, changes)
        project.save()
    assert result["ok"] is True, result
    return json.loads((root / ITEMS).read_text(encoding="utf-8"))["items"]


@pytest.mark.parametrize("how", _one_fast(["alone", "in a batch", "proposal, accepted"], "alone"))
def test_item_operations_give_the_same_items_whichever_way_they_run(tmp_path: Path, how: str) -> None:
    root = _project(tmp_path, f"items_{how[:2]}", GUIDE)
    first = _items_after(root, how, [{"op": "add_item", "name": "Apple", "use": "heal", "amount": 5, "description": "Red."}])
    apple = next(i for i in first if i["name"] == "Apple")
    after = _items_after(root, "alone", [{"op": "set_item", "item_id": apple["id"], "description": "Green."}])
    changed = next(i for i in after if i["id"] == apple["id"])
    assert changed == {**apple, "description": "Green."}  # a partial set_item changes only what was given
    assert [i for i in after if i["id"] != apple["id"]] == [i for i in first if i["id"] != apple["id"]]


def test_item_operations_in_every_way_write_the_same_file(tmp_path: Path) -> None:
    written = []
    for how in ("alone", "in a batch", "proposal, accepted"):
        root = _project(tmp_path, f"same_{how[:2]}", GUIDE)
        _items_after(root, how, [{"op": "add_item", "name": "Apple", "use": "heal", "amount": 5}])
        written.append((root / ITEMS).read_bytes())
    assert written[0] == written[1] == written[2]


def _follow_the_message(tmp_path: Path, how: str) -> tuple[Path, int]:
    """Do exactly what the refusal says (an AI: the named change; a person: change one object's id in the room's file)."""
    root = _project(tmp_path, f"follow_{how}", SHARED_A, SHARED_B)
    first, second = [i for i, e in enumerate(json.loads((root / ROOM).read_text(encoding="utf-8"))["entities"])
                     if e["id"] == "shared"]
    message = _text(tools.apply_changes([{"op": "remove_entity", "entity_id": "shared"}], str(root)))
    assert "give_entity_new_id" in message and f"{second}}}" in message and str([first, second]) in message
    if how == "ai":
        assert tools.apply_changes([{"op": "give_entity_new_id", "index": second}], str(root))["ok"] is True
    else:
        room = json.loads((root / ROOM).read_text(encoding="utf-8"))
        room["entities"][second]["id"] = "baker_own"
        (root / ROOM).write_bytes(json.dumps(room).encode("utf-8"))
    return root, second


@pytest.mark.parametrize("how", _one_fast(["ai", "file"], "ai"))
def test_the_way_out_the_refusal_names_works_in_one_step_and_loses_nothing(tmp_path: Path, how: str) -> None:
    root, second = _follow_the_message(tmp_path, how)
    ids = [e["id"] for e in json.loads((root / ROOM).read_text(encoding="utf-8"))["entities"]]
    assert ids[second] != "shared" and ids.count("shared") == 1 and len(set(ids)) == len(ids)
    out = tools.apply_changes([{"op": "remove_entity", "entity_id": ids[second]}], str(root))  # (what Studio's Delete asks too)
    assert out["ok"] is True
    left = json.loads((root / ROOM).read_text(encoding="utf-8"))["entities"]
    assert [e["name"] for e in left if e["id"] == "shared"] == ["Cook"] and "Baker" not in _text(left)


@pytest.mark.fast
def test_studios_delete_copy_and_move_are_refused_on_a_shared_id_and_change_nothing(tmp_path: Path) -> None:
    """Studio's operations are these functions (``Studio.delete_selected`` -> ``remove_entity``, copy -> ``find_entity``, a
    drag -> ``move_entity``): none may reach one of two objects with an id, or both."""
    room = json.loads((_project(tmp_path, "studio", GUIDE, SHARED_A, SHARED_B) / ROOM).read_text(encoding="utf-8"))
    for call in (lambda: ops.remove_entity(room, "shared"), lambda: ops.find_entity(room, "shared"),
                 lambda: ops.move_entity(room, "shared", 1, 1), lambda: ops.set_entity_fields(room, "shared", scale=2)):
        with pytest.raises(ops.OpError, match="give_entity_new_id"):
            call()
    with pytest.raises(ops.OpError, match="own id|id of its own"):
        ops.give_entity_new_id(room, "r", next(i for i, e in enumerate(room["entities"]) if e["id"] == "guide"))


# --- every operation that changes an object keeps what the game gives it (review r2: P2-1) -------------------------

TARGETED = [  # (operation, its settings, the behaviour it changes)
    ("add_line", {"text": "New line"}, "Dialogue"),
    ("set_conversation", {"speaker": "Captain"}, "Dialogue"),
    ("set_dialogue_text", {"text": "New words"}, "Dialogue"),
    ("add_choice", {"node_id": "root", "text": "Ask"}, "Dialogue"),
    ("set_line", {"node_id": "root", "text": "Changed"}, "Dialogue"),
    ("set_show_when", {"require": ["met"], "forbid": []}, "ConditionalActivator"),
    ("set_trigger_zone", {"width": 64, "height": 64}, "TriggerVolume"),
    ("set_campfire", {"enabled": True}, "Campfire"),
    ("add_behaviour", {"behaviour": "Wander"}, "Wander"),
    ("set_behaviour_params", {"behaviour": "Health", "params": {"max_hp": 9}}, "Health"),
    ("set_behaviour_param", {"behaviour": "Health", "param": "max_hp", "value": 9}, "Health"),
]
WORDS = {"speaker": "Elder", "start": "root", "nodes": {"root": {"text": "Hello."}}}


def _own_words_person() -> dict[str, Any]:  # (words kept on the object itself, as `mesh plan` writes them)
    return {"id": "own_1", "name": "Own", "x": 300, "y": 200, "sprite": PICTURE, "behaviours": ["Dialogue", "Health"],
            "behaviour_config": {"Health": {"max_hp": 5}}, "dialogue": json.loads(json.dumps(WORDS))}


def _game_view(root: Path, entity_id: str) -> tuple[list[str], dict[str, Any], Any]:
    """What the game has for an object: its behaviours, their settings (the prefab's included), and the conversation it reads."""
    from engine.paths import project_content_roots, using_content_roots
    from engine.prefabs import get_prefab_manager, with_prefab

    entity = _entities(root)[entity_id]
    with using_content_roots(project_content_roots(root)):
        get_prefab_manager().load(force=True)
        seen = with_prefab(entity)
    config = json.loads(json.dumps(seen.get("behaviour_config") or {}))
    words = (config.get("Dialogue") or {}).get("dialogue")
    return ([b if isinstance(b, str) else b["type"] for b in seen.get("behaviours") or []], config,
            words if isinstance(words, dict) else seen.get("dialogue"))


@pytest.mark.parametrize(("op", "args", "target"), [pytest.param(*t, id=t[0], marks=[pytest.mark.fast] if t[0] == "add_line" else []) for t in TARGETED])
@pytest.mark.parametrize("kind", ["prefab", "own words"])
def test_an_operation_changes_only_what_it_was_asked_to_in_what_the_game_sees(
        tmp_path: Path, kind: str, op: str, args: dict[str, Any], target: str) -> None:
    if kind == "prefab":
        root = _prefab_project(tmp_path, f"view_p_{op}")
        who = "elder_1"
    else:
        root = _project(tmp_path, f"view_o_{op}", _own_words_person())
        who = "own_1"
    behaviours, config, words = _game_view(root, who)
    out = tools.apply_changes([{"op": op, "entity_id": who, **args}], str(root))
    assert out["ok"] is True, out
    after_behaviours, after_config, after_words = _game_view(root, who)
    assert set(behaviours) <= set(after_behaviours)  # (nothing the object had is gone)
    for name, before in config.items():
        if name == target:
            assert all(key in after_config[name] for key in before if key != "dialogue"), (name, before, after_config)
        else:
            assert after_config.get(name) == before, name  # (a behaviour the operation doesn't touch: exactly as it was)
    if words is not None and op not in ("set_line", "set_conversation", "set_dialogue_text"):
        assert set(words.get("nodes") or {}) <= set((after_words or {}).get("nodes") or {})  # (no line of it lost)
    if words is not None:
        assert (after_words or {}).get("nodes", {}).get("root") is not None  # (the opening is still there)


def _project_of(tmp_path: Path, name: str) -> Path:
    return tmp_path / name


ADDERS = [  # every operation that can add a Dialogue to an object that has none
    ("add_behaviour", {"behaviour": "Dialogue"}),
    ("set_behaviour_params", {"behaviour": "Dialogue", "params": {"once": True}}),
    ("set_conversation", {"speaker": "Captain"}),
    ("set_dialogue_text", {"text": "New words"}),
    ("add_line", {"text": "Another"}),
]


@pytest.mark.parametrize(("op", "args"), [pytest.param(*a, id=a[0], marks=[pytest.mark.fast] if a[0] == "add_behaviour" else []) for a in ADDERS])
def test_adding_a_dialogue_to_an_object_with_words_of_its_own_keeps_them(tmp_path: Path, op: str, args: dict[str, Any]) -> None:
    mute = {"id": "mute_1", "name": "Mute", "x": 300, "y": 200, "sprite": PICTURE,
            "dialogue": {"speaker": "Mute", "lines": ["One.", "Two."]}}
    root = _project(tmp_path, f"adder_{op}", mute)
    out = tools.apply_changes([{"op": op, "entity_id": "mute_1", **args}], str(root))
    assert out["ok"] is True, out
    text = json.dumps(_entities(root)["mute_1"])
    assert "One." in text and "Two." in text, text  # (the edit made no default conversation over them)
    edit = tools.apply_ops([{"type": "edit_dialogue", "scene_path": ROOM, "entity_id": "mute_1",
                             "patch": {"speaker": "Captain"}}], str(_project(tmp_path, f"adder_dlg_{op}", mute)))
    assert edit["ok"], edit
    kept = json.dumps(_entities(_project_of(tmp_path, f"adder_dlg_{op}"))["mute_1"])
    assert "One." in kept and "Two." in kept, kept  # (a later edit_dialogue doesn't erase the words either)


@pytest.mark.fast
def test_a_damaged_world_file_fails_the_validation_whatever_else_the_project_has(tmp_path: Path) -> None:
    root = _project(tmp_path, "damaged_world", GUIDE)
    (root / "cutscenes.json").write_bytes(b'{"cutscenes": []}')
    config = json.loads((root / "config.json").read_text(encoding="utf-8"))
    world = root / config["world_file"]
    world.write_bytes(world.read_bytes()[:20])
    out = tools.validate_scene(None, str(root))
    assert out["ok"] is False and "can't be read" in _text(out) and Path(config["world_file"]).name in _text(out), out


def _prime_then_change_the_prefab(tmp_path: Path, name: str) -> Path:
    """A server that has read the prefabs once; then the person changes the prefab's words on disk."""
    root = _prefab_project(tmp_path, name)
    assert tools.apply_changes([{"op": "add_behaviour", "entity_id": "elder_1", "behaviour": "Wander"}], str(root))["ok"]
    path = root / "assets" / "prefabs.json"
    catalogue = json.loads(path.read_text(encoding="utf-8"))
    next(e for e in catalogue if e["id"] == "elder")["entity"]["behaviour_config"]["Dialogue"]["dialogue"]["nodes"]["root"][
        "text"] = "NEW"
    path.write_bytes(json.dumps(catalogue).encode("utf-8"))
    return root


def _written_words(root: Path) -> str:
    return _entities(root)["elder_1"]["behaviour_config"]["Dialogue"]["dialogue"]["nodes"]["root"]["text"]


@pytest.mark.fast
def test_a_prefab_file_changed_while_the_server_runs_is_read_again_by_the_authoring_path(tmp_path: Path) -> None:
    root = _prime_then_change_the_prefab(tmp_path, "reload_authoring")
    assert tools.apply_changes([{"op": "set_behaviour_params", "entity_id": "elder_1", "behaviour": "Dialogue",
                                 "params": {"once": True}}], str(root))["ok"]
    assert _written_words(root) == "NEW"  # (not the words as first read)


@pytest.mark.fast
def test_a_prefab_file_changed_while_the_server_runs_is_read_again_by_the_file_path(tmp_path: Path) -> None:
    root = _prime_then_change_the_prefab(tmp_path, "reload_files")
    out = tools.apply_ops([{"type": "set_behaviour_params", "scene_path": ROOM, "entity_id": "elder_1",
                            "behaviour_name": "Dialogue", "params": {"once": True}}, MIXED], str(root))
    assert out["results"][0]["ok"], out
    assert _written_words(root) == "NEW"


@pytest.mark.fast
def test_a_damaged_prefab_file_is_answered_not_raised_and_plain_objects_still_work(tmp_path: Path) -> None:
    root = _prefab_project(tmp_path, "damaged_prefabs")
    (root / "assets" / "prefabs.json").write_bytes(b'[{"id": "elder"}]')
    for call in (lambda: tools.apply_changes([{"op": "set_behaviour_params", "entity_id": "elder_1", "behaviour": "Dialogue",
                                               "params": {"once": True}}], str(root)),
                 lambda: tools.apply_ops([{"type": "set_behaviour_params", "scene_path": ROOM, "entity_id": "elder_1",
                                           "behaviour_name": "Dialogue", "params": {"once": True}}, MIXED], str(root))):
        out = call()
        assert out.get("ok") is False and "prefabs.json can't be read" in _text(out), out


@pytest.mark.fast
def test_the_summary_of_a_change_names_the_setting_asked_for(tmp_path: Path) -> None:
    root = _prefab_project(tmp_path, "summary")
    out = tools.apply_changes([{"op": "set_behaviour_params", "entity_id": "elder_1", "behaviour": "Dialogue",
                                "params": {"once": True}}], str(root), dry_run=True)
    assert out["ok"] is True, out
    assert any("once" in line and "true" in line for line in out["summary"]), out["summary"]  # (a line of its own)
    assert len(out["summary"]) >= 3 and all(len(line) < 120 for line in out["summary"])  # (the settings one by one, not one cut-off block)


@pytest.mark.fast
def test_the_summary_never_hides_a_change_or_a_removal_behind_and_more(tmp_path: Path) -> None:
    from engine import authoring

    def person(lines: dict[str, Any]) -> dict[str, Any]:
        return {"id": "p", "name": "P", "behaviours": ["Dialogue"], "behaviour_config": {"Dialogue": {"dialogue": {
            "speaker": "P", "start": "n0", "nodes": lines}}}}

    before_nodes = {f"n{i}": {"text": f"old {i}"} for i in range(16)}
    after_nodes = {f"n{i}": {"text": f"new {i}"} for i in range(14)} | {"n14": {"text": "old 14"}}  # 14 rewritten, n15 removed
    lines = authoring.summarize({"rooms": {"r": {"entities": [person(before_nodes)]}}},
                                {"rooms": {"r": {"entities": [person(after_nodes)]}}})
    text = "\n".join(lines)
    assert "more settings" not in text and sum("new" in line for line in lines) == 14, lines
    assert "n15" in lines[0] or any("n15" in line for line in lines[:1]), lines  # (what is taken away comes first)


@pytest.mark.fast
def test_studios_copy_says_why_when_two_objects_share_the_id() -> None:
    from types import SimpleNamespace

    from engine.studio import Studio

    room = {"entities": [{"id": "dup", "name": "Ann"}, {"id": "dup", "name": "Bob"}]}
    said: list[tuple[str, bool]] = []
    fake = SimpleNamespace(selected="dup", clipboard=None, project=SimpleNamespace(scene=lambda: room),
                           _entity=lambda entity_id: None, _say=lambda text, ok=True: said.append((text, ok)))
    Studio.copy_selected(fake)  # type: ignore[arg-type]
    assert fake.clipboard is None and len(said) == 1 and said[0][1] is False and "give_entity_new_id" in said[0][0], said


# --- six fixes no test noticed being undone (review r2: P2-5) -----------------------------------------------------


@pytest.mark.fast
def test_setting_the_whole_conversation_drops_the_stale_copy_kept_on_the_object(tmp_path: Path) -> None:
    root = _own_dialogue_project(tmp_path, "stale_copy")
    new = {"speaker": "Z", "start": "root", "nodes": {"root": {"text": "New."}}}
    out = tools.apply_changes([{"op": "set_behaviour_param", "entity_id": "npc", "behaviour": "Dialogue",
                                "param": "dialogue", "value": new}], str(root))
    assert out["ok"] is True, out
    entity = _entities(root)["npc"]
    assert "dialogue" not in entity and entity["behaviour_config"]["Dialogue"]["dialogue"] == new  # (one conversation)


@pytest.mark.fast
def test_removing_a_behaviour_from_a_prefab_object_keeps_the_prefabs_others(tmp_path: Path) -> None:
    root = _prefab_project(tmp_path, "remove_prefab")
    assert tools.apply_changes([{"op": "remove_behaviour", "entity_id": "elder_1", "behaviour": "Health"}], str(root))["ok"]
    behaviours, config, _words = _game_view(root, "elder_1")
    assert behaviours == ["Dialogue"] and config["Dialogue"]["dialogue"]["nodes"]["root"]["text"] == "Hello."


def test_a_relative_prefab_path_is_the_given_projects_not_the_working_folders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.ai_ops import AIOps

    here, there = _project(tmp_path, "here", GUIDE), _prefab_project(tmp_path, "there")
    other = tmp_path / "lantern_prefabs.json"
    other.write_bytes(b"[]")
    (there / "mine.json").write_bytes((there / "assets" / "prefabs.json").read_bytes())
    monkeypatch.chdir(here)
    count = lambda: len(json.loads((there / ROOM).read_text(encoding="utf-8"))["entities"])  # noqa: E731
    before = count()
    result = AIOps(base_dir=there).add_entity_from_prefab(ROOM, "Elder", 5, 5, prefab_path="mine.json")
    assert result.ok, result.message
    assert count() == before + 1


@pytest.mark.fast
def test_read_dialogue_shows_the_conversation_the_game_reads_when_there_are_two(tmp_path: Path) -> None:
    both = {"id": "npc", "name": "Npc", "x": 1, "y": 1, "sprite": PICTURE, "behaviours": ["Dialogue"],
            "dialogue": {"speaker": "Own", "start": "root", "nodes": {"root": {"text": "Own words."}}},
            "behaviour_config": {"Dialogue": {"dialogue": {"speaker": "Config", "start": "root",
                                                           "nodes": {"root": {"text": "Config words."}}}}}}
    root = _project(tmp_path, "two_conversations", both)
    assert tools.read_dialogue(ROOM, "npc", str(root))["dialogue"]["nodes"]["root"]["text"] == "Config words."


def _run_plan(root: Path, monkeypatch: pytest.MonkeyPatch, name: str, lines: list[str]) -> None:
    from engine.tooling.plan_executor import PlanExecutor
    from engine.tooling.plan_types import Action, Plan

    monkeypatch.chdir(root)
    plan = Plan(wizard="test", version=1, inputs={}, actions=[Action(type="add_npc_dialogue", args={
        "scene_path": ROOM, "npc_name": name, "lines": lines}, description="words")])
    PlanExecutor(dry_run=False, safe_paths_only=False).execute(plan)


def test_mesh_plan_refuses_two_objects_of_one_name_and_changes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _project(tmp_path, "plan_twins", TWIN_A, TWIN_B)
    before = _digest(root)
    with pytest.raises(ValueError, match="Twin"):
        _run_plan(root, monkeypatch, "Twin", ["Hi"])
    assert _digest(root) == before


@pytest.mark.fast
def test_mesh_plan_writes_the_lines_where_the_game_reads_them(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _project(tmp_path, "plan_where", GUIDE)  # (its conversation is in the Dialogue config: the game reads that first)
    _run_plan(root, monkeypatch, "Guide", ["Halt!"])
    guide = _entities(root)["guide"]
    assert guide["behaviour_config"]["Dialogue"]["dialogue"]["lines"] == ["Halt!"]


# --- every operation of the catalogue that takes an object, added to, taken away from, or unrelated (review r3) ------------

PLAN: dict[str, tuple[dict[str, Any], str | None]] = {  # (settings, the behaviour it takes away, if any)
    **{op: (args, None) for op, args, _t in TARGETED},
    "set_show_when": ({"require": [], "forbid": []}, None),
    "remove_trigger_zone": ({}, None), "remove_water": ({}, None), "reset_animation": ({}, None),
    "set_picture_rules": ({"rules": []}, None), "set_start_rules": ({"rules": []}, None),
    "set_animation": ({"clips": {}}, None), "remove_behaviour": ({"behaviour": "Health"}, "Health"),
    "set_clip": ({"name": "idle_down", "spec": None}, None),
    "move_entity": ({"x": 12, "y": 34}, None), "rename_entity": ({"name": "Renamed"}, None),
    "set_picture": ({"sprite": PICTURE}, None), "set_look": ({"scale": 1.5}, None), "set_solid": ({"solid": True}, None),
    "set_collider": ({"kind": "box"}, None), "set_door": ({"style": "passage"}, None),
    "set_water": ({"preset": "pond"}, None), "set_shadows": ({"cast": True}, None),
    "set_entity_fields": ({"fields": {"scale": 1.5}}, None), "animation_use_picture": ({}, None),
    "remove_choice": ({"node_id": "root", "index": 0}, None), "remove_line": ({"node_id": "root"}, None),
    "set_choice": ({"node_id": "root", "index": 0, "text": "x"}, None),
    "set_sound_emitter": ({"enabled": False}, None),
    "link_answer": ({"node_id": "root", "index": 0, "quest": "q", "step": "start"}, None),  # (the quests' file: engine.project_ops_quests)
    "add_errand": ({"item": "old_key"}, None),  # (likewise)
}
SETUP: dict[str, list[dict[str, Any]]] = {
    "animation_use_picture": [{"op": "set_picture", "sprite": PICTURE}],
    "set_door": [{"op": "add_behaviour", "behaviour": "SceneTransition"}],
    "set_choice": [{"op": "add_choice", "node_id": "root", "text": "Ask"}],
    "remove_choice": [{"op": "add_choice", "node_id": "root", "text": "Ask"}],
    "remove_line": [{"op": "add_line", "text": "A second line"}],
    "link_answer": [{"op": "add_choice", "node_id": "root", "text": "Ask"}, {"op": "add_quest", "title": "Q", "steps": ["a"]}],
}
DATA_OPS = ("add_quest",)  # (operations of the project's data files: they name no object)
EXEMPT = {"remove_entity": "deletes the object itself",
          "make_template": "only notes where the object came from (placed_from); its behaviours are untouched",
          "update_template": "changes the template and its copies, never the object it reads (tests/test_project_data_templates.py)"}


def _catalogue_ops_taking_an_object() -> set[str]:
    from engine import authoring

    return {row["op"] for row in authoring.describe() if any(p["name"] == "entity_id" for p in row["params"])}


@pytest.mark.fast
def test_the_family_lists_every_operation_of_the_catalogue_that_takes_an_object() -> None:
    """A new operation that takes an object is refused here until it is added to PLAN (or EXEMPT, with its reason)."""
    assert _catalogue_ops_taking_an_object() - set(PLAN) - set(EXEMPT) == set()
    assert set(PLAN) <= _catalogue_ops_taking_an_object()


@pytest.mark.parametrize("op", _one_fast(sorted(PLAN), "remove_trigger_zone"))
@pytest.mark.parametrize("kind", ["prefab", "own words"])
def test_no_operation_of_the_catalogue_loses_what_the_game_gives_an_object(tmp_path: Path, kind: str, op: str) -> None:
    args, removes = PLAN[op]
    if kind == "prefab":
        root, who = _prefab_project(tmp_path, f"cat_p_{op}"), "elder_1"
    else:
        root, who = _project(tmp_path, f"cat_o_{op}", _own_words_person()), "own_1"
    for step in SETUP.get(op, []):  # (what the operation needs to be there: a door, a choice, a second line)
        assert tools.apply_changes([step if step["op"] in DATA_OPS else {"entity_id": who, **step}], str(root))["ok"]
    behaviours, config, words = _game_view(root, who)
    if op == "remove_line":  # (a line other than the opening)
        args = {"node_id": next(n for n in words["nodes"] if n != "root")}
    out = tools.apply_changes([{"op": op, "entity_id": who, **args}], str(root))
    assert out["ok"] is True, (op, out)  # (an entry the operation always refuses would test nothing)
    after_behaviours, after_config, after_words = _game_view(root, who)
    assert set(behaviours) - {removes} <= set(after_behaviours), (op, behaviours, after_behaviours)  # (nothing else lost)
    if words is not None and op not in ("set_line", "set_conversation", "set_dialogue_text", "remove_line", "remove_choice"):
        assert after_words is not None and set(words.get("nodes") or {}) <= set(after_words.get("nodes") or {}), op


def test_taking_something_away_from_a_prefab_object_keeps_the_rest_and_writes_nothing_when_there_is_nothing_to_take(
        tmp_path: Path) -> None:
    root = _prefab_project(tmp_path, "nothing_to_take")
    before = _digest(root)
    for op, args in (("set_show_when", {"require": [], "forbid": []}), ("remove_trigger_zone", {}), ("remove_water", {}),
                     ("reset_animation", {}), ("set_picture_rules", {"rules": []})):
        tools.apply_changes([{"op": op, "entity_id": "elder_1", **args}], str(root))
    assert _digest(root) == before or _game_view(root, "elder_1")[0] == ["Dialogue", "Health"]
    assert _game_view(root, "elder_1")[0] == ["Dialogue", "Health"]
    # (taking away one the prefab gives: the others stay)
    assert tools.apply_changes([{"op": "remove_behaviour", "entity_id": "elder_1", "behaviour": "Health"}], str(root))["ok"]
    assert _game_view(root, "elder_1")[0] == ["Dialogue"]


@pytest.mark.fast
def test_taking_away_a_behaviour_the_prefab_itself_gives_removes_that_one_only(tmp_path: Path) -> None:
    """Through `_drop_behaviour` (set_show_when with nothing): with its first lines undone the removal did nothing, silently."""
    root = _prefab_project(tmp_path, "drop_given")
    path = root / "assets" / "prefabs.json"
    catalogue = json.loads(path.read_text(encoding="utf-8"))
    entry = next(e for e in catalogue if e["id"] == "elder")
    entry["entity"]["behaviours"] = ["Dialogue", "Health", "ConditionalActivator"]
    entry["entity"]["behaviour_config"]["ConditionalActivator"] = {"require_flags": ["met"]}
    path.write_bytes(json.dumps(catalogue).encode("utf-8"))
    assert _game_view(root, "elder_1")[0] == ["Dialogue", "Health", "ConditionalActivator"]
    out = tools.apply_changes([{"op": "set_show_when", "entity_id": "elder_1", "require": [], "forbid": []}], str(root))
    assert out["ok"] is True, out
    assert _game_view(root, "elder_1")[0] == ["Dialogue", "Health"]
