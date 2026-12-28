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


@pytest.mark.parametrize("how", HOWS)
def test_a_partial_change_keeps_the_rest_of_the_conversation(tmp_path: Path, how: str) -> None:
    """The audit's case: {"dialogue": {"speaker": "Captain"}} changed the speaker and erased every line."""
    root = _talker(tmp_path, "partial")
    room = _the_room_after(root, how, [_set_params({"dialogue": {"speaker": "Captain"}})])
    dialogue = next(e for e in room["entities"] if e["id"] == "guide")["behaviour_config"]["Dialogue"]["dialogue"]
    assert dialogue == {**DIALOGUE, "speaker": "Captain"}


@pytest.mark.parametrize("how", HOWS)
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


@pytest.mark.parametrize("how", HOWS)
def test_several_settings_of_a_new_behaviour_in_one_batch(tmp_path: Path, how: str) -> None:
    """Two operations on an object that lacks Health: the second sees the first's behaviour (it was "already has Health")."""
    root = _talker(tmp_path, "health")
    room = _the_room_after(root, how, [_set_params({"max_hp": 9}, "Health"), _set_params({"invulnerable": True}, "Health")])
    config = next(e for e in room["entities"] if e["id"] == "guide")["behaviour_config"]["Health"]
    assert config["max_hp"] == 9.0 and config["invulnerable"] is True
    assert next(e for e in room["entities"] if e["id"] == "guide")["behaviours"].count("Health") == 1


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


@pytest.mark.parametrize("working_in", ["another project", "the project itself", "the folder above"])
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


@pytest.mark.parametrize("label", sorted(INTERFACES))
@pytest.mark.parametrize("ref", ["shared", "Cook", "Baker"])
def test_two_objects_with_one_id_are_refused_by_every_tool_and_say_how_to_go_on(tmp_path: Path, label: str, ref: str) -> None:
    root = _project(tmp_path, "same_id", SHARED_A, SHARED_B)
    before = _digest(root)
    out = INTERFACES[label](root, ref)
    assert isinstance(out, dict) and not out.get("ok"), out
    text = _text(out)
    assert "'Cook'" in text and "'Baker'" in text and "Studio" in text, text  # both named; what a person does
    assert _digest(root) == before  # byte-identical


# What the shared player / a placed prefab object has comes from its prefab; adding or setting keeps it.
PREFABS = [{"id": "elder", "name": "Elder", "sprite": PICTURE, "behaviours": ["Dialogue", "Wander"],
            "behaviour_config": {"Dialogue": {"once": False, "dialogue": {"speaker": "Elder", "start": "root",
                                                                          "nodes": {"root": {"text": "Hello."}}}},
                                 "Wander": {"radius": 40}}}]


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


@pytest.mark.parametrize("how", ["alone", "mixed"])
def test_a_setting_on_a_prefab_object_keeps_the_prefabs_other_settings(tmp_path: Path, how: str) -> None:
    root = _prefab_project(tmp_path, "prefab_set")
    out = _apply_once(how, root, [{"type": "set_behaviour_params", "scene_path": ROOM, "entity_id": "elder_1",
                                   "behaviour_name": "Dialogue", "params": {"once": True}}])
    assert out["ok"], out
    config = _entities(root)["elder_1"]["behaviour_config"]["Dialogue"]
    assert config["once"] is True and config["dialogue"]["nodes"]["root"]["text"] == "Hello."


@pytest.mark.parametrize("how", ["alone", "mixed"])
def test_a_behaviour_added_to_a_prefab_object_keeps_the_prefabs(tmp_path: Path, how: str) -> None:
    root = _prefab_project(tmp_path, "prefab_add")
    out = _apply_once(how, root, [{"type": "set_behaviour_params", "scene_path": ROOM, "entity_id": "elder_1",
                                   "behaviour_name": "Health", "params": {"max_hp": 9}}])
    assert out["ok"], out
    assert _entities(root)["elder_1"]["behaviours"] == ["Dialogue", "Wander", "Health"]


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


@pytest.mark.parametrize("how", ["alone", "mixed"])
def test_a_partial_change_to_a_conversation_kept_on_the_object_keeps_the_rest(tmp_path: Path, how: str) -> None:
    root = _own_dialogue_project(tmp_path, f"own_{how}")
    out = _apply_once(how, root, [{"type": "edit_dialogue", "scene_path": ROOM, "entity_id": "npc",
                                   "patch": {"speaker": "Captain"}}])
    assert out["ok"], out
    said = tools.read_dialogue(ROOM, "npc", str(root))["dialogue"]
    assert said["speaker"] == "Captain" and said["nodes"]["root"]["text"] == "Own."  # nothing of it lost


def test_a_null_inside_a_patch_is_refused_in_plain_words(tmp_path: Path) -> None:
    root = _project(tmp_path, "null", GUIDE)
    before = _digest(root)
    out = _apply_once("alone", root, [{"type": "edit_dialogue", "scene_path": ROOM, "entity_id": "guide",
                                       "patch": {"nodes": {"root": None}}}])
    assert not out["ok"] and "null" in _text(out) and _digest(root) == before


def test_validate_scene_fails_for_a_listed_room_whose_file_is_missing(tmp_path: Path) -> None:
    root = _project(tmp_path, "missing", GUIDE)
    (root / ROOM).unlink()
    out = tools.validate_scene(None, str(root))
    assert not out["ok"] and ROOM in _text(out)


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


@pytest.mark.parametrize("how", ["alone", "in a batch", "proposal, accepted"])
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
