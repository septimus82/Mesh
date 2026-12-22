"""A project file that can't be read is refused and left as it is, never taken for an empty one and written over.

``create_quest`` in a plan read ``quests.json``, took a file with one stray comma for an empty list, and wrote it back with
its own quest alone: every other quest was gone, exit code 0. The quest, item and dialogue forms did the same: an unreadable
file opened as no entries, and saving one new entry replaced the file.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any, Callable, Iterator

import pytest

from engine import json_io
from engine.paths import using_content_roots
from engine.tooling import plan_executor
from engine.tooling.plan_executor import PlanExecutor
from engine.tooling.plan_types import Action, Plan
from mesh_cli import ai

pytestmark = pytest.mark.integration  # (filesystem, cwd)

QUESTS, WORLD, HALL, CAVE = "assets/data/quests.json", "worlds/main.json", "scenes/hall.json", "scenes/cave.json"
STRAY_COMMA = b'{\n  "quests": [\n    {"id": "mine", "title": "A year of work"},\n  ]\n}\n'
MAKE_QUEST = Action("create_quest", {"path": QUESTS, "id": "new", "title": "New", "type": "fetch"}, "makes a quest")


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    path = tmp_path / "game"
    for rel, data in {
        "config.json": {"start_scene": HALL, "world_file": WORLD}, HALL: {"name": "hall", "layers": [], "entities": []},
        CAVE: {"name": "cave", "layers": [], "entities": []}, QUESTS: {"quests": [{"id": "mine", "title": "Mine"}]},
        WORLD: {"scenes": {"hall": {"path": HALL}, "cave": {"path": CAVE}}, "links": []},
    }.items():
        (path / rel).parent.mkdir(parents=True, exist_ok=True)
        (path / rel).write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.chdir(path)
    with using_content_roots([path]):
        yield path


def _tree(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*"))
            if p.is_file() and p.name != "owner.lock"}


def _apply(root: Path, *actions: Action) -> int:
    """``mesh apply-plan``."""
    plan = root.parent / "plan.json"
    plan.write_text(json.dumps({"wizard": "t", "version": 1, "inputs": {}, "actions": [vars(a) for a in actions]}),
                    encoding="utf-8")
    return ai._handle_apply_plan(argparse.Namespace(plan_path=str(plan), from_triage=False, no_lint=False, dry_run=False,
                                                    run_tests=False, ai_safe=False))


def _npc(scene: str) -> Action:
    return Action("add_npc", {"scene_path": scene, "role": "villager", "name": "Porter"}, "adds a porter")


# --------------------------------------------------------------------------------------- plans
def test_one_stray_comma_never_costs_the_other_quests(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (root / QUESTS).write_bytes(STRAY_COMMA)
    before = _tree(root)
    assert _apply(root, _npc(HALL), MAKE_QUEST) == 1  # (the hall first: found before that is written too)
    out = capsys.readouterr().out
    assert "quests.json isn't valid JSON" in out and re.search(r"line [34], ", out) and "left as it is" in out  # (Pythons differ)
    assert _tree(root) == before


@pytest.mark.parametrize("content, says", [
    (b"", "line 1"), (b"  \n", "isn't valid JSON"), (b'{"quests": [{"id": "caf\xe9"}]}', "isn't UTF-8 text"),
    (b'[{"id": "mine"}]', "isn't a JSON object"), (b'{"quests": {"mine": {"title": "Mine"}}}', '"quests" isn\'t a list'),
    (b'{"quests": null}', '"quests" isn\'t a list')],
    ids=["empty", "only spaces", "not utf-8", "a list", "quests by id", "null"])
def test_anything_that_isnt_a_quest_list_is_left_alone(root: Path, content: bytes, says: str,
                                                       capsys: pytest.CaptureFixture[str]) -> None:
    (root / QUESTS).write_bytes(content)
    before = _tree(root)
    assert _apply(root, MAKE_QUEST) == 1
    assert says in capsys.readouterr().out and _tree(root) == before


def test_a_byte_order_mark_is_read_past_as_the_game_reads_it(root: Path) -> None:
    (root / QUESTS).write_bytes(b"\xef\xbb\xbf" + (root / QUESTS).read_bytes())
    assert _apply(root, MAKE_QUEST) == 0
    assert [q["id"] for q in json.loads((root / QUESTS).read_text(encoding="utf-8"))["quests"]] == ["mine", "new"]


@pytest.mark.parametrize("before", [None, b"{}"], ids=["no file", "no quests yet"])
def test_a_quest_list_that_isnt_there_yet_is_still_made(root: Path, before: bytes | None) -> None:
    (root / QUESTS).unlink()
    if before is not None:
        (root / QUESTS).write_bytes(before)
    assert _apply(root, MAKE_QUEST) == 0
    assert [q["id"] for q in json.loads((root / QUESTS).read_text(encoding="utf-8"))["quests"]] == ["new"]


READERS: dict[str, tuple[Action, str]] = {  # each action that reads a file and writes it back, and that file
    "add_npc": (_npc(CAVE), CAVE),
    "add_npc_dialogue": (Action("add_npc_dialogue", {"scene_path": CAVE, "npc_name": "x", "lines": ["y"]}, "d"), CAVE),
    "add_transition": (Action("add_transition", {"scene_path": CAVE, "target_scene": HALL}, "d"), CAVE),
    "add_puzzle_switch_door": (Action("add_puzzle_switch_door", {"scene_path": CAVE}, "d"), CAVE),
    "create_quest": (MAKE_QUEST, QUESTS),
    "polish_scene": (Action("polish_scene", {"path": CAVE}, "d"), CAVE),
    "validate": (Action("validate", {"scene_path": CAVE}, "d"), CAVE),
    "wire_world": (Action("wire_world", {"world_path": WORLD, "scene_id": "x", "scene_path": HALL}, "d"), WORLD),
    "auto_wire_transitions": (Action("auto_wire_transitions", {"world_path": WORLD}, "d"), WORLD),
    "auto_wire_transitions, a room": (Action("auto_wire_transitions", {"world_path": WORLD}, "d"), CAVE),
}


def test_every_kind_of_action_is_checked_or_reads_nothing() -> None:
    from engine.tooling.plan_linter import ACTION_SCHEMAS

    assert {action.type for action, _ in READERS.values()} == set(ACTION_SCHEMAS) - {"create_scene", "init_pack"}


@pytest.mark.parametrize("kind", READERS)
def test_an_unreadable_file_is_found_before_the_plan_writes_anything(root: Path, kind: str,
                                                                     capsys: pytest.CaptureFixture[str]) -> None:
    action, file = READERS[kind]
    (root / file).write_bytes(b'{\n  "entities": oops\n}\n')
    before = _tree(root)
    assert _apply(root, _npc(HALL), action) == 1
    out = capsys.readouterr().out
    assert f"{Path(file).name} isn't valid JSON" in out and "line 2, column 15" in out
    assert _tree(root) == before


def test_a_plan_may_still_replace_an_unreadable_room(root: Path) -> None:
    """``create_scene`` reads nothing, so it is how a plan mends one; the actions after it read the new room."""
    (root / CAVE).write_bytes(b"{ not json")
    assert _apply(root, Action("create_scene", {"path": CAVE, "template": "empty"}, "makes it anew"), _npc(CAVE),
                  READERS["auto_wire_transitions"][0]) == 0
    assert "Porter" in (root / CAVE).read_text(encoding="utf-8")


def test_one_found_only_partway_leaves_the_file_and_says_how_to_undo(root: Path, monkeypatch: pytest.MonkeyPatch,
                                                                     capsys: pytest.CaptureFixture[str]) -> None:
    before = _tree(root)
    run = PlanExecutor._run_action

    def spoiled(self: PlanExecutor, action: Action) -> None:  # (another program breaks it while the plan runs)
        if action is MAKE_QUEST:
            (root / QUESTS).write_bytes(STRAY_COMMA)
        run(self, action)

    monkeypatch.setattr(plan_executor.PlanExecutor, "_run_action", spoiled)
    with pytest.raises(ValueError, match="isn't valid JSON"):
        PlanExecutor().execute(Plan("t", 1, {}, [_npc(HALL), MAKE_QUEST]))
    out = capsys.readouterr().out
    assert "half applied" in out and "hall.json" in out and "mesh undo-last-plan" in out
    assert (root / QUESTS).read_bytes() == STRAY_COMMA and (root / HALL).read_bytes() != before[HALL]


# --------------------------------------------------------------------------------------- the editor's forms
def _save_quest(path: Path) -> None:
    from engine.editor.quest_editor_model import save_quests

    save_quests([{"id": "new", "title": "New", "stages": [{"id": "start", "title": "Start"}]}], path)


def _save_item(path: Path) -> None:
    from engine.editor.item_editor_model import save_items

    save_items([{"id": "new", "name": "New"}], path)


def _save_dialogue(path: Path) -> None:
    from engine.editor.dialogue_editor_model import save_dialogues

    save_dialogues([{"id": "new", "start_node": "a", "script": {"a": {"text": "Hello."}}}], path)


@pytest.mark.parametrize("save", [_save_quest, _save_item, _save_dialogue], ids=["quests", "items", "dialogues"])
@pytest.mark.parametrize("content", [b'{"entries": [1,]}', b"[]", b"", b"\xff\xfe"], ids=["comma", "a list", "empty", "not utf-8"])
def test_a_form_never_saves_over_a_file_it_couldnt_read(tmp_path: Path, save: Callable[[Path], None], content: bytes) -> None:
    path = tmp_path / "data.json"
    path.write_bytes(content)
    with pytest.raises(ValueError, match="left as it is"):
        save(path)
    assert path.read_bytes() == content
    path.unlink()
    save(path)  # (none yet: made, as before)
    assert "new" in path.read_text(encoding="utf-8")


@pytest.mark.parametrize("save, key", [(_save_item, "items"), (_save_dialogue, "dialogues"), (_save_quest, "quests")])
def test_a_form_never_saves_over_entries_it_doesnt_show(tmp_path: Path, save: Callable[[Path], None], key: str) -> None:
    path = tmp_path / "data.json"
    content = json.dumps({key: {"mine": {"name": "Mine"}}}).encode()  # (by id: the form showed none of them)
    path.write_bytes(content)
    with pytest.raises(ValueError):
        save(path)
    assert path.read_bytes() == content


def test_read_object_says_where(tmp_path: Path) -> None:
    path: Any = tmp_path / "a.json"
    with pytest.raises(FileNotFoundError):
        json_io.read_object(path)
    path.write_text('{"a": 1,\n "b": }', encoding="utf-8")
    with pytest.raises(ValueError, match=r"a\.json isn't valid JSON.*line 2, column 7"):
        json_io.read_object(path)
