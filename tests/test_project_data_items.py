"""The shared base of the Studio forms (F3): ``Project.data`` and the item operations ``add_item``, ``set_item``,
``remove_item``.

Every test runs on a real project on disk and goes in by a production way: ``authoring_session.apply`` (what MCP's
``apply_changes`` and ``mesh author`` use), the CLI in a subprocess, Mesh Studio's own proposals (``StudioAIHost``), or
``Project`` as Studio drives it. A refusal changes no file: the bytes of every file are compared."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from engine import authoring, authoring_session, project_save
from engine import project_ops as ops
from engine.project_save import SaveError
from engine.project_scaffold import create_project
from engine.studio_ai import Proposal, StudioAIHost
from engine.studio_project import Project

pytestmark = pytest.mark.integration  # (a real project on disk, as the F3 save tests)

WORLD = "packs/core_regions/worlds/main.json"
ITEMS = "assets/data/items.json"
START = "packs/core_regions/scenes/start.json"
REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def made(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("items") / "game"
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


def _items(root: Path) -> list[dict[str, Any]]:
    return list(json.loads((root / ITEMS).read_text(encoding="utf-8"))["items"])


def _ids(root: Path) -> list[str]:
    return [e["id"] for e in _items(root)]


def _write(root: Path, data: bytes) -> None:
    (root / ITEMS).write_bytes(data)


def _put(project: Project, *entities: dict[str, Any]) -> None:
    """Objects with their behaviours' settings written as a creator would, into the open room."""
    project.edit_scene(lambda scene: {**scene, "entities": [*scene["entities"], *entities]})


def _hunter(count: int = 5, field: str = "take_item", item: str = "wolf_pelt") -> dict[str, Any]:
    choice = {"text": "Here", field: [{"id": item, "count": count}]}
    return {"id": "hunter", "name": "Hunter", "x": 96, "y": 96, "behaviour_config": {"Dialogue": {"dialogue": {
        "speaker": "Hunter", "nodes": {"a": {"text": "Hi", "choices": [choice]}}}}}}


STARTER = ["healing_potion", "rusty_sword", "old_key"]


# --- the operations, through the way MCP and `mesh author` go ------------------------------------------------------
def test_add_set_and_remove_an_item_by_the_authoring_api(root: Path) -> None:
    done = authoring_session.apply(root, [{"op": "add_item", "name": "Wolf Pelt"},
                                          {"op": "add_item", "name": "Iron Sword", "use": "weapon", "amount": 7}])
    assert done["ok"], done
    assert done["created"] == {"0": "wolf_pelt", "1": "iron_sword"}
    assert any(line == "New item: Wolf Pelt" for line in done["summary"])
    pelt = _items(root)[-2]
    assert (pelt["id"], pelt["stackable"], pelt["max_stack"], pelt["effects"]) == ("wolf_pelt", True, 99, {})
    sword = _items(root)[-1]
    assert (sword["max_stack"], sword["stackable"], sword["effects"], sword["tags"]) == (
        1, False, {"damage": 7}, ["equipment", "weapon"])

    # renaming changes the name people see; the id stays; fields the form doesn't know stay
    changed = authoring_session.apply(root, [{"op": "set_item", "item_id": "rusty_sword", "name": "Old Blade", "carry": 3},
                                             {"op": "set_item", "item_id": "Wolf Pelt", "description": "Warm."}])
    assert changed["ok"], changed
    blade = next(e for e in _items(root) if e["id"] == "rusty_sword")
    assert (blade["name"], blade["max_stack"], blade["stackable"], blade["effects"]) == ("Old Blade", 3, True,
                                                                                     {"damage": 5, "tier": 1})
    assert _ids(root) == [*STARTER, "wolf_pelt", "iron_sword"]

    gone = authoring_session.apply(root, [{"op": "remove_item", "item_id": "iron_sword"}])
    assert gone["ok"] and "Removed item: Iron Sword" in gone["summary"]
    assert _ids(root) == [*STARTER, "wolf_pelt"]


def test_a_new_item_gets_a_unique_id_from_its_name_and_never_a_changed_one(root: Path) -> None:
    done = authoring_session.apply(root, [{"op": "add_item", "name": "Wolf Pelt"}, {"op": "add_item", "name": "wolf-pelt"},
                                          {"op": "set_item", "item_id": "@1", "name": "Pelt Two"}])
    assert done["ok"], done
    assert _ids(root)[3:] == ["wolf_pelt", "wolf_pelt_2"]
    assert [e["name"] for e in _items(root)][3:] == ["Wolf Pelt", "Pelt Two"]
    refused = authoring_session.apply(root, [{"op": "set_item", "item_id": "wolf_pelt", "id": "other"}])
    assert not refused["ok"] and "unknown setting" in refused["message"]


@pytest.mark.parametrize("changes, words", [
    ([{"op": "add_item", "name": "  "}], "needs a name"),
    ([{"op": "add_item", "name": "Healing Potion"}], "already an item called 'Healing Potion'"),
    ([{"op": "add_item", "name": "healing potion"}], "already an item called"),
    ([{"op": "add_item", "name": "Tonic", "use": "heal", "amount": 0}], "Heals must be above 0"),
    ([{"op": "add_item", "name": "Tonic", "use": "heal", "amount": -3}], "Heals must be above 0"),
    ([{"op": "add_item", "name": "Rock", "carry": 0}], "carry must be a whole number of at least 1"),
    ([{"op": "add_item", "name": "Rock", "carry": 2.5}], "carry must be a whole number"),
    ([{"op": "add_item", "name": "Rock", "amount": 3}], "amount only goes with"),
    ([{"op": "add_item", "name": "Rock", "use": "sing"}], "use must be one of"),
    ([{"op": "add_item", "name": "Rock", "picture": "assets/sprites/none.png"}], "There is no picture"),
    ([{"op": "add_item", "name": "Rock", "picture": "../x.png"}], "picture must be a path inside the project"),
    ([{"op": "set_item", "item_id": "ghost", "name": "X"}], "There is no item 'ghost'"),
    ([{"op": "set_item", "item_id": "old_key", "name": "Healing Potion"}], "already an item called"),
    ([{"op": "set_item", "item_id": "old_key", "name": ""}], "needs a name"),
    ([{"op": "set_item", "item_id": "old_key", "use": "heal", "amount": 0}], "Heals must be above 0"),
    ([{"op": "set_item", "item_id": "old_key", "slot": "armor"}], "slot only goes with worn"),
    ([{"op": "remove_item", "item_id": "ghost"}], "There is no item 'ghost'"),
    ([{"op": "add_item", "name": "Fine"}, {"op": "set_item", "item_id": "old_key", "carry": 0}], "carry must be"),
    ([{"op": "add_item", "name": "Tonic", "use": "heal", "slot": "armor"}], "slot only goes with worn"),
    ([{"op": "add_item", "name": "Two\nLines"}], "can't hold the character"),
    ([{"op": "add_item", "name": "Half \ud800"}], "can't hold the character"),
    ([{"op": "add_item", "name": "Rock", "description": 5}], "must be text"),
    ([{"op": "add_item", "name": "Rock", "description": {"a": 1}}], "must be text"),
    ([{"op": "add_item", "name": "Rock", "picture": "assets/data/items.json"}], "must be a picture file"),
    ([{"op": "add_item", "name": "Sword", "use": "weapon", "amount": 10 ** 400}], "can't be more than"),
    ([{"op": "add_item", "name": "Sword", "use": "weapon", "amount": 1e308}], "can't be more than"),
    ([{"op": "add_item", "name": "Rock", "carry": 10 ** 9}], "carry can't be more than"),
    ([{"op": "set_item", "item_id": "old_key", "description": "a\ud800"}], "can't hold the character"),
    ([{"op": "add_item", "name": "Helm", "use": "worn"}, {"op": "set_item", "item_id": "helm", "slot": None}],
     "slot must be a word"),
], ids=lambda value: value if isinstance(value, str) else value[-1]["op"] + ":" + str(sorted(value[-1])))
def test_a_refused_item_change_changes_no_file(root: Path, changes: list[dict[str, Any]], words: str) -> None:
    before = _tree(root)
    result = authoring_session.apply(root, changes)
    assert result["ok"] is False and result["reason"] == "invalid_change", result
    assert words in result["message"] and result["index"] == len(changes) - 1
    assert _tree(root) == before, "every file byte for byte, and its time"


def test_removing_an_item_that_is_still_used_is_refused_with_the_places(root: Path) -> None:
    project = _open(root)
    project.add_item("Wolf Pelt")
    project.add_item("Spare")
    _put(project, _hunter(),
         {"id": "wolf", "name": "Wolf", "x": 8, "y": 8, "behaviour_config": {"DropTable": {"drops": [
             {"item_id": "wolf_pelt", "chance": 1.0}]}}},
         {"id": "shop", "name": "Shop", "x": 8, "y": 8, "behaviour_config": {"Vendor": {"stock": [
             {"item_id": "wolf_pelt", "price": 3}]}}})
    project.save()
    before = _tree(root)
    result = authoring_session.apply(root, [{"op": "remove_item", "item_id": "wolf_pelt"}])
    assert result["ok"] is False and result["reason"] == "invalid_change"
    for place in ("Hunter's answer", "Wolf's loot", "Shop's shop"):
        assert place in result["message"]
    assert "It wasn't removed" in result["message"]
    assert _tree(root) == before
    assert authoring_session.apply(root, [{"op": "remove_item", "item_id": "spare"}])["ok"]  # (not used: removed)


def test_an_unknown_item_named_elsewhere_is_a_warning_and_not_a_refusal(root: Path) -> None:
    project = _open(root)
    project.add_item("Wolf Pelt")
    _put(project, {"id": "hunter", "name": "Hunter", "x": 96, "y": 96, "behaviour_config": {"Dialogue": {"dialogue": {
        "speaker": "Hunter", "nodes": {"a": {"text": "Hi", "choices": [{"text": "Here"}]}}}}}})
    project.save()
    done = authoring_session.apply(root, [{"op": "set_choice", "entity_id": "hunter", "node_id": "a", "index": 0,
                                           "take_item": {"id": "ghost_pelt", "count": 2}}])
    assert done["ok"], done
    assert done["warnings"] == ["Start: Hunter's answer names the item 'ghost_pelt', but this project has no such item."]
    # ... and one that can be named but not carried in that number
    again = authoring_session.apply(root, [{"op": "set_choice", "entity_id": "hunter", "node_id": "a", "index": 0,
                                            "take_item": {"id": "old_key", "count": 3}}])
    assert again["ok"] and again["warnings"] == ["Start: Hunter asks for Old Key x3, but only 1 can be carried."]
    # making the item (an item batch looks at every room) says nothing new about the one that was already named
    made_item = authoring_session.apply(root, [{"op": "add_item", "name": "Ghost Pelt"}])
    assert made_item["ok"] and "warnings" not in made_item
    # a dry run says it too, and writes nothing
    before = _tree(root)
    dry = authoring_session.apply(root, [{"op": "set_item", "item_id": "old_key", "carry": 1}], dry_run=True)
    assert dry["ok"] and dry["dry_run"] and "warnings" not in dry
    assert _tree(root) == before


def test_the_amount_and_slot_follow_what_an_item_is_for(root: Path) -> None:
    done = authoring_session.apply(root, [
        {"op": "add_item", "name": "Tonic", "use": "Eat/Drink"}, {"op": "add_item", "name": "Helm", "use": "worn"},
        {"op": "add_item", "name": "Ring", "use": "worn", "slot": "accessory", "amount": 1, "carry": 2},
        {"op": "set_item", "item_id": "tonic", "use": "weapon", "amount": 4}])
    assert done["ok"], done
    tonic, helm, ring = _items(root)[-3:]
    assert (tonic["effects"], tonic["tags"]) == ({"damage": 4}, ["equipment", "weapon"]) and "slot" not in tonic
    assert (helm["effects"], helm["slot"], helm["max_stack"]) == ({"defense": 2}, "armor", 1)
    assert (ring["effects"], ring["slot"], ring["max_stack"], ring["stackable"]) == ({"defense": 1}, "accessory", 2, True)


# --- saving: only what changed, in the file's own layout ----------------------------------------------------------
ODD = ('{\r\n    "items": [\r\n        {"id": "a",  "name": "A", "zeta": 1, "alpha": [1,2]},\r\n        {\r\n'
       '            "id": "b",\r\n            "name": "B",\r\n            "mystery": {"x": true}\r\n        }\r\n    ],\r\n'
       '    "note": "keep"\r\n}\r\n').encode()


def test_an_unchanged_project_saves_byte_for_byte_as_before(root: Path) -> None:
    project = _open(root)
    before = _tree(root)
    assert project.save() == [] and _tree(root) == before
    project.item_warnings()  # (reading the items is not a change)
    project.add_item("Wolf Pelt")
    assert project.is_dirty
    project.undo()
    assert not project.is_dirty
    assert project.save() == [] and _tree(root) == before, "an edit undone again writes nothing"


def test_only_the_changed_entries_are_put_on_the_file_in_its_own_layout(root: Path) -> None:
    _write(root, ODD)
    project = _open(root)
    project.set_item("b", description="d", carry=5)
    project.add_item("Pelt")
    project.save()
    data = (root / ITEMS).read_bytes()
    assert b"\n" not in data.replace(b"\r\n", b""), "every line ending is still CRLF"
    assert b'        {"id": "a",  "name": "A", "zeta": 1, "alpha": [1,2]},\r\n' in data, "an entry nobody changed"
    assert data.endswith(b'    ],\r\n    "note": "keep"\r\n}\r\n')
    doc = json.loads(data)
    assert [e["id"] for e in doc["items"]] == ["a", "b", "pelt"] and doc["note"] == "keep"
    assert list(doc["items"][1]) == ["id", "name", "mystery", "description", "max_stack", "stackable"]
    assert doc["items"][1]["mystery"] == {"x": True}, "a field Mesh doesn't know"
    assert data.count(b"            \"id\": \"b\",") == 1 and b'\r\n        {\r\n            "id": "pelt"' in data

    project.remove_item("a")  # the first entry and its separator go; the rest stays as it was
    project.save()
    again = (root / ITEMS).read_bytes()
    assert again == data.replace(b'        {"id": "a",  "name": "A", "zeta": 1, "alpha": [1,2]},\r\n', b"")


def test_the_order_of_entries_and_fields_is_the_files_and_nothing_is_sorted(root: Path) -> None:
    text = ('{"items": [{"name": "Zed", "id": "zed", "tags": ["b", "a"], "x-extra": 1}, '
            '{"id": "amy", "name": "Amy", "icon": null}]}\n').encode()
    _write(root, text)
    project = _open(root)
    project.set_item("amy", description="hi")
    project.save()
    assert (root / ITEMS).read_bytes() == (
        b'{"items": [{"name": "Zed", "id": "zed", "tags": ["b", "a"], "x-extra": 1}, '
        b'{"id": "amy", "name": "Amy", "icon": null, "description": "hi"}]}\n')


def test_an_items_file_that_is_missing_is_made_by_the_first_save(root: Path) -> None:
    (root / ITEMS).unlink()
    project = _open(root)
    project.add_item("Wolf Pelt")
    assert project.save() == [ITEMS]
    assert _ids(root) == ["wolf_pelt"]


def test_a_file_changed_outside_in_between_keeps_its_changes_and_is_kept_beside(root: Path) -> None:
    project = _open(root)
    project.set_item("old_key", description="Mine")
    outside = json.loads((root / ITEMS).read_text(encoding="utf-8"))
    outside["items"].append({"id": "from_outside", "name": "From Outside"})
    outside["items"][0]["description"] = "Changed outside"
    outside["items"][2]["tags"] = ["quest", "outside-tag"]  # (the entry changed here too, in another field)
    (root / ITEMS).write_text(json.dumps(outside, indent=2), encoding="utf-8")
    os.utime(root / ITEMS, (1_900_000_000, 1_900_000_000))  # (a time of its own: not the one Studio read)
    written = (root / ITEMS).read_bytes()
    assert project.save() == [ITEMS]
    kept = root / "assets/data/items.json.outside-change.bak"
    assert project.last_save_backups == [kept.relative_to(root).as_posix()] and kept.read_bytes() == written
    now = {e["id"]: e for e in _items(root)}
    assert now["old_key"]["description"] == "Mine", "what was changed here"
    assert now["old_key"]["tags"] == ["quest", "outside-tag"], "what was changed outside, in the same entry"
    assert now["from_outside"]["name"] == "From Outside" and now["healing_potion"]["description"] == "Changed outside"
    assert list(now) == [*STARTER, "from_outside"]


def test_an_items_file_made_outside_after_none_was_read_is_merged_into_and_kept_beside(root: Path) -> None:
    (root / ITEMS).unlink()
    project = _open(root)
    project.add_item("Wolf Pelt")
    _write(root, b'{"items": [{"id": "from_outside", "name": "From Outside"}]}\n')
    written = (root / ITEMS).read_bytes()
    assert project.save() == [ITEMS]
    assert _ids(root) == ["from_outside", "wolf_pelt"]
    assert (root / "assets/data/items.json.outside-change.bak").read_bytes() == written


def test_a_byte_order_mark_stays(root: Path) -> None:
    _write(root, b'\xef\xbb\xbf{"items": [{"id": "a", "name": "A"}]}\n')
    project = _open(root)
    project.add_item("B")
    project.save()
    data = (root / ITEMS).read_bytes()
    assert data.startswith(b"\xef\xbb\xbf{") and data.count(b"\xef\xbb\xbf") == 1 and b'"id": "b"' in data


def test_a_failed_save_puts_back_every_file(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _open(root)
    project.edit_scene(lambda scene: {**scene, "name": "Renamed"})
    project.add_item("Wolf Pelt")
    before = _tree(root)
    kept = (json.dumps(project.all_documents(), sort_keys=True), project.revision, sorted(project.dirty),
            len(project._undo), dict(project._seen_on_disk))
    real, calls = project_save._replace, []

    def failing(src: Path, dst: Path) -> None:
        calls.append(Path(dst).name)
        if Path(dst).name == "items.json":
            raise OSError(28, "injected: no space left", str(dst))
        real(src, dst)

    monkeypatch.setattr(project_save, "_replace", failing)
    with pytest.raises(SaveError) as caught:
        project.save()
    assert calls == ["start.json", "items.json", "start.json"], "the room written, the items failed, the room put back"
    assert caught.value.report["restored"] == [START] and not caught.value.report["recovery_required"]
    assert _tree(root) == before, "the room as it was, and the items file untouched"
    assert (json.dumps(project.all_documents(), sort_keys=True), project.revision, sorted(project.dirty),
            len(project._undo), dict(project._seen_on_disk)) == kept and project.is_dirty
    monkeypatch.undo()
    assert sorted(project.save()) == sorted([START, ITEMS]) and "wolf_pelt" in _ids(root)


def test_saving_several_files_writes_the_room_and_the_items_together(root: Path) -> None:
    project = _open(root)
    project.edit_scene(lambda scene: {**scene, "name": "Renamed"})
    project.add_item("Wolf Pelt")
    assert sorted(project.save()) == sorted([START, ITEMS])
    assert json.loads((root / START).read_text(encoding="utf-8"))["name"] == "Renamed" and "wolf_pelt" in _ids(root)


def test_a_save_refuses_a_file_that_is_in_another_project(root: Path) -> None:
    project = _open(root)
    project.add_item("Wolf Pelt")
    before = _tree(root)
    outsider = SimpleNamespace(root=root, owns=lambda path: Path(path).name != "items.json")
    with pytest.raises(SaveError) as caught:
        project.save(owner=outsider)
    assert caught.value.report["reason"] == "not_this_project" and ITEMS in str(caught.value)
    assert _tree(root) == before


# --- an unreadable or damaged file is never taken for an empty one ------------------------------------------------
BAD = [b'{"items": [', b"", b"\xff\xfe\x00", b"[]", b'{"items": {}}', b'"items"', b'{"items": [{"id": "a"}, {"id": "a"}]}',
       b'{"items": [], "items": []}']


@pytest.mark.parametrize("content", BAD, ids=["cut", "empty", "not-text", "list", "not-a-list", "string", "same-id", "twice"])
def test_a_damaged_items_file_refuses_the_edit_in_plain_words_and_is_never_replaced(root: Path, content: bytes) -> None:
    _write(root, content)
    before = _tree(root)
    result = authoring_session.apply(root, [{"op": "add_item", "name": "Wolf Pelt"}])
    assert result["ok"] is False and result["reason"] == "invalid_change"
    assert "assets/data/items.json can't be used as it is" in result["message"]
    assert "nothing was written" in result["message"] and "Fix or restore that file" in result["message"]
    assert _tree(root) == before
    project = _open(root)
    with pytest.raises(ops.OpError):
        project.add_item("Wolf Pelt")
    assert not project.is_dirty and project.save() == [] and _tree(root) == before


def test_a_file_damaged_after_it_was_read_refuses_the_save_and_is_kept(root: Path) -> None:
    project = _open(root)
    project.add_item("Wolf Pelt")
    _write(root, b'{"items": [ cut here')
    before = _tree(root)
    with pytest.raises(SaveError) as caught:
        project.save()
    assert caught.value.report["reason"] == "data_file_unreadable" and "can't be used as it is" in str(caught.value)
    assert _tree(root) == before and project.is_dirty


def test_a_damaged_items_file_does_not_stop_the_rest_of_the_project(root: Path) -> None:
    _write(root, b"{ broken")
    project = _open(root)
    done = authoring.apply(project, [{"op": "place_prefab", "prefab": "person", "x": 1, "y": 1}])
    assert done["ok"] and project.save() == [START]
    assert (root / ITEMS).read_bytes() == b"{ broken"
    read = authoring_session.read_project(root)
    assert read["ok"] and read["items"] == [] and "data" in read


# --- undo, redo, grouped edits, dry runs, clones ------------------------------------------------------------------
def test_one_undo_step_over_a_room_and_an_item_together(root: Path) -> None:
    project = _open(root)
    names = [e.get("name") for e in ops.entities(project.scene())]
    authoring.apply(project, [{"op": "place_prefab", "prefab": "person", "x": 5, "y": 5},
                              {"op": "add_item", "name": "Wolf Pelt"}])
    assert len(project._undo) == 1 and len(ops.entities(project.scene())) == len(names) + 1
    assert project.undo()
    assert [e.get("name") for e in ops.entities(project.scene())] == names
    assert [e["id"] for e in project.data_document(ITEMS)["items"]] == STARTER and not project.is_dirty
    assert project.redo()
    assert project.data_document(ITEMS)["items"][-1]["id"] == "wolf_pelt" and len(ops.entities(project.scene())) == len(names) + 1
    project.set_item("wolf_pelt", carry=3)  # a step of its own: undone alone
    project.edit_scene(lambda scene: {**scene, "name": "Renamed"})
    assert project.undo() and project.data_document(ITEMS)["items"][-1]["max_stack"] == 3
    assert project.undo() and project.data_document(ITEMS)["items"][-1]["max_stack"] == 99


def test_a_batch_that_fails_part_way_changes_neither_the_room_nor_the_items(root: Path) -> None:
    project = _open(root)
    seen = json.dumps(project.all_documents(), sort_keys=True)
    with pytest.raises(authoring.ChangeError):
        authoring.apply(project, [{"op": "add_item", "name": "Wolf Pelt"}, {"op": "set_item", "item_id": "ghost"}])
    assert json.dumps(project.all_documents(), sort_keys=True) == seen and not project.can_undo()


def test_undoing_past_a_save_is_a_change_to_save_again(root: Path) -> None:
    project = _open(root)
    project.add_item("Wolf Pelt")
    project.save()
    assert "wolf_pelt" in _ids(root)
    project.undo()
    assert project.is_dirty
    assert project.save() == [ITEMS] and "wolf_pelt" not in _ids(root)
    project.redo()
    assert project.save() == [ITEMS] and "wolf_pelt" in _ids(root)


def test_a_dry_run_and_a_clone_never_touch_the_project_or_its_files(root: Path) -> None:
    project = _open(root)
    before_files, docs = _tree(root), json.dumps(project.all_documents(), sort_keys=True)
    before, after = authoring.dry_run(project, [{"op": "add_item", "name": "Wolf Pelt"}])
    assert authoring.summarize(before, after, root) == ["New item: Wolf Pelt"]
    clone = project.clone()
    clone.add_item("Other")
    assert not clone.writes_files and json.dumps(project.all_documents(), sort_keys=True) == docs
    assert _tree(root) == before_files and not project.is_dirty


# --- Mesh Studio's proposals ---------------------------------------------------------------------------------------
class _Studio:
    def __init__(self, project: Project) -> None:
        self.project = project
        self.window = SimpleNamespace(scene_controller=SimpleNamespace(current_scene_path=project.path(project.current)))

    def on_ai_proposal(self, proposal: Any) -> None: ...

    def on_ai_decided(self, proposal: Any) -> None: ...


@pytest.fixture()
def host(root: Path) -> StudioAIHost:
    return StudioAIHost(_Studio(_open(root)))


def _stage(host: StudioAIHost, changes: list[dict[str, Any]], base: dict[str, Any] | None = None) -> Proposal:
    payload: dict[str, Any] = {"changes": changes, "title": "t"}
    if base is not None:
        payload["base_revision_id"] = base["revision_id"]
    staged = host.stage_proposal_payload(payload)
    assert isinstance(staged, Proposal), staged
    return staged


def test_a_proposal_says_what_it_adds_in_plain_lines_and_warns(host: StudioAIHost) -> None:
    staged = _stage(host, [{"op": "add_item", "name": "Wolf Pelt"},
                           {"op": "set_item", "item_id": "old_key", "carry": 2}])
    assert staged.summary == ["New item: Wolf Pelt", "Changed item: Old Key (carry 1 -> 2)"]
    assert not host.project.data[ITEMS]["items"][-1]["id"] == "wolf_pelt", "staging changes nothing"
    assert host.accept(staged)["ok"] and host.project.data[ITEMS]["items"][-1]["id"] == "wolf_pelt"


def test_live_reading_has_the_items_and_the_player(host: StudioAIHost) -> None:
    read = host.read_live_scene()
    assert [e["id"] for e in read["data"][ITEMS]["items"]] == STARTER
    assert [i["id"] for i in read["items"]] == STARTER and read["items"][0]["use"] == "heal"
    assert read["player"] is not None and read["player"] == host.project.player


def test_a_conflict_on_one_item_does_not_stop_a_change_to_another(host: StudioAIHost) -> None:
    project = host.project
    read = host.read_live_scene()
    clash = _stage(host, [{"op": "set_item", "item_id": "old_key", "name": "AI Key"},
                          {"op": "set_item", "item_id": "healing_potion", "carry": 3}], read)
    fine = _stage(host, [{"op": "set_item", "item_id": "healing_potion", "carry": 4}], read)
    project.set_item("old_key", name="Person Key")  # (the person, after the AI read the project)
    refused = host.accept(clash)
    assert refused["ok"] is False and refused["reason"] == "conflict"
    assert [c["path"] for c in refused["conflicts"]] == [f"data/{ITEMS}/items/#old_key/name"]
    assert "item old_key name" in refused["conflicts"][0]["what"]
    held = {e["id"]: e for e in project.data[ITEMS]["items"]}
    assert (held["old_key"]["name"], held["healing_potion"]["max_stack"]) == ("Person Key", 10), "nothing of it applied"
    assert host.accept(fine)["ok"], "the other item, on its own"
    assert {e["id"]: e for e in project.data[ITEMS]["items"]}["healing_potion"]["max_stack"] == 4


def test_two_proposals_both_apply_and_one_that_repeats_a_name_fails_in_plain_words(host: StudioAIHost) -> None:
    read = host.read_live_scene()
    first = _stage(host, [{"op": "add_item", "name": "Wolf Pelt"}], read)
    second = _stage(host, [{"op": "add_item", "name": "Iron Sword", "use": "weapon"}], read)
    again = _stage(host, [{"op": "add_item", "name": "Wolf Pelt"}], read)
    assert host.accept(first)["ok"] and host.accept(second)["ok"]
    failed = host.accept(again)
    assert failed["ok"] is False and "already an item called 'Wolf Pelt'" in failed["message"]
    assert [e["id"] for e in host.project.data[ITEMS]["items"]] == [*STARTER, "wolf_pelt", "iron_sword"]
    assert host.project.undo() and host.project.undo()
    assert [e["id"] for e in host.project.data[ITEMS]["items"]] == STARTER


# --- the other production ways in ----------------------------------------------------------------------------------
def test_mesh_author_apply_adds_an_item_from_the_command_line(root: Path, tmp_path: Path) -> None:
    changes = tmp_path / "changes.json"
    changes.write_text(json.dumps([{"op": "add_item", "name": "Wolf Pelt", "carry": 20}]), encoding="utf-8")
    run = subprocess.run([sys.executable, "-m", "mesh_cli", "author", "apply", str(changes), "--project", str(root)],
                         cwd=REPO, capture_output=True, text=True, timeout=120, env={**os.environ, "PYTHONPATH": str(REPO)})
    assert run.returncode == 0, run.stdout + run.stderr
    assert "New item: Wolf Pelt" in run.stdout and _items(root)[-1]["max_stack"] == 20
    before = _tree(root)
    refused = subprocess.run([sys.executable, "-m", "mesh_cli", "author", "apply", str(changes), "--project", str(root)],
                             cwd=REPO, capture_output=True, text=True, timeout=120, env={**os.environ, "PYTHONPATH": str(REPO)})
    assert refused.returncode != 0 and "already an item called" in refused.stdout + refused.stderr
    assert _tree(root) == before


def test_the_mcp_tool_adds_an_item_and_reads_it_back(root: Path) -> None:
    from engine.mcp_server import tools  # noqa: PLC0415

    done = tools.apply_changes([{"op": "add_item", "name": "Wolf Pelt"}], root=str(root))
    assert done["ok"], done
    read = tools.read_project(root=str(root))
    assert "wolf_pelt" in [i["id"] for i in read["items"]]
    assert {d["op"] for d in authoring.describe()} >= {"add_item", "set_item", "remove_item"}


def test_items_a_pack_brings_are_not_the_games_so_not_listed_and_not_in_the_way(root: Path) -> None:
    pack = root / "packs" / "extras" / "assets" / "data"
    pack.mkdir(parents=True)
    (pack / "items.json").write_text(json.dumps({"items": [{"id": "pack_gem", "name": "Pack Gem"}]}), encoding="utf-8")
    assert "pack_gem" not in [i["id"] for i in authoring_session.read_project(root)["items"]], "the game reads none"
    done = authoring_session.apply(root, [{"op": "add_item", "name": "Pack Gem"}])  # (the name is free)
    assert done["ok"] and done["created"] == {"0": "pack_gem"}, done
    assert authoring_session.apply(root, [{"op": "set_item", "item_id": "pack_gem", "carry": 4}])["ok"]


def test_mesh_validate_warns_about_items_a_scene_names_and_refuses_nothing_new(root: Path) -> None:
    project = _open(root)
    _put(project, _hunter(count=3, item="ghost_pelt"), {**_hunter(count=3, item="old_key"), "id": "h2", "name": "H2"})
    project.save()
    run = subprocess.run([sys.executable, "-m", "mesh_cli", "validate", str(root / START)], cwd=REPO, capture_output=True,
                         text=True, timeout=120, env={**os.environ, "PYTHONPATH": str(REPO)})
    assert run.returncode == 0, run.stdout + run.stderr
    assert "WARN: Start Scene: Hunter's answer names the item 'ghost_pelt', but this project has no such item." in run.stdout
    assert "WARN: Start Scene: H2 asks for Old Key x3, but only 1 can be carried." in run.stdout
    _write(root, b"{ broken")  # (an unreadable items file: validate's own check is unchanged, no new refusal)
    again = subprocess.run([sys.executable, "-m", "mesh_cli", "validate", str(root / START)], cwd=REPO,
                           capture_output=True, text=True, timeout=120, env={**os.environ, "PYTHONPATH": str(REPO)})
    assert again.returncode == 0 and "no such item" not in again.stdout


# --- the game inside Studio uses the items as edited -----------------------------------------------------------------
def test_studios_game_uses_unsaved_items_and_never_another_projects(root: Path, made: Path, tmp_path: Path) -> None:
    from engine import inventory, paths  # noqa: PLC0415
    from engine.studio import Studio  # noqa: PLC0415

    studio: Any = SimpleNamespace(project=_open(root))
    other: Any = SimpleNamespace(project=_open(Path(shutil.copytree(made, tmp_path / "other", copy_function=shutil.copy2))))
    studio.project.add_item("Wolf Pelt")
    other.project.add_item("Other Gem")
    before = (root / ITEMS).read_bytes()
    try:
        Studio._install_items(studio)
        assert inventory.load_item_database().get("wolf_pelt") is not None, "unsaved, and the game sees it"
        assert inventory.load_item_database().get("other_gem") is None
        paths._project_changed()  # (another project is opened)
        Studio._install_items(other)
        assert inventory.load_item_database().get("other_gem") is not None
        assert inventory.load_item_database().get("wolf_pelt") is None, "another project's items never show"
        paths._project_changed()
        assert inventory._ITEM_DB_CACHE is None
    finally:
        paths._project_changed()
    assert (root / ITEMS).read_bytes() == before


# --- set_item writes what it is given and nothing else (review r1, P1) ----------------------------------------------
def _entry(**fields: Any) -> dict[str, Any]:
    return {"id": fields["name"].lower().replace(" ", "_"), "stackable": False, "max_stack": 1, **fields}


SHIELD = _entry(name="Spiked Shield", tags=["equipment"], slot="offhand", effects={"damage": 2, "defense": 3})
DAGGER = _entry(name="Dagger", tags=["equipment", "weapon"], slot="offhand", effects={"damage": 2})
HOLY = _entry(name="Holy Armour", tags=["equipment"], slot="armor", effects={"heal": 5, "defense": 3})
RING = _entry(name="Ring", tags=["equipment"], effects={"max_hp": 5})


def _only(root: Path, *entries: dict[str, Any]) -> None:
    _write(root, json.dumps({"items": list(entries)}, indent=2).encode())


@pytest.mark.parametrize("entry, change, expected", [
    (SHIELD, {"amount": 4}, {**SHIELD, "effects": {"damage": 4, "defense": 3}}),
    (DAGGER, {"amount": 4}, {**DAGGER, "effects": {"damage": 4}}),
    (HOLY, {"amount": 9}, {**HOLY, "effects": {"heal": 9, "defense": 3}}),
    (RING, {"slot": "accessory"}, {**RING, "slot": "accessory"}),
    (SHIELD, {"slot": "hand"}, {**SHIELD, "slot": "hand"}),
], ids=["shield-amount", "dagger-amount", "holy-amount", "ring-slot", "shield-slot"])
def test_set_item_writes_exactly_what_it_is_given(root: Path, entry: dict[str, Any], change: dict[str, Any],
                                                  expected: dict[str, Any]) -> None:
    _only(root, entry)
    done = authoring_session.apply(root, [{"op": "set_item", "item_id": entry["id"], **change}])
    assert done["ok"], done
    assert _items(root) == [expected], "no effect, slot or default defence lost or made up"


def test_only_a_change_of_use_takes_away_what_the_old_use_put_there(root: Path) -> None:
    _only(root, SHIELD)
    project = _open(root)
    project.set_item("spiked_shield", use="worn")  # (a weapon by its damage, made a shield on purpose)
    project.save()
    assert _items(root) == [{**SHIELD, "effects": {"defense": 3}}], "its own defence kept, the attack went"
    project.set_item("spiked_shield", use="heal")
    project.save()
    now = _items(root)[0]
    assert (now["effects"], now["tags"]) == ({"heal": 5}, ["consumable"]) and "slot" not in now, "the old use's own effect went"


SHIPPED = [REPO / "assets" / "data" / "items.json", REPO / "mesh_net" / "expedition" / "items.json"]


@pytest.mark.parametrize("source", SHIPPED, ids=lambda p: p.parent.name)
def test_setting_every_field_of_every_shipped_item_to_its_own_value_changes_nothing(root: Path, source: Path) -> None:
    _write(root, source.read_bytes())
    project = _open(root)
    before = _tree(root)
    listed = authoring.items(project)
    assert listed
    for item in listed:
        given = {"name": item["name"], "use": item["use"], "carry": item["carry"],
                 **{k: item[k] for k in ("amount", "slot", "description", "picture") if item[k] not in (None, "")}}
        for field, value in given.items():
            project.set_item(item["id"], **{field: value})
        project.set_item(item["id"], **given)
    assert not project.is_dirty and not project.can_undo() and project.revision == 0, "no change, no undo step"
    assert project.save() == [] and _tree(root) == before
    # ... and the AI's way in
    done = authoring_session.apply(root, [{"op": "set_item", "item_id": i["id"], "name": i["name"], "carry": i["carry"]}
                                          for i in listed])
    assert done["ok"] and _tree(root) == before


def test_a_bare_item_set_to_what_it_shows_changes_nothing(root: Path) -> None:
    """What a form shows for an item with no name, carry, description or picture written, set as it shows, adds none."""
    _only(root, {"id": "bare"})
    project = _open(root)
    before = _tree(root)
    shown = authoring.items(project)[0]
    assert (shown["name"], shown["carry"], shown["description"], shown["picture"]) == ("bare", 1, "", None)
    for change in ({"name": "bare"}, {"carry": 1}, {"description": ""}, {"picture": None}, {"picture": ""}, {"use": "nothing"}):
        project.set_item("bare", **change)
    assert not project.is_dirty and project.revision == 0 and project.save() == [] and _tree(root) == before


@pytest.mark.parametrize("source", SHIPPED, ids=lambda p: p.parent.name)
def test_changing_one_field_of_a_shipped_item_changes_that_field_only(root: Path, source: Path) -> None:
    (root / "assets" / "sprites").mkdir(parents=True, exist_ok=True)
    (root / "assets" / "sprites" / "new_pic.png").write_bytes(b"png")
    _write(root, source.read_bytes())
    project = _open(root)
    for item in authoring.items(project):
        changes: list[tuple[dict[str, Any], set[str]]] = [
            ({"name": item["name"] + " II"}, {"name"}), ({"description": item["description"] + " More"}, {"description"}),
            ({"carry": item["carry"] + 1}, {"max_stack", "stackable"}), ({"picture": "assets/sprites/new_pic.png"}, {"icon"})]
        if item["amount"] is not None:
            changes.append(({"amount": item["amount"] + 1}, {"effects"}))
        if item["use"] == "worn":
            changes.append(({"slot": "accessory"}, {"slot"}))
        for change, fields in changes:
            before = json.loads(json.dumps(next(e for e in project.data[ITEMS]["items"] if e["id"] == item["id"])))
            project.set_item(item["id"], **change)
            after = next(e for e in project.data[ITEMS]["items"] if e["id"] == item["id"])
            assert {k for k in {*before, *after} if before.get(k) != after.get(k)} <= fields, (item["id"], change)
            if "amount" in change:
                assert {k for k in {*before["effects"], *after["effects"]}
                        if before["effects"].get(k) != after["effects"].get(k)} == {{"heal": "heal", "weapon": "damage", "worn": "defense"}[item["use"]]}


# --- every place that names an item counts as a use (review r1, P2-1) -----------------------------------------------
def _thing(**config: Any) -> dict[str, Any]:
    return {"id": "thing", "name": "Thing", "x": 8, "y": 8, **config}


def _chest(items: Any) -> dict[str, Any]:
    return _thing(behaviour_config={"InventoryHolder": {"items": items}})


PELT = "wolf_pelt"
USED = {
    "reward-chest": _thing(behaviour_config={"RewardChest": {"item_id": PELT}}),
    "chest-text": _chest([PELT]), "chest-object": _chest([{"id": PELT, "amount": 2}]),
    "chest-amounts": _chest({PELT: 2}), "chest-pair": _chest([[PELT, 2]]), "chest-item": _chest([{"item": PELT}]),
    "chest-item-id": _chest([{"item_id": PELT}]), "chest-one-text": _chest(PELT),
    "pickup-item-id": _thing(behaviour_config={"PickupCollectible": {"item_id": PELT}}),
    "pickup-item": _thing(behaviour_config={"PickupCollectible": {"item": PELT}}),
    "loot": _thing(behaviour_config={"DropTable": {"drops": [{"item_id": PELT}]}}),
    "stock": _thing(behaviour_config={"Vendor": {"stock": [{"item_id": PELT, "price": 1}]}}),
    "sells-only": _thing(behaviour_config={"Vendor": {"sell_whitelist": [PELT]}}),
    "never-buys": _thing(behaviour_config={"Vendor": {"sell_blacklist": [PELT]}}),
    "in-the-list-params": _thing(behaviours=[{"type": "DropTable", "params": {"drops": [{"item_id": PELT}]}}]),
    "in-the-list-beside-type": _thing(behaviours=[{"type": "Vendor", "stock": [{"item_id": PELT}]}]),
    "own-field": _thing(behaviours=["RewardChest"], item_id=PELT),
}


@pytest.mark.parametrize("entity", USED.values(), ids=USED.keys())
def test_removing_an_item_any_setting_names_is_refused_with_the_place(root: Path, entity: dict[str, Any]) -> None:
    project = _open(root)
    project.add_item("Wolf Pelt")
    project.add_item("Spare")
    _put(project, entity)
    before = json.dumps(project.all_documents(), sort_keys=True)
    with pytest.raises(ops.OpError) as caught:
        project.remove_item(PELT)
    assert "still used in: Start: Thing" in str(caught.value) and "It wasn't removed" in str(caught.value)
    assert json.dumps(project.all_documents(), sort_keys=True) == before
    project.remove_item("spare")  # (what nothing names goes)
    assert [e["id"] for e in project.data[ITEMS]["items"]][-1] == PELT


@pytest.mark.parametrize("field", ["give_item", "take_item", "require_items"])
def test_removing_an_item_a_conversation_gives_or_asks_for_is_refused(root: Path, field: str) -> None:
    project = _open(root)
    project.add_item("Wolf Pelt")
    _put(project, _hunter(field=field))
    with pytest.raises(ops.OpError, match="still used in: Start: Hunter's answer"):
        project.remove_item(PELT)


def test_templates_the_shared_player_and_a_packs_templates_are_uses_too(root: Path) -> None:
    def template(name: str, **config: Any) -> dict[str, Any]:
        return {"id": name, "display_name": name.title(), "entity": {"name": name, "behaviour_config": config}}

    (root / "assets" / "prefabs.json").write_text(json.dumps([
        template("player", InventoryHolder={"items": ["player_gem"]}),
        template("treasure", RewardChest={"item_id": "chest_gem"}), template("ghosty", PickupCollectible={"item": "ghost"})]),
        encoding="utf-8")
    pack = root / "packs" / "extras" / "data"
    pack.mkdir(parents=True)
    (pack / "prefabs.json").write_text(json.dumps([template("packchest", PickupCollectible={"item": "pack_gem"})]), encoding="utf-8")
    project = _open(root)
    assert project.player is not None
    for gem in ("Player Gem", "Chest Gem", "Pack Gem"):
        project.add_item(gem)
    _put(project, {"id": "c1", "name": "C1", "x": 1, "y": 1, "prefab_id": "treasure"})  # (an object made from a template)
    for ref, place in (("player_gem", "The player: player's chest"), ("chest_gem", "Templates: Treasure (a treasure chest)"),
                       ("pack_gem", "Templates: Packchest (a pickup)")):
        with pytest.raises(ops.OpError) as caught:
            project.remove_item(ref)
        assert place in str(caught.value), caught.value
    assert project.item_warnings() == ["Templates: Ghosty (a pickup) names the item 'ghost', but this project has no such item."]
    assert project.item_warnings(["start"]) == project.item_warnings()


def test_a_new_behaviour_with_an_item_setting_is_not_forgotten() -> None:
    """Every setting of a built-in behaviour whose name or description speaks of items is in ``ITEM_SETTINGS`` (or here,
    with the reason it names no item). A behaviour made later with an item setting fails this until it is listed."""
    from engine import behaviours  # noqa: PLC0415
    from engine.behaviours import registry  # noqa: PLC0415

    behaviours.load_builtin_behaviours()
    not_ids = {("PickupCollectible", "item_amount"), ("InventoryHolder", "consume_on_transfer"),
               ("RewardChest", "unlock_event"), ("RewardChest", "gold"), ("Vendor", "sell_rate"), ("Vendor", "sell_enabled"),
               ("Vendor", "restock"), ("GrantExperience", "target_tag"), ("DropTable", "coins")}  # (a count, a flag, an event, a tag: no item id)
    looks_like = {(b, k) for b, params in registry.BEHAVIOUR_PARAM_DEFS.items() for k, p in params.items()
                  if re.search(r"item|drop|stock|sell|loot|reward|weapon|inventory", f"{k} {p.description}", re.I)}
    listed = {(b, row[0]) for b, rows in ops.ITEM_SETTINGS.items() for row in rows}
    assert not (looks_like - not_ids - listed), f"list these in ITEM_SETTINGS: {sorted(looks_like - not_ids - listed)}"
    real = {(b, k) for b, params in registry.BEHAVIOUR_PARAM_DEFS.items() for k in params}
    assert listed - real - {("PickupCollectible", "item"), ("Dialogue", "dialogue")} == set(), "a setting that isn't one"


# --- an odd but legal items file (review r1, P2-2) --------------------------------------------------------------------
ODD_FILE = (b'{"items": [null, 7, {"id": ["x"], "name": "List id"}, {"id": "tagless", "name": "Tagless", "tags": null, '
            b'"max_stack": null}, {"id": "five", "name": "Five", "tags": 5}, {"id": "word", "name": "Word", '
            b'"tags": "quest"}, {"id": "ok", "name": "Ok"}]}\n')


def test_an_odd_but_legal_items_file_never_ends_studio_a_save_or_an_undo(root: Path) -> None:
    from engine.studio import Studio  # noqa: PLC0415

    _write(root, ODD_FILE)
    read = authoring_session.read_project(root)
    assert read["ok"] and {"tagless", "five", "word", "ok"} <= {i["id"] for i in read["items"]}, "the project reads"
    project = _open(root)
    project.add_item("New One")
    project.set_item("ok", description="fine")
    Studio._install_items(SimpleNamespace(project=project))  # (a field that isn't a list: the game reads the file, as it is)
    for ref in ("tagless", "five", "word"):
        before = json.dumps(project.data[ITEMS], sort_keys=True)
        with pytest.raises(ops.OpError, match="can't be changed here without losing what is there"):
            project.set_item(ref, use="weapon")
        assert json.dumps(project.data[ITEMS], sort_keys=True) == before, "kept as it is"
    assert project.save() == [ITEMS]
    data = (root / ITEMS).read_bytes()
    for kept in (b'null, 7, {"id": ["x"], "name": "List id"}', b'"tags": null, "max_stack": null}',
                 b'{"id": "five", "name": "Five", "tags": 5}', b'"tags": "quest"}'):
        assert kept in data, kept
    assert project.undo() and project.undo() and project.redo()
    assert project.save() == [ITEMS]
    assert json.loads((root / ITEMS).read_text(encoding="utf-8"))["items"][2]["id"] == ["x"]


# --- what something else puts on the file (review r1, P2-3) -------------------------------------------------------------
def _outside_adds(root: Path, entry: dict[str, Any]) -> None:
    doc = json.loads((root / ITEMS).read_text(encoding="utf-8"))
    doc["items"].append(entry)
    (root / ITEMS).write_text(json.dumps(doc, indent=2), encoding="utf-8")
    os.utime(root / ITEMS, (1_900_000_000, 1_900_000_000))  # (a time of its own: not the one Studio read)


def test_an_item_added_outside_is_known_after_the_save_that_merged_it_and_never_written_over(root: Path) -> None:
    project = _open(root)
    project.set_item("old_key", description="Mine")
    _outside_adds(root, {"id": "from_outside", "name": "From Outside", "description": "theirs"})
    project.save()
    assert "from_outside" in _ids(root)
    before = _tree(root)
    with pytest.raises(ops.OpError, match="already an item called 'From Outside'"):
        project.add_item("From Outside")
    assert _tree(root) == before and not project.is_dirty, "nothing was overwritten, nothing changed"
    assert project.undo()  # (past the save: what Studio made is undone; what was never its own stays)
    assert project.save() == [ITEMS] and "from_outside" in _ids(root)
    assert {e["id"]: e for e in _items(root)}["from_outside"]["description"] == "theirs"


def test_adding_an_item_whose_id_appeared_on_the_file_meanwhile_is_refused_naming_it(root: Path) -> None:
    project = _open(root)
    project.item_warnings()  # (the items are read now)
    _outside_adds(root, {"id": "wolf_pelt", "name": "Their Pelt"})
    before = _tree(root)
    with pytest.raises(ops.OpError, match=r"already has an item with the id 'wolf_pelt' \('Their Pelt'\)"):
        project.add_item("Wolf Pelt")
    assert _tree(root) == before and not project.is_dirty


def test_a_save_never_writes_a_new_item_over_one_that_appeared_on_the_file_after_it_was_made(root: Path) -> None:
    project = _open(root)
    project.add_item("Wolf Pelt")
    _outside_adds(root, {"id": "wolf_pelt", "name": "Their Pelt", "description": "theirs"})
    before = _tree(root)
    with pytest.raises(SaveError) as caught:
        project.save()
    assert caught.value.report["reason"] == "data_entry_clash" and "'wolf_pelt'" in str(caught.value)
    assert _tree(root) == before and project.is_dirty, "the file as it is, the edit kept"


# --- smaller things (review r1, P3) --------------------------------------------------------------------------------
def test_reading_the_project_says_why_there_are_no_items_when_the_file_cannot_be_read(root: Path) -> None:
    assert "items_error" not in authoring_session.read_project(root)
    _write(root, b"{ broken")
    read = authoring_session.read_project(root)
    assert read["items"] == [] and "can't be used as it is" in read["items_error"] and "nothing was written" in read["items_error"]


@pytest.mark.parametrize("file", [None, b'{"items": [{"name": "no id"}]}'], ids=["no-items-yet", "an-entry-without-an-id"])
def test_two_proposals_for_different_new_items_do_not_clash(root: Path, file: bytes | None) -> None:
    if file is None:
        (root / ITEMS).unlink()
    else:
        _write(root, file)
    host = StudioAIHost(_Studio(_open(root)))
    read = host.read_live_scene()
    first = _stage(host, [{"op": "add_item", "name": "Wolf Pelt"}], read)
    second = _stage(host, [{"op": "add_item", "name": "Iron Sword", "use": "weapon"}], read)
    assert host.accept(first)["ok"]
    assert host.accept(second)["ok"], "a different item is not the same place"
    assert [e.get("id") for e in host.project.data[ITEMS]["items"]][-2:] == ["wolf_pelt", "iron_sword"]


def test_undo_to_before_the_items_were_read_comes_back_to_them_as_they_were_read(root: Path) -> None:
    project = _open(root)
    project.edit_scene(lambda scene: {**scene, "name": "Renamed"})  # (an edit before anything read the items)
    project.add_item("Wolf Pelt")
    project.save()
    assert project.undo() and project.undo()
    assert [e["id"] for e in project.data[ITEMS]["items"]] == STARTER, "as first read, not as the file is now"
    assert project.is_dirty and project.save() and "wolf_pelt" not in _ids(root)


def test_a_field_an_edit_takes_away_goes_and_what_was_added_outside_meanwhile_stays(root: Path) -> None:
    _only(root, SHIELD)
    project = _open(root)
    project.set_item("spiked_shield", use="heal")  # (no longer worn: its slot goes)
    outside = json.loads((root / ITEMS).read_text(encoding="utf-8"))
    outside["items"][0]["note"] = "added outside"
    (root / ITEMS).write_text(json.dumps(outside, indent=2), encoding="utf-8")
    os.utime(root / ITEMS, (1_900_000_000, 1_900_000_000))
    project.save()
    now = _items(root)[0]
    assert "slot" not in now and now["note"] == "added outside" and now["effects"] == {"defense": 3, "heal": 5}


def test_a_file_indented_with_tabs_gets_a_new_entry_indented_with_tabs(root: Path) -> None:
    _write(root, b'{\n\t"items": [\n\t\t{\n\t\t\t"id": "a",\n\t\t\t"name": "A"\n\t\t}\n\t]\n}\n')
    project = _open(root)
    project.add_item("B")
    project.save()
    data = (root / ITEMS).read_bytes()
    assert b'\t\t},\n\t\t{\n\t\t\t"id": "b",\n\t\t\t"name": "B",\n' in data and b"  " not in data


def test_a_clone_made_at_another_revision_takes_the_documents_it_is_given_items_included(root: Path) -> None:
    project = _open(root)
    project.item_warnings()
    earlier = json.loads(json.dumps(project.all_documents()))
    project.add_item("Wolf Pelt")
    clone = project.clone()
    clone.load_documents(earlier)
    assert [e["id"] for e in clone.data[ITEMS]["items"]] == STARTER and clone.data_document(ITEMS) == earlier["data"][ITEMS]
    clone.load_documents(project.all_documents())
    assert [e["id"] for e in clone.data[ITEMS]["items"]][-1] == "wolf_pelt"


# --- one file full of odd entries, run through every place that keeps an id or a field (review r2, P2-1) ---------------
EVERYTHING_ODD = (
    b'{"items": [null, 7, "text", [], {}, {"id": null}, {"id": 5, "name": "Number id"}, {"id": ["x"], "name": ["List", "name"]}, '
    b'{"id": {"a": 1}, "tags": 5}, {"id": "", "name": "Empty id"}, {"id": "tagless", "name": "Tagless", "tags": null, '
    b'"max_stack": null}, {"id": "nulls", "name": null, "effects": null, "slot": null, "stackable": 1, "icon": 5, '
    b'"description": {"a": 1}}, {"id": "word", "name": "Word", "tags": "quest", "effects": [1]}, '
    b'{"id": "ok", "name": "Ok"}], "note": "keep"}\n')


def test_one_file_full_of_odd_entries_goes_through_every_place_that_keeps_an_id_or_a_field(root: Path) -> None:
    from engine.studio import Studio  # noqa: PLC0415

    _write(root, EVERYTHING_ODD)
    read = authoring_session.read_project(root)  # (the AI's reading)
    assert read["ok"] and "ok" in [i["id"] for i in read["items"]]
    project = _open(root)
    host = StudioAIHost(_Studio(project))
    live = host.read_live_scene()
    staged = _stage(host, [{"op": "add_item", "name": "Wolf Pelt"}, {"op": "set_item", "item_id": "ok", "carry": 3}], live)
    assert staged.summary[:1] == ["New item: Wolf Pelt"]
    assert host.accept(staged)["ok"]
    project.add_item("Second")
    project.item_warnings()
    _put(project, _hunter(item="ok"))
    with pytest.raises(ops.OpError, match="still used in"):
        project.remove_item("ok")
    project.remove_item("second")
    Studio._install_items(SimpleNamespace(project=project))
    clone = project.clone()
    clone.set_item("ok", description="in the clone")
    authoring.dry_run(project, [{"op": "set_item", "item_id": "ok", "name": "Okay"}])
    assert project.save() == [START, ITEMS]
    _outside_adds(root, {"id": "from_outside", "name": "From Outside"})  # (and something else, meanwhile)
    project.set_item("ok", description="saved again")
    assert project.save() == [ITEMS], "the merge of an outside addition: no error, files written"
    assert project.undo() and project.save() and project.redo() and project.save()
    data = (root / ITEMS).read_bytes()  # (the outside addition was written by the test, in its own layout)
    assert json.loads(data)["items"][:13] == json.loads(EVERYTHING_ODD)["items"][:13], "every odd entry as it was"
    ids = [e.get("id") for e in json.loads(data)["items"] if isinstance(e, dict)]
    assert "from_outside" in ids and "wolf_pelt" in ids and json.loads(data)["note"] == "keep"


# --- a change of use, from each use to each other: what stays and what goes (review r2, P2-2) -------------------------
_FROM = {  # (an item of each use, with a tag and an effect of its own that no use owns)
    "nothing": {"tags": ["custom"], "effects": {"speed": 4}},
    "heal": {"tags": ["consumable", "custom"], "effects": {"heal": 1, "speed": 4}},
    "weapon": {"tags": ["equipment", "weapon", "custom"], "effects": {"damage": 2, "speed": 4}, "slot": "hand"},
    "worn": {"tags": ["equipment", "custom"], "effects": {"defense": 3, "speed": 4}, "slot": "armor"},
}
_NEW = {"nothing": ({}, []), "heal": ({"heal": 5}, ["consumable"]), "weapon": ({"damage": 5}, ["equipment", "weapon"]),
        "worn": ({"defense": 2}, ["equipment"])}  # (the effect a use starts with, the tags it sets)
# the slot after the change with none given: worn keeps its own (else armor); every other use has none
_SLOT = {("nothing", "worn"): "armor", ("heal", "worn"): "armor", ("weapon", "worn"): "hand"}


@pytest.mark.parametrize("was, now", [(a, b) for a in _FROM for b in _FROM if a != b], ids=lambda v: v)
def test_a_change_of_use_takes_away_the_old_uses_own_and_keeps_the_rest(root: Path, was: str, now: str) -> None:
    entry = {"id": "t", "name": "T", "stackable": False, "max_stack": 1, **_FROM[was]}
    _only(root, entry)
    project = _open(root)
    assert authoring.items(project)[0]["use"] == was
    project.set_item("t", use=now)
    after = project.data[ITEMS]["items"][0]
    new_effect, new_tags = _NEW[now]
    old_effect = {k: v for k, v in entry["effects"].items() if k not in ("heal", "damage", "defense")}
    assert after["effects"] == {**old_effect, **new_effect}, "the old use's own effect went, the new one's default came"
    assert after["tags"] == ["custom", *new_tags], "a tag of the person's stays, the use's own are replaced"
    assert after.get("slot") == _SLOT.get((was, now)), "worn keeps its own slot (else armor); every other use has none"
    assert {k: v for k, v in after.items() if k not in ("effects", "tags", "slot")} == {
        k: v for k, v in entry.items() if k not in ("effects", "tags", "slot")}


@pytest.mark.parametrize("was, now, given", [("worn", "weapon", "hand"), ("nothing", "worn", "ring"), ("weapon", "worn", "back")])
def test_a_slot_given_with_the_change_of_use_is_the_one_written(root: Path, was: str, now: str, given: str) -> None:
    _only(root, {"id": "t", "name": "T", "stackable": False, "max_stack": 1, **_FROM[was]})
    project = _open(root)
    project.set_item("t", use=now, slot=given)
    assert project.data[ITEMS]["items"][0]["slot"] == given
    assert [i["slot"] for i in authoring.items(project)] == [given], "a weapon's slot is shown too"
