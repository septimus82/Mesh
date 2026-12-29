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
    # (what an edit touches is looked at, nothing else: the title of a quest with an odd reward changes; its reward doesn't)
    for who, change, words in (("bad", {"steps": ["x"]}, "'stages' that isn't a list"), ("rew", {"gold": 1}, "'reward' that isn't an object"),
                               ("steps", {"steps": ["x"]}, "a step that isn't an object")):
        _refused(root, [{"op": "set_quest", "quest": who, **change}], words, "Fix it in assets/data/quests.json")

    assert _apply(root, [{"op": "set_quest", "quest": "ok", "title": "Okay"}, {"op": "set_quest", "quest": "rew", "title": "R2"},
                         {"op": "set_quest", "quest": "bad", "title": "B2"}, {"op": "set_quest", "quest": "steps", "title": "S2"},
                         {"op": "remove_quest", "quest": "bad"}])["ok"]
    after = json.loads((root / QUESTS).read_text(encoding="utf-8"))["quests"]
    assert after[:4] == [None, 7, {"id": ["x"], "title": "List id"}, {"title": "no id"}]  # (kept, in their places)
    assert [(q["id"], q["title"]) for q in after[4:]] == [("rew", "R2"), ("steps", "S2"), ("ok", "Okay")]
    assert after[4]["reward"] == [] and after[5]["stages"] == [3]  # (the odd values themselves untouched)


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
    assert answer == {"id": "wolf_pelts_start", "text": "I'll help"}  # (the answer sets no flag: the quest does)
    quest = _by_id(root)["wolf_pelts"]
    assert quest["start_flags"] == {"wolf_pelts_started": True} and quest["reward"] == {"set_flags": {"wolf_pelts_done": True}}
    assert quest["stages"][0]["start_on_event"] == {"type": "dialogue_choice", "payload": {"choice_id": "wolf_pelts_start"}}
    assert quest["auto_start"] is False and "Nothing starts the quest" not in json.dumps(made_it.get("warnings"))

    done = _apply(root, [{**LINK, "quest": "wolf_pelts", "step": "Return"}])  # (the last step, by its title: finishes it)
    assert done["ok"], done
    assert _choice(root) == {"id": "wolf_pelts_start", "text": "I'll help"}
    stages = _by_id(root)["wolf_pelts"]["stages"]
    assert "start_on_event" not in stages[0]  # (the answer is linked to one place: the old one is let go)
    assert stages[1]["complete_on"] == {"type": "dialogue_choice", "payload": {"choice_id": "wolf_pelts_start"}}


def test_an_answer_that_has_an_id_keeps_it_and_everything_else_of_it(root: Path) -> None:
    _with_hunter(root, "list", WOLF, id="mine", set_flags={"met": True}, once=True)
    before = _choice(root)
    done = _apply(root, [{**LINK, "quest": "wolf", "step": "start"}])
    assert done["ok"], done
    assert _choice(root) == before  # (a link touches no flag of the answer, not even one the person wrote)
    assert _by_id(root)["wolf"]["stages"][0]["start_on_event"]["payload"] == {"choice_id": "mine"}  # (the other answer let go)
    middle = _apply(root, [{**LINK, "quest": "wolf", "step": "find"}])
    assert middle["ok"], middle
    assert _choice(root) == before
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


def test_unlinking_takes_away_the_trigger_and_leaves_the_id_and_the_quests_flags(root: Path) -> None:
    _with_hunter(root, "list", OTHER)
    assert _apply(root, [{"op": "add_quest", "title": "Wolf Pelts", "steps": ["Bring"]}, {**LINK, "quest": "@0"}])["ok"]
    _refused_before = _tree(root)
    assert _apply(root, [{**LINK}])["ok"]
    assert _choice(root) == {"id": "wolf_pelts_start", "text": "I'll help"}
    quest = _by_id(root)["wolf_pelts"]
    assert "start_on_event" not in quest["stages"][0]
    assert quest["start_flags"] == {"wolf_pelts_started": True} and quest["reward"] == {"set_flags": {"wolf_pelts_done": True}}
    again = _refused(root, [{**LINK}], "isn't linked to a quest")  # (nothing to unlink now)
    assert again and _refused_before


def test_a_step_something_else_finishes_is_never_replaced(root: Path) -> None:
    _with_hunter(root, "list", WOLF)
    message = _refused(root, [{**LINK, "quest": "wolf", "step": "slay"}], "finished by something else (entered_zone",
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
    cleared = ops.unlink_in(doc, "old_answer")
    assert "start_on_event" not in cleared["quests"][0]["stages"][0]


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
    assert "set_flags" not in _choice(root)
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


# =====================================================================================================================
# Review round 1: the object form's names, links that are exactly Mesh's, odd values, steps with no id, answers two people
# share, the quest's own flags, and every place that names a quest or an item.
# =====================================================================================================================
def _raw(root: Path, text: str) -> bytes:
    (root / QUESTS).parent.mkdir(parents=True, exist_ok=True)
    data = text.encode("utf-8")
    (root / QUESTS).write_bytes(data)
    return data


OLD = '{"id": "old", "title": "Old", "stages": [{"id": "s", "title": "S"}], "reward": {"gold": 3}}'


def test_a_name_the_object_has_is_never_taken_by_a_new_quest_whatever_it_holds(root: Path) -> None:
    """P1-1 (1 and 3): the quest 'Old' sits under the name wolf_pelts; a null under another; a number-id entry under a third."""
    data = _raw(root, '{"quests": {"wolf_pelts": ' + OLD + ', "ghost": null, "num": {"id": 7, "title": "N"}}}')
    done = _apply(root, [{"op": "add_quest", "title": "Wolf Pelts", "steps": ["a"]}, {"op": "add_quest", "title": "Ghost", "steps": ["a"]},
                         {"op": "add_quest", "title": "Num", "steps": ["a"]}])
    assert done["ok"] and done["created"] == {"0": "wolf_pelts_2", "1": "ghost_2", "2": "num_2"}, done
    after = (root / QUESTS).read_bytes()
    assert after.count(b'"wolf_pelts":') == 1 and after.count(b'"ghost":') == 1 and after.count(b'"num":') == 1
    assert json.loads(after)["quests"]["wolf_pelts"]["reward"] == {"gold": 3} and "Removed" not in json.dumps(done["summary"])
    _refused(root, [{"op": "add_quest", "title": "X", "steps": ["a"], "quest_id": "ghost"}], "already a quest with the id 'ghost'")
    assert data in (root / QUESTS).read_bytes() or json.loads(data)["quests"]["ghost"] is None


def test_the_old_tool_adds_to_the_quest_under_a_name_and_never_replaces_it(root: Path) -> None:
    """P1-1 (2): the old upsert found a quest by its name: its steps and reward stay, with nothing open as before."""
    _raw(root, '{"quests": {"wolf_pelts": ' + OLD + "}}")
    done = tools.apply_ops([{"type": "add_quest_definition", "quest_id": "wolf_pelts", "quest": {"description": "More."}},
                            {"type": "edit_quest", "quest_id": "wolf_pelts", "patch": {"title": "Older"}}], root=str(root),
                           validate=False)
    assert done["ok"], done
    quest = _quests(root)["wolf_pelts"]
    assert quest["reward"] == {"gold": 3} and quest["stages"] == [{"id": "s", "title": "S"}]
    assert (quest["description"], quest["title"]) == ("More.", "Older")
    gone = tools.apply_ops([{"type": "delete_quest_definition", "quest_id": "wolf_pelts"}], root=str(root), validate=False)
    assert gone["ok"] and _quests(root) == {}  # (found by its name: no error leaves the tool)


def test_a_save_never_writes_over_a_name_something_else_put_in_the_file_since(root: Path) -> None:
    """P1-1 (4): Studio's file has the null under b; something outside adds a quest named c with the id b."""
    _raw(root, '{"quests": {"b": null, "keep": ' + OLD.replace('"old"', '"keep"') + "}}")
    project = _open(root)
    authoring.apply(project, [{"op": "set_quest", "quest": "keep", "title": "Kept"}])
    _raw(root, '{"quests": {"b": null, "c": {"id": "b", "title": "Outside"}, "keep": '
         + OLD.replace('"old"', '"keep"') + "}}")
    project.save()
    held = project.data[QUESTS]["quests"]
    assert held["b"] is None and any(isinstance(v, dict) and v.get("id") == "b" for k, v in held.items() if k != "b")
    assert json.loads((root / QUESTS).read_text(encoding="utf-8"))["quests"]["b"] is None


def test_a_quest_made_here_is_refused_when_the_file_has_got_its_name_from_something_else(root: Path) -> None:
    _raw(root, '{"quests": {"keep": ' + OLD.replace('"old"', '"keep"') + "}}")
    project = _open(root)
    authoring.apply(project, [{"op": "add_quest", "title": "Fresh", "steps": ["a"]}])
    _raw(root, '{"quests": {"keep": ' + OLD.replace('"old"', '"keep"') + ', "fresh": null}}')
    before = _tree(root)
    from engine.project_save import SaveError

    with pytest.raises(SaveError):
        project.save()
    assert _tree(root) == before


@pytest.mark.parametrize("name", ["kärlek", "Öl"])
def test_a_non_english_id_is_written_plainly_in_the_object_form(root: Path, name: str) -> None:
    _file(root, "object", OTHER)
    assert _apply(root, [{"op": "add_quest", "quest_id": name, "fields": {"title": "T", "stages": [{"id": "s", "title": "S"}]}}])["ok"]
    assert name.encode("utf-8") in (root / QUESTS).read_bytes() and b"\\u00" not in (root / QUESTS).read_bytes()


# --- links are exactly what Mesh writes (P1-2) ----------------------------------------------------------------------
BREAD: dict[str, Any] = {"id": "bread", "title": "Bread", "auto_start": False, "stages": [
    {"id": "ask", "title": "Ask", "start_on_event": {"type": "dialogue_choice", "payload": {"choice_id": "yes", "entity": "Miller"}}},
    {"id": "tell", "title": "Tell", "complete_on": {"type": "dialogue_choice",
                                                   "payload": {"entity": "Elder", "choice_text": "Tell me"}}}]}


def _two_yes(root: Path, *quests: dict[str, Any]) -> None:
    """Hunter and Miller both have an answer with the id 'yes'."""
    project = _open(root)
    _put(project, _hunter(id="yes"), {**_hunter(id="yes"), "id": "miller", "name": "Miller", "x": 200})
    project.save()
    _file(root, "list", *quests)


def test_linking_another_answer_never_takes_away_a_trigger_somebody_wrote_for_a_person(root: Path) -> None:
    _two_yes(root, BREAD, WOLF)
    # (a quest listens to 'yes' in a form of its own, for Miller: giving Hunter's 'yes' an id of its own is not for Mesh to decide)
    _refused(root, [{**LINK, "quest": "wolf", "step": "find"}], "'yes'", "Miller", "listens")
    # (the same, for the person the quest asks for: nothing is cut off)
    own = {**BREAD, "stages": [{**BREAD["stages"][0], "start_on_event": {"type": "dialogue_choice",
                                                                         "payload": {"choice_id": "yes", "entity": "Hunter"}}}]}
    _file(root, "list", own, WOLF)
    _refused(root, [{**LINK, "quest": "wolf", "step": "find"}], "'yes'", "Miller", "listens")
    assert _apply(root, [{**LINK}])["ok"] is False  # (nothing is linked to it by Mesh's own form: nothing to unlink)


def test_a_step_that_asks_for_more_than_an_answer_is_named_and_left_as_it_is(root: Path) -> None:
    _with_hunter(root, "list", BREAD)
    said = _refused(root, [{**LINK, "quest": "bread", "step": "tell"}], "Elder", "choice_text", "doesn't replace")
    assert said
    _refused(root, [{**LINK, "quest": "bread", "step": "start"}], "Miller", "doesn't replace")
    assert _by_id(root)["bread"] == BREAD


# --- odd values never stop a tool or the game (P2-1) ---------------------------------------------------------------------
ODD_QUEST: dict[str, Any] = {"id": "odd", "title": "Odd", "stages": [
    {"id": "a", "title": "A", "requirements": {"flags": ["met"]}}, {"id": "b", "title": "B", "requirements": 5}],
    "reward": {"set_flags": ["x"], "inc_counters": 5}, "start_flags": ["no"]}


def test_a_quest_with_odd_requirements_and_rewards_stops_nothing(root: Path) -> None:
    _file(root, "list", ODD_QUEST, OTHER)
    listed = authoring_session.read_project(root)
    assert listed["ok"] and [q["id"] for q in listed["quests"]] == ["odd", "other"]
    assert _apply(root, [{"op": "place_blank", "name": "Crate", "x": 5, "y": 6}, {"op": "set_quest", "quest": "other", "title": "O"}])["ok"]
    assert _by_id(root)["odd"] == ODD_QUEST  # (never taken for what it isn't, never changed)
    from engine.quest_runtime.normalize import normalize_quest

    quest = normalize_quest(ODD_QUEST)
    assert quest is not None and quest["reward"]["set_flags"] == {} and quest["start_flags"] == {}
    assert quest["stages"][0]["requirements"] == {"flags": {}, "counters": {}} or quest["stages"][0]["requirements"] == {}


def test_the_game_starts_with_such_a_file(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.paths import reset_path_caches

    _file(root, "list", ODD_QUEST)
    try:
        manager, _window = _manager(root, monkeypatch)
        assert "odd" in manager._definitions
        manager._ensure_state("odd")
    finally:
        reset_path_caches()


# --- steps with no id of their own (P2-2, P3-2) ---------------------------------------------------------------------------
BARE: dict[str, Any] = {"id": "bare", "title": "Bare", "stages": [{"title": "Nameless", "text": "x"}, {"id": 5, "title": "Number"},
                                                                  {"id": "named", "title": "Named"}]}


def test_a_step_with_no_id_is_kept_as_it_is_and_a_link_that_needs_one_says_so(root: Path) -> None:
    _with_hunter(root, "list", BARE)
    assert _apply(root, [{"op": "set_quest", "quest": "bare", "title": "Bare 2", "gold": 2}])["ok"]
    assert _by_id(root)["bare"]["stages"] == BARE["stages"]  # (the steps untouched, byte for byte)
    _refused(root, [{**LINK, "quest": "bare", "step": "Nameless"}], "has no id of its own", "progress")
    _refused(root, [{**LINK, "quest": "bare", "step": "Number"}], "has no id of its own")
    assert _apply(root, [{**LINK, "quest": "bare", "step": "start"}])["ok"]  # (the start needs none: it is the first step's trigger)
    assert _by_id(root)["bare"]["stages"][0]["start_on_event"]["payload"]["choice_id"] == "bare_start"


def test_steps_given_back_as_listed_keep_their_ids_or_their_lack_of_them(root: Path) -> None:
    _file(root, "list", BARE)
    data = (root / QUESTS).read_bytes()
    listed = authoring_session.read_project(root)["quests"][0]["steps"]
    assert _apply(root, [{"op": "set_quest", "quest": "bare", "steps": listed}])["ok"]
    assert (root / QUESTS).read_bytes() == data  # (no id made for a step that had none: progress in saves is by the id)


# --- a damaged room and the Items panel's "Used in" ---------------------------------------------------------------------------
def _damaged(root: Path) -> Project:
    """A project with a second room whose file is cut off (as the Items panel's tests make one)."""
    world = json.loads((root / WORLD).read_text(encoding="utf-8"))
    world["scenes"]["village"] = {**world["scenes"]["start"], "label": "Village", "path": "packs/core_regions/scenes/village.json"}
    (root / WORLD).write_text(json.dumps(world), encoding="utf-8")
    (root / "packs/core_regions/scenes/village.json").write_text('{"name": ', encoding="utf-8")
    project = _open(root)
    assert project.unreadable_rooms() == ["village"]
    return project


def test_a_damaged_room_does_not_end_the_quest_operations_but_keeps_a_quest_from_being_removed(root: Path) -> None:
    _file(root, "list", OTHER)
    project = _damaged(root)
    _put(project, _hunter())
    project.add_quest("Wolf Pelts", steps=["a"])
    project.link_answer("hunter", "a", 0, "wolf_pelts", "start")
    project.set_quest("wolf_pelts", title="Wolf Pelts 2")
    assert project.listened_answers() == {"wolf_pelts_start"}
    with pytest.raises(ops.OpError, match="Village: can't be read"):
        project.remove_quest("other")
    assert "other" in project.data[QUESTS]["quests"][0]["id"]
    assert [u["place"] for u in project.quest_uses(unread=True) if u["quest"] == "other"] == ["Village: can't be read"]
    old = tools.apply_ops([{"type": "delete_quest_definition", "quest_id": "other"}], root=str(root), validate=False)
    assert old["ok"] is False and "Village: can't be read" in json.dumps(old)


def test_the_items_used_in_list_names_a_quest_step_and_the_delete_is_refused(root: Path) -> None:
    assert _apply(root, [{"op": "add_item", "name": "Wolf Pelt"}])["ok"]
    _file(root, "list", ITEM_QUEST)
    project = _damaged(root)
    places = [u["place"] for u in project.item_uses("wolf_pelt")]
    assert any("Quest 'Bring', step 'Get'" in p for p in places) and "Village: can't be read" in places
    with pytest.raises(ops.OpError, match="Bring"):
        project.remove_item("wolf_pelt")


# --- review r2: the notices, the flags an object sets, the repairs nobody noticed ---------------------------------------------
@pytest.mark.parametrize("auto", [None, True])
def test_linking_the_start_of_a_quest_that_starts_with_the_game_says_it_no_longer_does(root: Path, auto: Any) -> None:
    quest = {"id": "wolf_pelts", "title": "Wolf Pelts", "stages": [{"id": "a", "title": "A"}], **({} if auto is None else {"auto_start": auto})}
    _with_hunter(root, "list", quest)
    done = _apply(root, [{**LINK, "quest": "wolf_pelts"}])
    assert done["ok"] and any("'Wolf Pelts' no longer starts as the game starts" in w for w in done["warnings"]), done


def test_linking_a_step_or_a_quest_an_answer_already_starts_says_nothing_about_the_game(root: Path) -> None:
    _with_hunter(root, "list", OTHER)
    done = _apply(root, [{"op": "add_quest", "title": "Wolf Pelts", "steps": ["a"], "start": "answer"}, {**LINK, "quest": "@0"}])
    assert done["ok"] and not any("no longer starts" in w for w in done.get("warnings", [])), done


def test_a_flag_an_objects_event_behaviour_sets_counts_as_used_and_the_quest_takes_another_name(root: Path) -> None:
    project = _open(root)
    _put(project, _hunter(), {"id": "gate", "name": "Gate", "x": 300, "y": 96, "behaviours": ["SetGameStateOnEvent"],
                              "behaviour_config": {"SetGameStateOnEvent": {"event_type": "x", "set_flags": {"wolf_pelts_started": True}}}})
    project.save()
    _file(root, "list", OTHER)
    done = _apply(root, [{"op": "add_quest", "title": "Wolf Pelts", "steps": ["a"]}, {**LINK, "quest": "@0"}])
    assert done["ok"] and _by_id(root)["wolf_pelts"]["start_flags"] == {"wolf_pelts_started_2": True}, done
    assert any("'wolf_pelts_started' is used elsewhere" in w for w in done["warnings"]), done


def test_studios_own_link_says_when_a_room_could_not_be_read_and_its_answers_were_not_compared(root: Path) -> None:
    _file(root, "list", OTHER)
    project = _damaged(root)
    _put(project, _hunter())
    project.add_quest("Wolf Pelts", steps=["a"])
    project.notices.clear()
    project.link_answer("hunter", "a", 0, "wolf_pelts", "start")
    assert any("Village can't be read, so its answers weren't compared" in n for n in project.notices), project.notices


def test_a_quest_with_the_id_that_appeared_on_the_file_meanwhile_is_refused_at_add_quest_naming_it(root: Path) -> None:
    _file(root, "list", OTHER)
    project = _open(root)
    project.quest_warnings()  # (the quests are read now)
    assert "other" in json.dumps(project.data[QUESTS])
    _file(root, "list", OTHER, {"id": "wolf_pelts", "title": "Their Pelts", "stages": [{"id": "s", "title": "S"}]})
    before = _tree(root)
    with pytest.raises(ops.OpError, match="wolf_pelts"):
        project.add_quest("Wolf Pelts", steps=["a"])
    assert _tree(root) == before and not project.is_dirty


def test_a_project_switch_forgets_the_quests_the_last_project_held(tmp_path: Path) -> None:
    from unittest.mock import MagicMock

    from engine.quests import QuestManager

    quests = tmp_path / "quests.json"
    quests.write_text(json.dumps({"quests": [{"id": "from_file", "title": "File", "stages": [{"id": "s", "title": "S"}]}]}), encoding="utf-8")
    window = MagicMock()
    window.game_state.values = {}
    manager = QuestManager(window, data_path=str(quests))
    manager.install_document({"quests": [{"id": "unsaved", "title": "Unsaved", "stages": [{"id": "s", "title": "S"}]}]})
    assert "unsaved" in manager._definitions and "from_file" not in manager._definitions
    manager.relocate()  # (the main menu's project switch)
    assert "from_file" in manager._definitions and "unsaved" not in manager._definitions


# --- an answer id two people have (P2-3) -------------------------------------------------------------------------------------
def test_an_answer_id_another_person_has_too_gets_this_answer_an_id_of_its_own(root: Path) -> None:
    _two_yes(root, WOLF)
    assert _apply(root, [{**LINK, "quest": "wolf", "step": "find"}])["ok"]
    assert _choice(root)["id"] == "wolf_find_done" and _choice(root, "miller")["id"] == "yes"  # (Miller's answer is left alone)
    assert _by_id(root)["wolf"]["stages"][0]["complete_on"]["payload"]["choice_id"] == "wolf_find_done"


def test_an_answer_id_a_quest_listens_to_and_another_person_has_is_refused_naming_who(root: Path) -> None:
    quest = {**OTHER, "stages": [{"id": "s", "title": "S", "start_on_event": {"type": "dialogue_choice", "payload": {"choice_id": "yes"}}}]}
    _two_yes(root, quest, WOLF)
    said = _refused(root, [{**LINK, "quest": "wolf", "step": "find"}], "Miller", "listens")
    assert said
    assert _apply(root, [{**LINK}])["ok"]  # (unlinking goes through: the quest stops listening, there is always a way out)
    assert "choice_id" not in json.dumps(_by_id(root)["other"]["stages"][0].get("start_on_event") or {})


def test_a_copy_of_a_linked_person_does_not_carry_the_answer_id_a_quest_listens_to(root: Path) -> None:
    _with_hunter(root, "list", OTHER)
    assert _apply(root, [{"op": "add_quest", "title": "Wolf Pelts", "steps": ["a"]}, {**LINK, "quest": "@0"}])["ok"]
    project = _open(root)
    hunter = next(e for e in project.scene(project.current)["entities"] if e["id"] == "hunter")
    authoring.apply(project, [{"op": "paste_entity", "entity": hunter, "x": 300, "y": 300}])
    copies = [e for e in project.scene(project.current)["entities"] if e.get("name", "").startswith("Hunter ")]
    assert len(copies) == 1
    from engine.project_ops_quests import answers_of

    assert [c.get("id") for c in answers_of(copies[0])] == [None]  # (the copy's answer has no id: the quest stays with the original)
    assert [c.get("id") for c in answers_of(hunter)] == ["wolf_pelts_start"]


def test_a_copy_keeps_the_ids_of_answers_nothing_listens_to(root: Path) -> None:
    _with_hunter(root, "list", OTHER, id="my_own_id", once=True)
    project = _open(root)
    hunter = next(e for e in project.scene(project.current)["entities"] if e["id"] == "hunter")
    authoring.apply(project, [{"op": "paste_entity", "entity": hunter, "x": 300, "y": 300}])
    copy_ = next(e for e in project.scene(project.current)["entities"] if e.get("name") == "Hunter 2")
    from engine.project_ops_quests import answers_of

    assert [(c.get("id"), c.get("once")) for c in answers_of(copy_)] == [("my_own_id", True)]


def test_a_copy_drops_an_id_a_step_listens_to_even_one_the_creator_wrote(root: Path) -> None:
    quest = {**OTHER, "stages": [{"id": "s", "title": "S", "start_on_event": {"type": "dialogue_choice", "payload": {"choice_id": "my_own_id"}}}]}
    _with_hunter(root, "list", quest, id="my_own_id")
    project = _open(root)
    hunter = next(e for e in project.scene(project.current)["entities"] if e["id"] == "hunter")
    authoring.apply(project, [{"op": "paste_entity", "entity": hunter, "x": 300, "y": 300}])
    copy_ = next(e for e in project.scene(project.current)["entities"] if e.get("name") == "Hunter 2")
    from engine.project_ops_quests import answers_of

    assert [c.get("id") for c in answers_of(copy_)] == [None] and [c.get("id") for c in answers_of(hunter)] == ["my_own_id"]


def test_copy_delete_paste_keeps_the_id_the_quest_listens_to_also_in_another_room(root: Path) -> None:
    from engine.project_ops_quests import answers_of

    _with_hunter(root, "list", OTHER)
    project = _open(root)
    assert _apply(root, [{"op": "add_quest", "title": "Wolf Pelts", "steps": ["a"]}, {**LINK, "quest": "@0"}])["ok"]
    project = _open(root)
    start = project.current
    hall = project.add_room("Hall")
    hunter = next(e for e in project.scene(start)["entities"] if e["id"] == "hunter")
    authoring.apply(project, [{"op": "paste_entity", "entity": hunter, "x": 300, "y": 300}])  # (copy and paste, none deleted)
    assert [c.get("id") for c in answers_of(next(e for e in project.scene(start)["entities"] if e.get("name") == "Hunter 2"))] == [None]
    authoring.apply(project, [{"op": "remove_entity", "entity_id": "hunter"}])  # (the move: cut, then paste)
    authoring.apply(project, [{"op": "remove_entity", "room": start, "entity_id": next(
        e["id"] for e in project.scene(start)["entities"] if e.get("name") == "Hunter 2")}])
    authoring.apply(project, [{"op": "paste_entity", "room": hall, "entity": hunter, "x": 64, "y": 64}])
    moved = next(e for e in project.scene(hall)["entities"] if e.get("name") == "Hunter")
    assert [c.get("id") for c in answers_of(moved)] == ["wolf_pelts_start"]


# --- the quest owns its flags (P2-4, P3-6): each row of the review's table -------------------------------------------------------
def test_a_second_answer_linked_to_the_same_step_takes_over_and_no_answer_sets_a_flag(root: Path) -> None:
    project = _open(root)
    _put(project, _hunter(), {**_hunter(), "id": "second", "name": "Second", "x": 200})
    project.save()
    _file(root, "list", OTHER)
    assert _apply(root, [{"op": "add_quest", "title": "Wolf Pelts", "steps": ["a", "b"]}, {**LINK, "quest": "@0"},
                         {**LINK, "entity_id": "second", "quest": "wolf_pelts"}])["ok"]
    stage = _by_id(root)["wolf_pelts"]["stages"][0]
    assert stage["start_on_event"]["payload"] == {"choice_id": "wolf_pelts_start_2"}
    assert "set_flags" not in _choice(root) and "set_flags" not in _choice(root, "second")  # (the first no longer starts it)


def test_the_finishing_flag_stays_the_quests_when_a_step_is_added_after_the_linked_one(root: Path) -> None:
    _with_hunter(root, "list", OTHER)
    assert _apply(root, [{"op": "add_quest", "title": "Wolf Pelts", "steps": ["a"]}, {**LINK, "quest": "@0", "step": "a"}])["ok"]
    assert _apply(root, [{"op": "set_quest", "quest": "wolf_pelts", "steps": [{"id": "a"}, "b"]}])["ok"]
    assert "set_flags" not in _choice(root)  # (nothing the answer set is one step too early now)
    assert _by_id(root)["wolf_pelts"]["reward"]["set_flags"] == {"wolf_pelts_done": True}  # (the quest sets it as it ends)


def test_a_quest_with_a_linked_answer_is_not_removed_until_it_is_unlinked(root: Path) -> None:
    _with_hunter(root, "list", OTHER)
    assert _apply(root, [{"op": "add_quest", "title": "Wolf Pelts", "steps": ["a"]}, {**LINK, "quest": "@0"}])["ok"]
    _refused(root, [{"op": "remove_quest", "quest": "wolf_pelts"}], "Hunter", "answer 'I'll help'", "linked")
    assert _apply(root, [{**LINK}, {"op": "remove_quest", "quest": "wolf_pelts"}])["ok"]


@pytest.mark.parametrize("flags", [{"wolf_pelts_started": True}, {"wolf_pelts_started": False}])
def test_the_flags_a_person_wrote_on_an_answer_are_never_touched_by_a_link_or_an_unlink(root: Path, flags: dict[str, bool]) -> None:
    _with_hunter(root, "list", OTHER, set_flags=flags)
    before = _choice(root)
    assert _apply(root, [{"op": "add_quest", "title": "Wolf Pelts", "steps": ["a"]}, {**LINK, "quest": "@0"}, {**LINK}])["ok"]
    assert {k: v for k, v in _choice(root).items() if k != "id"} == {k: v for k, v in before.items() if k != "id"}
    # (and the quest takes a name nothing else uses: the answer's own flag is the project's)
    assert _by_id(root)["wolf_pelts"]["start_flags"] == {"wolf_pelts_started_2": True}


def test_a_flag_name_used_elsewhere_gets_a_free_one_and_the_answer_says_so(root: Path) -> None:
    other = {**OTHER, "id": "o2", "reward": {"set_flags": {"wolf_pelts_done": True}}}
    _with_hunter(root, "list", other)
    done = _apply(root, [{"op": "add_quest", "title": "Wolf Pelts", "steps": ["a"]}, {**LINK, "quest": "@0"}])
    assert done["ok"], done
    quest = _by_id(root)["wolf_pelts"]
    assert quest["start_flags"] == {"wolf_pelts_started": True} and quest["reward"]["set_flags"] == {"wolf_pelts_done_2": True}
    assert any("'wolf_pelts_done' is used elsewhere" in w and "'wolf_pelts_done_2'" in w for w in done["warnings"]), done


def test_a_quest_with_flags_of_its_own_is_not_given_more(root: Path) -> None:
    _with_hunter(root, "list", {**OTHER, "start_flags": {"mine": True}, "reward": {"set_flags": {"mine_done": True}}})
    assert _apply(root, [{**LINK, "quest": "other", "step": "start"}])["ok"]
    quest = _by_id(root)["other"]
    assert quest["start_flags"] == {"mine": True} and quest["reward"] == {"set_flags": {"mine_done": True}}


def test_a_quest_made_to_start_with_the_game_and_linked_then_unlinked_says_nothing_starts_it(root: Path) -> None:
    _with_hunter(root, "list", OTHER)
    done = _apply(root, [{"op": "add_quest", "quest_id": "wolf_pelts", "fields": {"title": "Wolf Pelts", "auto_start": True,
                                                                                    "stages": [{"id": "a", "title": "A"}]}},
                         {**LINK, "quest": "wolf_pelts"}, {**LINK}])
    assert done["ok"] and _by_id(root)["wolf_pelts"]["auto_start"] is False
    assert any("Nothing starts the quest 'Wolf Pelts'" in w for w in done["warnings"]), done  # (said, not silent)


def test_start_flags_can_be_set_with_the_quest_and_a_flag_set_to_false_is_kept(root: Path) -> None:
    _file(root, "list", {**OTHER, "start_flags": {"a": True, "off": False}, "reward": {"set_flags": {"z": True, "zoff": False}}})
    assert _apply(root, [{"op": "set_quest", "quest": "other", "start_flags": ["b"], "flags": ["y"]}])["ok"]
    quest = _by_id(root)["other"]
    assert quest["start_flags"] == {"b": True, "off": False} and quest["reward"]["set_flags"] == {"y": True, "zoff": False}
    listed = authoring_session.read_project(root)["quests"][0]
    assert listed["start_flags"] == ["b"] and listed["flags"] == ["y"]


def test_start_set_to_what_the_quest_has_writes_nothing(root: Path) -> None:
    data = _file(root, "list", OTHER)
    assert _apply(root, [{"op": "set_quest", "quest": "other", "start": "game"}])["ok"]  # (it starts with the game already)
    assert (root / QUESTS).read_bytes() == data


# --- every place that names a quest or an item (P2-5) --------------------------------------------------------------------------
def _crate(**config: Any) -> dict[str, Any]:
    return {"id": "watcher", "name": "Watcher", "x": 40, "y": 40, "behaviours": ["SetGameStateOnEvent"],
            "behaviour_config": {"SetGameStateOnEvent": {"event_type": "quest_completed", **config}}}


def test_an_objects_event_filter_that_names_a_quest_keeps_it_and_says_where(root: Path) -> None:
    project = _open(root)
    _put(project, _crate(payload_field="quest_id", payload_value="wolf"))
    project.save()
    _file(root, "list", WOLF, OTHER)
    _refused(root, [{"op": "remove_quest", "quest": "wolf"}], "'Wolf' is still used in", "Watcher (SetGameStateOnEvent)")
    assert _apply(root, [{"op": "remove_quest", "quest": "other"}])["ok"]


def test_an_objects_event_filter_that_names_an_item_keeps_it(root: Path) -> None:
    project = _open(root)
    _put(project, _crate(payload_field="item_id", payload_value="wolf_pelt"))
    project.save()
    assert _apply(root, [{"op": "add_item", "name": "Wolf Pelt"}])["ok"]
    _refused(root, [{"op": "remove_item", "item_id": "wolf_pelt"}], "'Wolf Pelt' is still used in", "Watcher (SetGameStateOnEvent)")


def test_another_quest_that_waits_for_this_one_keeps_it_but_a_quest_naming_itself_does_not(root: Path) -> None:
    after = {**OTHER, "id": "after", "title": "After", "stages": [{"id": "s", "title": "S", "start_on_event": {
        "type": "quest_completed", "payload": {"quest_id": "wolf"}}}]}
    selfish = {**OTHER, "id": "selfish", "title": "Selfish", "stages": [{"id": "s", "title": "S", "complete_on": {
        "type": "quest_completed", "payload": {"quest_id": "selfish"}}}]}
    _file(root, "list", WOLF, after, selfish)
    _refused(root, [{"op": "remove_quest", "quest": "wolf"}], "Quest 'After', step 'S'")
    assert _apply(root, [{"op": "remove_quest", "quest": "selfish"}])["ok"]
    assert _apply(root, [{"op": "remove_quest", "quest": "after"}, {"op": "remove_quest", "quest": "wolf"}])["ok"]


def test_the_old_delete_tool_refuses_a_quest_in_use_with_studio_closed_as_it_does_open(root: Path) -> None:
    project = _open(root)
    _put(project, {"id": "elder", "name": "Elder", "x": 10, "y": 10, "behaviours": ["QuestGiver"],
                   "behaviour_config": {"QuestGiver": {"quest_id": "wolf"}}})
    project.save()
    data = _file(root, "list", WOLF, OTHER)
    refused = tools.apply_ops([{"type": "delete_quest_definition", "quest_id": "wolf"}], root=str(root), validate=False)
    assert refused["ok"] is False and "Elder (QuestGiver)" in json.dumps(refused) and (root / QUESTS).read_bytes() == data
    assert tools.apply_ops([{"type": "delete_quest_definition", "quest_id": "other"}], root=str(root), validate=False)["ok"]


# --- taking steps away, and what the summary shows (P3-1, P3-7) -------------------------------------------------------------------
def test_taking_a_step_away_says_what_happens_to_a_player_at_it(root: Path) -> None:
    _file(root, "list", WOLF)
    done = _apply(root, [{"op": "set_quest", "quest": "wolf", "steps": [{"id": "find"}]}])
    assert done["ok"], done
    assert any("'Slay'" in w and "is gone" in w and "stays active" in w for w in done["warnings"]), done
    again = _apply(root, [{"op": "set_quest", "quest": "wolf", "title": "Wolves"}])
    assert "is gone" not in json.dumps(again.get("warnings"))  # (said when it happens)


def test_a_summary_of_steps_with_no_id_names_the_step_that_goes_and_an_emptied_field_is_said(root: Path) -> None:
    _file(root, "list", {"id": "b", "title": "B", "x": None, "stages": [{"title": "One " + "long " * 30}, {"title": "Two"}]})
    done = _apply(root, [{"op": "set_quest", "quest": "b", "steps": [{"title": "One " + "long " * 30}], "fields": {"x": None}}])
    summary = json.dumps(done["summary"])
    assert done["ok"] and "removes step 'Two'" in summary and "()" not in summary


# --- start_flags in the game (the runtime) ------------------------------------------------------------------------------------------
@pytest.mark.fast
def test_start_flags_are_set_once_as_the_quest_first_starts_and_never_for_a_quest_without_them() -> None:
    from engine.quests import QuestManager

    window = _Window()
    manager = QuestManager(window)
    manager.install_document({"quests": [{"id": "q", "title": "Q", "start_flags": {"q_started": True, "no": False},
                                          "stages": [{"id": "a", "title": "A"}, {"id": "b", "title": "B"}], "auto_start": False},
                                         {"id": "p", "title": "P", "auto_start": False, "stages": [{"id": "a", "title": "A"}]}]})
    assert window.flags == {}
    assert manager.start_quest("p") and window.flags == {}  # (a quest without the field behaves exactly as before)
    assert manager.start_quest("q")
    assert window.flags == {"q_started": True, "no": False}
    window.flags.clear()
    manager.complete_stage("q", "a")  # (the next step starting is not the quest starting)
    assert window.flags == {}


@pytest.mark.fast
def test_the_validator_knows_start_flags() -> None:
    from engine.quest_runtime.validation import validate_quest_definition

    base = {"id": "q", "title": "Q", "stages": [{"id": "a", "title": "A"}]}
    assert validate_quest_definition({**base, "start_flags": {"x": True}}) == []
    assert [e.code for e in validate_quest_definition({**base, "start_flags": ["x"]})] == ["start_flags.type"]
    assert [e.code for e in validate_quest_definition({**base, "start_flags": {"x": "yes"}})] == ["start_flags.value.type"]


def test_a_step_with_a_trigger_that_asks_for_more_than_the_answer_is_left_as_it_is(root: Path) -> None:
    """A trigger with a filter beside its payload (``payload_field``) is somebody's own, not Mesh's link."""
    asking = {"type": "dialogue_choice", "payload": {"choice_id": "yes"}, "payload_field": "entity", "payload_value": "Miller"}
    _with_hunter(root, "list", {**OTHER, "stages": [{"id": "s", "title": "S", "start_on_event": asking}]})
    _refused(root, [{**LINK, "quest": "other", "step": "start"}], "Miller", "doesn't replace")
    assert _by_id(root)["other"]["stages"][0]["start_on_event"] == asking


@pytest.mark.fast
def test_a_name_an_object_holds_is_refused_by_the_writer_itself() -> None:
    from engine import project_ops_quests as quests

    doc: dict[str, Any] = {"quests": {"a": None}}
    with pytest.raises(ops.OpError, match="already has an entry named 'a'"):
        quests._write(doc, "a", "a", {"title": "x"}, None, new=True)
    assert quests._write(doc, "a", "a", {"title": "x"}, None)["quests"]["a"] == {"title": "x"}  # (an edit goes where the key is)


@pytest.mark.parametrize("field", ["event_filter", "payload_filter"])
def test_a_filter_object_of_a_behaviour_that_names_a_quest_keeps_it(root: Path, field: str) -> None:
    project = _open(root)
    _put(project, {"id": "w", "name": "W", "x": 40, "y": 40, "behaviours": ["ActionListRunner"],
                   "behaviour_config": {"ActionListRunner": {"event_type": "quest_completed", field: {"quest_id": "wolf"}}}})
    project.save()
    _file(root, "list", WOLF)
    from engine.project_ops_quests import event_uses

    assert [(u["kind"], u["name"]) for u in event_uses(
        {"start": _open(root).scene(_open(root).current)}, {}, (), None, ())] == [("quest", "wolf")]
