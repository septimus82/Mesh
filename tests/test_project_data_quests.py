"""The quest operations of the Studio forms (F5): ``add_quest``, ``set_quest``, ``remove_quest``, ``link_answer``, on the
shared base of ``Project.data`` (``tests/test_project_data_items.py``).

Every test runs on a real project on disk and goes in by a production way: ``authoring_session.apply`` (what MCP's
``apply_changes`` and ``mesh author`` use), the old AI quest tools through ``tools.apply_ops``, Mesh Studio's own proposals
(a Studio session in its own process), or ``Project`` as Studio drives it. A refusal changes no file: the bytes of every
file are compared. The pure rules (``engine.project_ops_quests``) are checked on documents, one fast case for each."""

from __future__ import annotations

import copy
import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest

from engine import authoring, authoring_session
from engine import project_ops as ops
from engine.mcp_server import tools
from engine.project_scaffold import create_project
from engine.studio_project import Project

pytestmark = pytest.mark.integration  # (a real project on disk, as the items' tests)

WORLD = "packs/core_regions/worlds/main.json"
QUESTS = "assets/data/quests.json"
START = "packs/core_regions/scenes/start.json"
REPO = Path(__file__).resolve().parents[1]

# A quest as a person may have written it: fields no form knows (a colour, a note on a step), a trigger no form knows (a
# zone), a trigger an answer makes, and a reward with more than gold.
WOLF: dict[str, Any] = {
    "id": "wolf", "title": "Wolf", "description": "Hunt it.", "toast_colour": "red", "auto_start": False,
    "stages": [{"id": "find", "title": "Find", "text": "Find it", "note": 1,
                "start_on_event": {"type": "dialogue_choice", "payload": {"choice_id": "old_answer"}}},
               {"id": "slay", "title": "Slay", "complete_on": {"type": "entered_zone", "payload": {"zone": "den"}}}],
    "reward": {"gold": 5, "inc_counters": {"fame": 1}}}
OTHER: dict[str, Any] = {"id": "other", "title": "Other", "stages": [{"id": "s", "title": "S"}]}


@pytest.fixture(scope="module")
def made(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("quests") / "game"
    create_project(root, "Game", template_id="blank")
    return root


@pytest.fixture()
def root(made: Path, tmp_path: Path) -> Path:
    return Path(shutil.copytree(made, tmp_path / "game", copy_function=shutil.copy2))


def _open(root: Path) -> Project:
    project = Project.open(root, WORLD)
    assert project is not None
    return project


def _tree(root: Path) -> dict[str, tuple[bytes, int]]:
    """Every file with its bytes and modification time (the ``.mesh`` folder, the ownership lock, aside)."""
    return {p.relative_to(root).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns)
            for p in sorted(root.rglob("*")) if p.is_file() and ".mesh" not in p.relative_to(root).parts}


def _quests(root: Path) -> Any:
    return json.loads((root / QUESTS).read_text(encoding="utf-8"))["quests"]


def _by_id(root: Path) -> dict[str, dict[str, Any]]:
    found = _quests(root)
    return {k: {"id": k, **v} for k, v in found.items()} if isinstance(found, dict) else {q["id"]: q for q in found}


def _file(root: Path, form: str, *quests: dict[str, Any], eol: str = "\n", indent: Any = 2) -> bytes:
    """The quests file in the form named: ``list``, ``object`` (the key is the id, the entry has none of its own)."""
    body: Any = [copy.deepcopy(q) for q in quests] if form == "list" else {
        q["id"]: {k: v for k, v in copy.deepcopy(q).items() if k != "id"} for q in quests}
    text = json.dumps({"quests": body}, indent=indent) + "\n"
    data = text.replace("\n", eol).encode("utf-8")
    (root / QUESTS).parent.mkdir(parents=True, exist_ok=True)
    (root / QUESTS).write_bytes(data)
    return data


def _apply(root: Path, changes: list[dict[str, Any]]) -> dict[str, Any]:
    return authoring_session.apply(root, changes)


def _refused(root: Path, changes: list[dict[str, Any]], *words: str) -> str:
    """The changes are refused, in words that include ``words``, and no file is a byte different."""
    before = _tree(root)
    result = _apply(root, changes)
    assert result["ok"] is False, result
    message = json.dumps(result)
    for word in words:
        assert word in message, (word, message)
    assert _tree(root) == before
    return message


def _put(project: Project, *entities: dict[str, Any]) -> None:
    project.edit_scene(lambda scene: {**scene, "entities": [*scene["entities"], *entities]})


def _hunter(**choice: Any) -> dict[str, Any]:
    answer = {"text": "I'll help", **choice}
    return {"id": "hunter", "name": "Hunter", "x": 96, "y": 96, "behaviours": ["Dialogue"], "behaviour_config": {
        "Dialogue": {"dialogue": {"speaker": "Hunter", "start": "a", "nodes": {"a": {"text": "Hi", "choices": [answer]}}}}}}


def _choice(root: Path, who: str = "hunter") -> dict[str, Any]:
    scene = json.loads((root / START).read_text(encoding="utf-8"))
    entity = next(e for e in scene["entities"] if e["id"] == who)
    return dict(entity["behaviour_config"]["Dialogue"]["dialogue"]["nodes"]["a"]["choices"][0])


def _with_hunter(root: Path, form: str = "list", *quests: dict[str, Any], **choice: Any) -> None:
    project = _open(root)
    _put(project, _hunter(**choice))
    project.save()
    _file(root, form, *quests)


LINK = {"op": "link_answer", "entity_id": "hunter", "node_id": "a", "index": 0}


# --- the operations: both forms of the file --------------------------------------------------------------------------
@pytest.mark.parametrize("form", ["list", "object"])
def test_add_quest_keeps_the_forms_other_quests_whole_and_in_order(root: Path, form: str) -> None:
    before = _file(root, form, WOLF, OTHER)
    done = _apply(root, [{"op": "add_quest", "title": "Wolf Pelts", "description": "Bring five.", "gold": 20, "xp": 10,
                          "flags": ["met_hunter"], "steps": ["Bring the pelts", {"title": "Return", "text": "Go back"}]}])
    assert done["ok"], done
    assert done["created"] == {"0": "wolf_pelts"} and "New quest: Wolf Pelts" in done["summary"]
    found = _quests(root)
    assert list(found if form == "object" else [q["id"] for q in found]) == ["wolf", "other", "wolf_pelts"]
    mine = _by_id(root)
    assert mine["wolf"] == WOLF and mine["other"] == OTHER
    quest = mine["wolf_pelts"]
    assert (quest["title"], quest["description"], quest["auto_start"]) == ("Wolf Pelts", "Bring five.", False)
    assert quest["reward"] == {"gold": 20, "xp": 10, "set_flags": {"met_hunter": True}}
    assert [(s["id"], s["title"]) for s in quest["stages"]] == [("bring_the_pelts", "Bring the pelts"), ("return", "Return")]
    assert ("id" in (found["wolf_pelts"] if form == "object" else found[-1])) is (form == "list")  # (an object holding them: the key is the id)
    text = (root / QUESTS).read_bytes()
    assert text.startswith(before[:before.index(b"]" if form == "list" else b"}\n}")][:80])  # (what was there is left as it was)


def test_a_quest_made_from_a_title_gets_an_id_no_quest_has_and_a_title_never_changes_it(root: Path) -> None:
    _file(root, "list", OTHER)
    assert _apply(root, [{"op": "add_quest", "title": "Other", "steps": ["x"]}, {"op": "add_quest", "title": "Other", "steps": ["x"]}]
                  )["created"] == {"0": "other_2", "1": "other_3"}
    done = _apply(root, [{"op": "set_quest", "quest": "other_2", "title": "A new name"}])
    assert done["ok"] and "Changed quest: A new name (title 'Other' -> 'A new name')" in done["summary"]
    assert [q["id"] for q in _quests(root)] == ["other", "other_2", "other_3"]  # (renaming changed the title only)


@pytest.mark.parametrize("form", ["list", "object"])
def test_set_quest_writes_what_it_is_given_and_nothing_else(root: Path, form: str) -> None:
    _file(root, form, WOLF, OTHER)
    done = _apply(root, [{"op": "set_quest", "quest": "wolf", "title": "Wolves", "xp": 3, "flags": ["wolves_done"]}])
    assert done["ok"], done
    wolf = _by_id(root)["wolf"]
    assert wolf == {**WOLF, "title": "Wolves", "reward": {"gold": 5, "inc_counters": {"fame": 1}, "xp": 3,
                                                          "set_flags": {"wolves_done": True}}}
    assert _by_id(root)["other"] == OTHER
    assert ("id" in (_quests(root)["wolf"] if form == "object" else _quests(root)[0])) is (form == "list")


def test_nothing_is_written_when_what_is_given_is_what_the_quest_has(root: Path) -> None:
    data = _file(root, "list", WOLF, OTHER)
    done = authoring_session.apply(root, [{"op": "set_quest", "quest": "wolf", "title": "Wolf", "gold": 5, "start": "answer",
                                           "steps": [{"id": "find"}, {"id": "slay"}]}])
    assert done["ok"], done
    assert (root / QUESTS).read_bytes() == data
    project = _open(root)
    authoring.apply(project, [{"op": "set_quest", "quest": "wolf", "title": "Wolf"}])
    assert not project.is_dirty and not project.can_undo()


def test_a_step_given_by_its_id_keeps_its_triggers_and_unknown_fields(root: Path) -> None:
    _file(root, "list", WOLF)
    done = _apply(root, [{"op": "set_quest", "quest": "wolf", "steps": [{"id": "find", "title": "Track it"}, {"id": "slay"},
                                                                         "Come home"]}])
    assert done["ok"], done
    stages = _by_id(root)["wolf"]["stages"]
    assert stages[0] == {**WOLF["stages"][0], "title": "Track it"}  # (its note and the answer that starts it stay)
    assert stages[1] == WOLF["stages"][1]  # (the zone that finishes it: a trigger no form knows, whole)
    assert stages[2] == {"id": "come_home", "title": "Come home"}
    assert any("adds step 'Come home'" in line for line in done["summary"])


def test_a_step_given_as_null_loses_that_field_and_a_step_not_given_goes(root: Path) -> None:
    _file(root, "list", WOLF)
    done = _apply(root, [{"op": "set_quest", "quest": "wolf", "steps": [{"id": "find", "note": None}]}])
    assert done["ok"], done
    assert _by_id(root)["wolf"]["stages"] == [{k: v for k, v in WOLF["stages"][0].items() if k != "note"}]
    summary = json.dumps(done["summary"])
    assert "removes step 'Slay'" in summary and "step 'Find' note 1 -> (none)" in summary
    assert summary.index("removes step 'Slay'") < summary.index("note 1")  # (what is taken away is said first)


def test_the_file_as_a_person_wrote_it_is_not_a_byte_different_where_nothing_changed(root: Path) -> None:
    """CRLF, tabs, a BOM, an object holding the quests by id: only the entry that changed is rewritten."""
    data = b"\xef\xbb\xbf" + _file(root, "object", WOLF, OTHER, eol="\r\n", indent="\t")
    (root / QUESTS).write_bytes(data)
    assert _apply(root, [{"op": "set_quest", "quest": "other", "title": "Other!"}])["ok"]
    after = (root / QUESTS).read_bytes()
    assert after.startswith(b"\xef\xbb\xbf") and b"\r\n" in after and b"\n" not in after.replace(b"\r\n", b"")
    wolf = data[data.index(b'\t\t"wolf"'):data.index(b'\t\t"other"')]
    assert wolf in after  # (the quest nobody changed: byte for byte)
    assert b'"title": "Other!"' in after and b'"id": "other"' not in after  # (no id of its own made for it)
    assert json.loads(after.decode("utf-8-sig"))["quests"]["other"] == {k: v for k, v in OTHER.items() if k != "id"} | {"title": "Other!"}


def test_one_undo_takes_back_a_whole_batch_and_one_save_writes_it(root: Path) -> None:
    _file(root, "list", WOLF)
    project = _open(root)
    authoring.apply(project, [{"op": "add_quest", "title": "Two", "steps": ["a"]},
                              {"op": "set_quest", "quest": "wolf", "title": "Wolves"},
                              {"op": "remove_quest", "quest": "@0"}])
    assert [q["title"] for q in project.data[QUESTS]["quests"]] == ["Wolves"]
    project.undo()
    assert [q["title"] for q in project.data[QUESTS]["quests"]] == ["Wolf"] and not project.is_dirty
    project.redo()
    project.save()
    assert [q["title"] for q in _quests(root)] == ["Wolves"]


# --- refusals --------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("change", "words"), [
    ({"op": "add_quest", "title": "", "steps": ["a"]}, ("needs a title",)),
    ({"op": "add_quest", "title": "No steps"}, ("at least one step",)),
    ({"op": "add_quest", "title": "No steps", "steps": []}, ("at least one step",)),
    ({"op": "add_quest", "title": "Bad", "steps": ["a"], "gold": -5}, ("Gold can't be below 0",)),
    ({"op": "add_quest", "title": "Bad", "steps": ["a"], "xp": float("inf")}, ("Experience must be a number",)),
    ({"op": "add_quest", "title": "Bad", "steps": ["a"], "gold": True}, ("Gold must be a number",)),
    ({"op": "add_quest", "title": "Bad", "steps": ["a"], "start": "sometime"}, ("start must be one of",)),
    ({"op": "add_quest", "title": "Bad", "steps": ["a"], "flags": ["two words"]}, ("can't be a flag name",)),
    ({"op": "add_quest", "title": "Bad", "steps": [7]}, ("Step 1 must be a title or an object",)),
    ({"op": "add_quest", "title": "Bad", "steps": [{"text": "no title"}]}, ("Step 1 needs a title",)),
    ({"op": "add_quest", "title": "Bad", "steps": [{"id": "a", "title": "A"}, {"id": "a", "title": "B"}]}, ("Two steps have the id 'a'",)),
    ({"op": "add_quest", "title": "Bad\nline", "steps": ["a"]}, ("plain text",)),
    ({"op": "add_quest", "title": "Bad", "steps": ["a"], "quest_id": "has space"}, ("letters, digits",)),
    ({"op": "add_quest", "title": "Dup", "steps": ["a"], "quest_id": "wolf"}, ("already a quest with the id 'wolf'",)),
    ({"op": "set_quest", "quest": "nope", "title": "x"}, ("There is no quest 'nope'", "wolf")),
    ({"op": "set_quest", "quest": "wolf", "title": " "}, ("needs a title",)),
    ({"op": "set_quest", "quest": "wolf", "steps": []}, ("at least one step",)),
    ({"op": "set_quest", "quest": "wolf", "fields": {"reward": {"items": {"coin": 5}}}}, ("reward.unknown_field",)),
    ({"op": "set_quest", "quest": "wolf", "fields": 5}, ("fields must be an object",)),
    ({"op": "remove_quest", "quest": "nope"}, ("There is no quest 'nope'",)),
    ({"op": "set_quest", "quest": "wolf", "id": "other"}, ("unknown setting",)),
])
def test_what_cant_be_written_is_refused_in_words_and_changes_no_file(root: Path, change: dict[str, Any],
                                                                      words: tuple[str, ...]) -> None:
    _file(root, "list", WOLF, OTHER)
    _refused(root, [{"op": "add_quest", "title": "Fine", "steps": ["a"]}, change], *words)  # (a batch: none of it is written)


def test_two_quests_with_one_title_are_refused_by_title_and_found_by_id(root: Path) -> None:
    _file(root, "list", WOLF, {**OTHER, "title": "Wolf"})
    _refused(root, [{"op": "set_quest", "quest": "Wolf", "xp": 1}], "2 quests are called 'Wolf'", "use an id")
    assert _apply(root, [{"op": "set_quest", "quest": "other", "xp": 1}])["ok"]


# --- removing: what still names a quest ---------------------------------------------------------------------------------
def test_a_quest_an_object_names_is_not_removed_and_the_places_are_said(root: Path) -> None:
    project = _open(root)
    giver = {"id": "elder", "name": "Elder", "x": 10, "y": 10, "behaviours": ["QuestGiver"],
             "behaviour_config": {"QuestGiver": {"quest_id": "wolf"}}}
    hook = {"id": "scout", "name": "Scout", "x": 20, "y": 20, "behaviours": [{"type": "QuestHook", "params": {"quest_id": "wolf"}}]}
    _put(project, giver, hook)
    project.save()
    _file(root, "list", WOLF, OTHER)
    said = _refused(root, [{"op": "remove_quest", "quest": "wolf"}], "'Wolf' is still used in", ": Elder (QuestGiver)",
                    ": Scout (QuestHook)", "wasn't removed")
    assert "Other" not in said
    assert _apply(root, [{"op": "remove_quest", "quest": "other"}])["ok"]  # (the other one is named by nothing)
    assert [q["id"] for q in _quests(root)] == ["wolf"]


@pytest.mark.parametrize("form", ["list", "object"])
def test_removing_a_quest_takes_that_one_and_says_so_first(root: Path, form: str) -> None:
    _file(root, form, WOLF, OTHER)
    done = _apply(root, [{"op": "remove_quest", "quest": "Wolf"}])  # (by its title)
    assert done["ok"] and done["summary"] == ["Removed quest: Wolf"]
    assert list(_by_id(root)) == ["other"] and _by_id(root)["other"] == OTHER


# --- packs ---------------------------------------------------------------------------------------------------------------
def _pack(root: Path) -> bytes:
    path = root / "packs" / "wolfpack" / "assets" / "data" / "quests.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps({"quests": [{"id": "pack_quest", "title": "From the pack", "stages": [{"id": "p", "title": "P"}]}]}).encode()
    path.write_bytes(data)
    return data


def test_a_quest_a_pack_brings_is_listed_and_refused_for_every_change(root: Path) -> None:
    _file(root, "list", WOLF)
    _pack(root)
    listed = authoring_session.read_project(root)["quests"]
    assert [(q["id"], q["pack"], q["readonly"]) for q in listed] == [("wolf", None, False), ("pack_quest", "wolfpack", True)]
    for change in ({"op": "set_quest", "quest": "pack_quest", "title": "Mine"}, {"op": "remove_quest", "quest": "From the pack"},
                   {"op": "set_quest", "quest": "pack_quest", "fields": {"title": "Mine"}}):
        _refused(root, [change], "comes from the pack 'wolfpack'" if change["quest"] == "pack_quest" else "There is no quest")
    _refused(root, [{"op": "add_quest", "title": "Again", "steps": ["a"], "quest_id": "pack_quest"}],
             "already a quest with the id 'pack_quest' (from the pack 'wolfpack')")


def test_a_title_made_into_an_id_never_takes_one_a_pack_has(root: Path) -> None:
    _pack(root)
    done = _apply(root, [{"op": "add_quest", "title": "Pack quest", "steps": ["a"]}])
    assert done["ok"] and done["created"] == {"0": "pack_quest_2"}


# --- odd files: never taken for what they aren't ----------------------------------------------------------------------
ODD = (b'{"quests": [null, 7, {"id": ["x"], "title": "List id"}, {"title": "no id"}, {"id": "bad", "title": "Bad", "stages": 5}, '
       b'{"id": "rew", "title": "Rew", "stages": [{"id": "s", "title": "S"}], "reward": []}, '
       b'{"id": "steps", "title": "Steps", "stages": [3]}, {"id": "ok", "title": "Ok", "stages": [{"id": "s", "title": "S"}]}]}\n')


def test_a_file_with_odd_entries_lists_edits_and_removes_what_it_can_and_keeps_the_rest_as_it_is(root: Path) -> None:
    (root / QUESTS).parent.mkdir(parents=True, exist_ok=True)
    (root / QUESTS).write_bytes(ODD)
    listed = authoring_session.read_project(root)["quests"]
    assert [q["id"] for q in listed] == ["bad", "rew", "steps", "ok"]  # (an entry with no text id is not Mesh's)
    for who, words in (("bad", "'stages' that isn't a list"), ("rew", "'reward' that isn't an object"),
                       ("steps", "a step that isn't an object")):
        _refused(root, [{"op": "set_quest", "quest": who, "title": "New"}], words, "Fix it in assets/data/quests.json")
    assert _apply(root, [{"op": "set_quest", "quest": "ok", "title": "Okay"}, {"op": "remove_quest", "quest": "bad"}])["ok"]
    after = json.loads((root / QUESTS).read_text(encoding="utf-8"))["quests"]
    assert after[:4] == [None, 7, {"id": ["x"], "title": "List id"}, {"title": "no id"}]  # (kept, in their places)
    assert [q["id"] for q in after[4:]] == ["rew", "steps", "ok"] and after[-1]["title"] == "Okay"


@pytest.mark.parametrize("text", [b"", b"{", b"[1, 2]", b'"quests"', b'{"quests": "oops"}', b'{"quests": 3}', b'{"quests": null}',
                                  b'{"quests": [{"id": "a"}, {"id": "a"}]}', b'{"quests": {"a": {"id": "b"}, "b": {}}}'])
def test_a_file_that_cant_be_used_as_it_is_is_never_replaced_whatever_is_asked(root: Path, text: bytes) -> None:
    (root / QUESTS).parent.mkdir(parents=True, exist_ok=True)
    (root / QUESTS).write_bytes(text)
    for change in ({"op": "add_quest", "title": "Fine", "steps": ["a"]}, {"op": "set_quest", "quest": "a", "title": "x"},
                   {"op": "remove_quest", "quest": "a"}):
        _refused(root, [change], "assets/data/quests.json")
    listing = authoring_session.read_project(root)
    assert listing["ok"] and "quests_error" in listing and "quests" in listing  # (said, not raised)


def test_a_dict_entry_with_an_id_of_its_own_is_found_by_it_and_keeps_its_key(root: Path) -> None:
    (root / QUESTS).parent.mkdir(parents=True, exist_ok=True)
    (root / QUESTS).write_text(json.dumps({"quests": {"first_key": {"id": "real", "title": "Real",
                                                                    "stages": [{"id": "s", "title": "S"}]}}}), encoding="utf-8")
    assert _apply(root, [{"op": "set_quest", "quest": "real", "title": "Realer"}])["ok"]
    assert json.loads((root / QUESTS).read_text(encoding="utf-8"))["quests"]["first_key"]["title"] == "Realer"
    _refused(root, [{"op": "set_quest", "quest": "first_key", "title": "x"}], "There is no quest 'first_key'")


# --- the answers: link_answer -----------------------------------------------------------------------------------------
def test_link_answer_gives_the_answer_a_fixed_id_and_the_quest_listens_for_it(root: Path) -> None:
    _with_hunter(root, "list", OTHER)
    made_it = _apply(root, [{"op": "add_quest", "title": "Wolf Pelts", "steps": ["Bring", "Return"]},
                            {**LINK, "quest": "@0", "step": "start"}])
    assert made_it["ok"], made_it
    answer = _choice(root)
    assert answer == {"id": "wolf_pelts_start", "text": "I'll help", "set_flags": {"wolf_pelts_started": True}}
    quest = _by_id(root)["wolf_pelts"]
    assert quest["stages"][0]["start_on_event"] == {"type": "dialogue_choice", "payload": {"choice_id": "wolf_pelts_start"}}
    assert quest["auto_start"] is False and "Nothing starts the quest" not in json.dumps(made_it.get("warnings"))

    done = _apply(root, [{**LINK, "quest": "wolf_pelts", "step": "Return"}])  # (the last step, by its title: finishes it)
    assert done["ok"], done
    assert _choice(root) == {"id": "wolf_pelts_start", "text": "I'll help", "set_flags": {"wolf_pelts_done": True}}
    stages = _by_id(root)["wolf_pelts"]["stages"]
    assert "start_on_event" not in stages[0]  # (the answer is linked to one place: the old one is let go)
    assert stages[1]["complete_on"] == {"type": "dialogue_choice", "payload": {"choice_id": "wolf_pelts_start"}}


def test_an_answer_that_has_an_id_keeps_it_and_other_flags(root: Path) -> None:
    _with_hunter(root, "list", WOLF, id="mine", set_flags={"met": True}, once=True)
    done = _apply(root, [{**LINK, "quest": "wolf", "step": "start"}])
    assert done["ok"], done
    assert _choice(root) == {"id": "mine", "text": "I'll help", "set_flags": {"met": True, "wolf_started": True}, "once": True}
    assert _by_id(root)["wolf"]["stages"][0]["start_on_event"]["payload"] == {"choice_id": "mine"}  # (the other answer let go)
    middle = _apply(root, [{**LINK, "quest": "wolf", "step": "find"}])  # (finishing a step that isn't the last: no flag of its own)
    assert middle["ok"], middle
    assert _choice(root) == {"id": "mine", "text": "I'll help", "set_flags": {"met": True}, "once": True}
    assert _by_id(root)["wolf"]["stages"][0]["complete_on"]["payload"] == {"choice_id": "mine"}
    assert "start_on_event" not in _by_id(root)["wolf"]["stages"][0]
    # (it was "Choice once" with an id already: nothing about an older save changes, so nothing is said)
    assert "older save" not in json.dumps(done.get("warnings"))


def test_a_choice_once_answer_without_an_id_says_what_an_older_save_will_do(root: Path) -> None:
    _with_hunter(root, "list", OTHER, once=True)
    done = _apply(root, [{"op": "add_quest", "title": "Wolf Pelts", "steps": ["Bring"]}, {**LINK, "quest": "@0"}])
    assert done["ok"], done
    assert any("Choice once" in w and "older save" in w and "'Wolf Pelts'" in w for w in done["warnings"]), done
    again = _apply(root, [{"op": "set_quest", "quest": "wolf_pelts", "title": "Pelts"}])  # (said once, when it happens)
    assert "older save" not in json.dumps(again.get("warnings"))


def test_unlinking_takes_away_what_linking_made_and_leaves_the_id(root: Path) -> None:
    _with_hunter(root, "list", OTHER)
    assert _apply(root, [{"op": "add_quest", "title": "Wolf Pelts", "steps": ["Bring"]}, {**LINK, "quest": "@0"}])["ok"]
    _refused_before = _tree(root)
    assert _apply(root, [{**LINK}])["ok"]
    assert _choice(root) == {"id": "wolf_pelts_start", "text": "I'll help"}
    assert "start_on_event" not in _by_id(root)["wolf_pelts"]["stages"][0]
    again = _refused(root, [{**LINK}], "isn't linked to a quest")  # (nothing to unlink now)
    assert again and _refused_before


def test_a_step_something_else_finishes_is_never_replaced(root: Path) -> None:
    _with_hunter(root, "list", WOLF)
    message = _refused(root, [{**LINK, "quest": "wolf", "step": "slay"}], "finished by something else (entered_zone)",
                       "doesn't replace")
    assert "slay" not in json.dumps(_choice(root))
    assert _by_id(root)["wolf"] == WOLF and message


def test_link_answer_refuses_what_isnt_there_and_changes_nothing(root: Path) -> None:
    _with_hunter(root, "list", WOLF)
    _refused(root, [{**LINK, "quest": "nope"}], "There is no quest 'nope'")
    _refused(root, [{**LINK, "quest": "wolf", "step": "nowhere"}], "has no step 'nowhere'", "find, slay" if False else "'find'")
    _refused(root, [{**LINK, "index": 4, "quest": "wolf"}], "That choice isn't there any more")
    _refused(root, [{**LINK, "node_id": "zz", "quest": "wolf"}], "no line 'zz'")
    _refused(root, [{**LINK, "entity_id": "nobody", "quest": "wolf"}], "nobody")
    _refused(root, [{**LINK, "room": "nowhere", "quest": "wolf"}], "there is no room 'nowhere'")


def test_two_answers_never_share_the_id_a_link_makes(root: Path) -> None:
    project = _open(root)
    _put(project, _hunter(id="wolf_pelts_start"), {**_hunter(), "id": "second", "name": "Second", "x": 200})
    project.save()
    _file(root, "list")
    assert _apply(root, [{"op": "add_quest", "title": "Wolf Pelts", "steps": ["a"]}, {**LINK, "entity_id": "second", "quest": "@0"}])["ok"]
    assert _choice(root, "second")["id"] == "wolf_pelts_start_2"
    assert _choice(root)["id"] == "wolf_pelts_start"


def test_one_undo_takes_back_the_link_in_both_the_room_and_the_quests(root: Path) -> None:
    _with_hunter(root, "list", OTHER)
    project = _open(root)
    authoring.apply(project, [{"op": "add_quest", "title": "Wolf Pelts", "steps": ["a"]}, {**LINK, "quest": "@0"}])
    assert project.is_dirty
    project.undo()
    assert not project.is_dirty and [q["id"] for q in project.data[QUESTS]["quests"]] == ["other"]
    assert _choice_of(project) == {"text": "I'll help"}


def _choice_of(project: Project) -> dict[str, Any]:
    entity = next(e for e in project.scene(project.current)["entities"] if e["id"] == "hunter")
    return dict(entity["behaviour_config"]["Dialogue"]["dialogue"]["nodes"]["a"]["choices"][0])


def test_link_answer_in_a_room_that_is_not_the_current_one(root: Path) -> None:
    _with_hunter(root, "list", OTHER)
    project = _open(root)
    other = project.add_room("Hall")
    authoring.apply(project, [{"op": "add_quest", "title": "Wolf Pelts", "steps": ["a"]},
                              {**LINK, "room": project.rooms()[0][0], "quest": "@0"}])
    assert other != project.rooms()[0][0] and _choice_of(project)["id"] == "wolf_pelts_start"


# --- saving: entry by entry, in both forms ---------------------------------------------------------------------------------
@pytest.mark.parametrize("form", ["list", "object"])
def test_a_quest_added_outside_while_studio_holds_the_file_is_kept_by_the_save(root: Path, form: str) -> None:
    _file(root, form, WOLF)
    project = _open(root)
    authoring.apply(project, [{"op": "set_quest", "quest": "wolf", "title": "Wolves"}])
    _file(root, form, WOLF, OTHER)  # (another tool adds a quest meanwhile)
    project.save()
    assert _by_id(root)["wolf"]["title"] == "Wolves" and _by_id(root)["other"] == OTHER
    assert "other" in {q["id"] for q in project.data[QUESTS]["quests"]} if form == "list" else "other" in project.data[QUESTS]["quests"]


def test_a_quest_made_here_is_never_written_over_one_something_else_made_with_that_id(root: Path) -> None:
    _file(root, "list", OTHER)
    project = _open(root)
    authoring.apply(project, [{"op": "add_quest", "title": "Wolf", "steps": ["a"]}])
    _file(root, "list", OTHER, {"id": "wolf", "title": "Somebody else's", "stages": [{"id": "s", "title": "S"}]})
    before = _tree(root)
    from engine.project_save import SaveError

    with pytest.raises(SaveError):
        project.save()
    assert _tree(root) == before and project.is_dirty


# --- where items are named by quests ---------------------------------------------------------------------------------------
ITEM_QUEST = {"id": "bring", "title": "Bring", "stages": [
    {"id": "get", "title": "Get", "complete_on": {"type": "collectible_picked", "payload": {"item_id": "wolf_pelt"}}},
    {"id": "give", "title": "Give", "start_on_event": {"type": "item_given", "payload_field": "item", "payload_value": "iron_sword"},
     "emit_events_on_complete": [{"type": "reward", "payload": {"item": "iron_sword"}}]}]}


def test_an_item_a_quest_step_names_is_not_removed_and_the_place_is_said(root: Path) -> None:
    assert _apply(root, [{"op": "add_item", "name": "Wolf Pelt"}, {"op": "add_item", "name": "Iron Sword", "use": "weapon"}])["ok"]
    _file(root, "list", ITEM_QUEST)
    _refused(root, [{"op": "remove_item", "item_id": "wolf_pelt"}], "'Wolf Pelt' is still used in",
             "Quest 'Bring', step 'Get'")
    said = _refused(root, [{"op": "remove_item", "item_id": "iron_sword"}], "Quest 'Bring', step 'Give'")
    assert said
    assert _apply(root, [{"op": "remove_quest", "quest": "bring"}, {"op": "remove_item", "item_id": "wolf_pelt"}])["ok"]


def test_a_quest_that_names_an_item_the_project_hasnt_is_warned_and_still_written(root: Path) -> None:
    done = _apply(root, [{"op": "add_quest", "title": "Ghost", "steps": [
        {"title": "Get", "complete_on": {"type": "collectible_picked", "payload": {"item_id": "ghost"}}}]}])
    assert done["ok"], done
    assert any("Quest 'Ghost', step 'Get' names the item 'ghost', but this project has no such item" in w for w in done["warnings"])


# --- the old AI quest tools ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("form", ["list", "object"])
def test_the_old_tools_and_the_operations_leave_the_same_quests(root: Path, form: str, tmp_path: Path) -> None:
    other = Path(shutil.copytree(root, tmp_path / "other", copy_function=shutil.copy2))
    for folder in (root, other):
        _file(folder, form, WOLF, OTHER)
    old = tools.apply_ops([{"type": "add_quest_definition", "quest_id": "side", "quest": {"title": "Side", "stages": [{"id": "s"}]}},
                           {"type": "edit_quest", "quest_id": "wolf", "patch": {"reward": {"gold": 9}, "title": "Wolves"}},
                           {"type": "update_quest_definition", "quest_id": "other", "quest": {"description": "Hm."}},
                           {"type": "delete_quest_definition", "quest_id": "other"}], root=str(root), validate=False)
    new = _apply(other, [{"op": "add_quest", "quest_id": "side", "fields": {"title": "Side", "stages": [{"id": "s"}]}},
                         {"op": "set_quest", "quest": "wolf", "fields": {"reward": {"gold": 9}, "title": "Wolves"}},
                         {"op": "set_quest", "quest": "other", "fields": {"description": "Hm."}},
                         {"op": "remove_quest", "quest": "other"}])
    assert old["ok"] and new["ok"], (old, new)
    assert json.loads((root / QUESTS).read_text(encoding="utf-8")) == json.loads((other / QUESTS).read_text(encoding="utf-8"))
    assert sorted(_by_id(root)) == ["side", "wolf"] and _by_id(root)["wolf"]["reward"] == {"gold": 9, "inc_counters": {"fame": 1}}


def test_the_old_tools_still_refuse_what_the_game_would_drop_and_a_quest_that_isnt_there(root: Path) -> None:
    data = _file(root, "list", WOLF)
    for operation in ({"type": "edit_quest", "quest_id": "wolf", "patch": {"reward": {"items": {"coin": 5}}}},
                      {"type": "add_quest_definition", "quest_id": "x", "quest": {"title": "X", "reward": {"gold": -1}}},
                      {"type": "edit_quest", "quest_id": "zzz", "patch": {}}, {"type": "delete_quest_definition", "quest_id": "zzz"}):
        result = tools.apply_ops([operation], root=str(root), validate=False)
        assert result["ok"] is False and result["results"][0]["message"], result
        assert (root / QUESTS).read_bytes() == data


# --- the catalogue ---------------------------------------------------------------------------------------------------------
@pytest.mark.fast
def test_every_operation_is_described_with_its_settings() -> None:
    rows = {row["op"]: row for row in authoring.describe()}
    for name in ("add_quest", "set_quest", "remove_quest", "link_answer"):
        assert rows[name]["scope"] == "project" and rows[name]["summary"], name
    names = {p["name"]: p for p in rows["link_answer"]["params"]}
    assert names["entity_id"]["required"] and names["quest"]["default"] is None and names["step"]["default"] == "start"
    assert "room" in names and not names["room"]["required"]
    assert {"title", "steps", "start", "gold", "xp", "flags", "fields", "quest_id"} <= {p["name"] for p in rows["add_quest"]["params"]}


@pytest.mark.fast
def test_a_behaviour_that_names_a_quest_is_in_the_table_or_here_with_its_reason() -> None:
    """Every setting of a built-in behaviour that is a quest's id is in ``QUEST_SETTINGS``; one made later with a quest
    setting fails this until it is listed."""
    from engine import behaviours
    from engine.behaviours import registry

    behaviours.load_builtin_behaviours()
    named = {(b, k) for b, params in registry.BEHAVIOUR_PARAM_DEFS.items() for k, p in params.items()
             if re.search(r"quest", f"{k} {p.description}", re.I)}
    listed = {(b, setting) for b, setting in ops.QUEST_SETTINGS.items()}
    other = {("QuestProgressOnEvent", "stage_id"), ("IncrementCounterOnEvent", "scope"), ("QuestGiver", "listen_event"),
             ("QuestGiver", "auto_activate"), ("QuestProgressOnEvent", "event_type")}  # (a step, a scope, events, a flag: no quest id)
    assert not (named - listed - other), f"list these in QUEST_SETTINGS: {sorted(named - listed - other)}"
    assert listed <= {(b, k) for b, params in registry.BEHAVIOUR_PARAM_DEFS.items() for k in params}, "a setting that isn't one"


# --- the pure rules, each once ----------------------------------------------------------------------------------------------
@pytest.mark.fast
def test_the_rules_on_a_document() -> None:
    doc: dict[str, Any] = {"quests": [copy.deepcopy(WOLF)]}
    out, qid = ops.add_quest_to(doc, "Pelts", steps=["a"])
    assert qid == "pelts" and doc == {"quests": [WOLF]} and [q["id"] for q in out["quests"]] == ["wolf", "pelts"]  # (never in place)
    assert ops.set_quest_in(out, "pelts") is out  # (nothing given: the same document)
    assert ops.set_quest_in(out, "pelts", title="Pelts") is out
    assert ops.start_of(WOLF) == "answer" and ops.start_of({"stages": [{"id": "a"}]}) == "game"
    assert ops.start_of({"auto_start": True, "stages": [{"id": "a", "start_on_event": "x"}]}) == "game"
    assert ops.start_of({"stages": [{"id": "a", "start_on_event": "x"}]}) == "answer"
    with pytest.raises(ops.OpError, match="still used in: Village: Elder"):
        ops.remove_quest_from(doc, "wolf", [{"quest": "wolf", "place": "Village: Elder"}])
    assert ops.links_of(doc, "old_answer") == [("wolf", "find", True)] and ops.links_of(doc, None) == []
    cleared, flags = ops.unlink_in(doc, "old_answer")
    assert "start_on_event" not in cleared["quests"][0]["stages"][0] and flags == ["wolf_started"]  # (and the flag it set)


# --- a quest started and finished by linked answers in the game itself -----------------------------------------------------
class _Window:
    """What a quest manager needs of its window: flags, counters and signals, over the game's own state controller."""

    def __init__(self) -> None:
        from engine.game_state_controller import GameStateController

        self.game_state_controller = GameStateController(self)
        self.game_state = self.game_state_controller.state
        self.signals: list[tuple[str, dict[str, Any]]] = []
        self.flags: dict[str, bool] = {}

    def emit_signal(self, event_name: str, **payload: Any) -> None:
        self.signals.append((event_name, payload))

    def get_flag(self, name: str) -> bool:
        return self.flags.get(name, False)

    def set_flag(self, name: str, value: bool = True) -> None:
        self.flags[name] = value

    def inc_counter(self, name: str, amount: float = 1.0) -> None:
        pass


def _manager(root: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, _Window]:
    from engine.paths import reset_path_caches, set_content_roots
    from engine.quests import QuestManager

    set_content_roots([root])
    monkeypatch.setattr("engine.paths.reset_path_caches", reset_path_caches)
    window = _Window()
    return QuestManager(window), window


def _choose(manager: Any, choice_id: str, **more: Any) -> None:
    from engine.events import MeshEvent

    manager.handle_event(MeshEvent("dialogue_choice", {"choice_id": choice_id, "entity": "Whoever", **more}))


def test_the_quest_listens_to_the_answers_id_whoever_is_asked_and_however_it_is_worded(root: Path,
                                                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    """Rewording the answer, or renaming the person, breaks nothing: the quest started and finished by the id."""
    from engine.paths import reset_path_caches

    _with_hunter(root, "list", OTHER)
    assert _apply(root, [{"op": "add_quest", "title": "Wolf Pelts", "steps": ["Bring", "Return"], "gold": 7},
                         {**LINK, "quest": "@0"},
                         {"op": "rename_entity", "entity_id": "hunter", "name": "Old Hunter"},
                         {"op": "set_choice", "entity_id": "hunter", "node_id": "a", "index": 0, "text": "Of course!"}])["ok"]
    answer = _choice(root)
    assert answer["id"] == "wolf_pelts_start" and answer["text"] == "Of course!"
    try:
        manager, _window = _manager(root, monkeypatch)
        state = manager._ensure_state("wolf_pelts")
        assert state["status"] == "inactive"  # (nothing starts it by itself: it waits for the answer)
        _choose(manager, "another_answer")
        assert state["status"] == "inactive"
        _choose(manager, answer["id"], entity="Somebody Else")
        assert state["status"] == "active" and state["current_stage"] == "bring"
    finally:
        reset_path_caches()


def test_the_last_steps_answer_finishes_the_quest_and_pays_it(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.paths import reset_path_caches

    _with_hunter(root, "list", OTHER)
    assert _apply(root, [{"op": "add_quest", "title": "Wolf Pelts", "steps": ["Bring"], "start": "game", "flags": ["pelts_paid"]},
                         {**LINK, "quest": "@0", "step": "Bring"}])["ok"]
    assert _choice(root)["set_flags"] == {"wolf_pelts_done": True}
    try:
        manager, window = _manager(root, monkeypatch)
        state = manager._ensure_state("wolf_pelts")
        assert state["status"] == "active"  # ("As the game starts")
        _choose(manager, "wolf_pelts_bring_done")
        assert state["status"] == "completed" and window.flags.get("pelts_paid") is True
    finally:
        reset_path_caches()


def test_the_play_test_reads_the_quests_as_edited_not_as_saved(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``QuestManager.install_document`` (what Studio's window does with ``Project.data``): the document, not the file."""
    from engine.paths import reset_path_caches

    _file(root, "list", OTHER)
    try:
        manager, _window = _manager(root, monkeypatch)
        assert list(manager._definitions) == ["other"]
        project = _open(root)
        authoring.apply(project, [{"op": "add_quest", "title": "Unsaved", "steps": ["a"], "start": "game"}])
        on_disk = (root / QUESTS).read_bytes()
        manager.install_document(project.data[QUESTS])
        assert list(manager._definitions) == ["other", "unsaved"] and (root / QUESTS).read_bytes() == on_disk
        manager.install_document(None)  # (back to the file)
        assert list(manager._definitions) == ["other"]
    finally:
        reset_path_caches()


# --- Mesh Studio open: the old AI quest tools are proposals -----------------------------------------------------------------
@pytest.fixture()
def studios(tmp_path: Path) -> Any:
    from tests.test_studio_project_ownership import StudioProcess

    started: list[Any] = []

    def open_studio(folder: Path) -> Any:
        studio = StudioProcess(folder, log=tmp_path / f"studio_{len(started)}.log", env={"MESH_TEST_OWNER_WAIT": "0.3"})
        started.append(studio)
        return studio

    yield open_studio
    for studio in started:
        if studio.proc.poll() is None:
            studio.proc.kill()
        studio.end()


def test_while_studio_is_open_the_old_quest_tools_are_proposed_not_refused_and_accepting_writes_them(root: Path,
                                                                                                    studios: Any) -> None:
    _file(root, "list", WOLF, OTHER)
    studio = studios(root)
    assert studio.start["ready"], studio.start
    before = _tree(root)
    result = tools.apply_ops([{"type": "add_quest_definition", "quest_id": "side", "quest": {"title": "Side", "stages": [{"id": "s"}]}},
                              {"type": "edit_quest", "quest_id": "wolf", "patch": {"title": "Wolves"}},
                              {"type": "delete_quest_definition", "quest_id": "other"}], root=str(root), validate=False)
    assert result["ok"] is True, result
    assert _tree(root) == before  # (a proposal: nothing written until the person accepts it)
    state = studio.ask("state")
    assert len(state["pending"]) == 1
    studio.ask("accept")
    saved = studio.ask("save")
    assert saved, saved
    assert list(_by_id(root)) == ["wolf", "side"] and _by_id(root)["wolf"]["title"] == "Wolves"
    studio.close()


def test_while_studio_is_open_a_quest_tool_for_another_file_or_a_mixed_batch_is_still_refused(root: Path, studios: Any) -> None:
    _file(root, "list", WOLF)
    studio = studios(root)
    assert studio.start["ready"], studio.start
    before = _tree(root)
    mixed = tools.apply_ops([{"type": "edit_quest", "quest_id": "wolf", "patch": {"title": "X"}},
                             {"type": "add_cutscene", "id": "c", "steps": [{"type": "wait", "duration": 1}]}],
                            root=str(root), validate=False)
    elsewhere = tools.apply_ops([{"type": "edit_quest", "quest_id": "wolf", "patch": {}, "quests_path": "other/quests.json"}],
                                root=str(root), validate=False)
    assert mixed["ok"] is False and mixed["reason"] == "studio_open" and elsewhere["reason"] == "studio_open"
    assert _tree(root) == before
    studio.close()


# --- every way to make one change writes the same file ---------------------------------------------------------------------
def test_the_quest_operations_in_every_way_write_the_same_file(root: Path, tmp_path: Path) -> None:
    changes = [{"op": "add_quest", "title": "Wolf Pelts", "steps": ["Bring", "Return"], "gold": 5},
               {"op": "set_quest", "quest": "wolf", "title": "Wolves"}, {"op": "remove_quest", "quest": "other"}]
    written = []
    for number, way in enumerate(("alone", "in a batch", "proposal, accepted")):
        folder = Path(shutil.copytree(root, tmp_path / f"way_{number}", copy_function=shutil.copy2))
        _file(folder, "list", WOLF, OTHER)
        if way == "alone":
            result = tools.apply_changes(changes, str(folder))
        elif way == "in a batch":  # (another change in the same batch)
            result = tools.apply_changes([{"op": "place_blank", "name": "Crate", "x": 5, "y": 6}, *changes], str(folder))
        else:
            project = authoring_session.open_project(folder)
            result = authoring.apply(project, changes)
            project.save()
        assert result["ok"], (way, result)
        written.append((folder / QUESTS).read_bytes())
    assert written[0] == written[1] == written[2]
