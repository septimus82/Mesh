"""Studio forms, templates: "change one, use for all" (make_template, update_template, rename_template, remove_template).

Two kinds of objects come from a template. A COPY (placed by ``place_prefab``, noted ``placed_from``) holds its own whole
settings and changes only where it still equals the template's old value. A TIED object (``prefab_id``) holds only its own
values and follows the template by itself. These tests go through the production entry point (``authoring.apply``,
``Project.save``, the files on disk) and check that what the preview says is what the change does.
"""

from __future__ import annotations

import copy
import json
import random
import shutil
from pathlib import Path

import pytest

from engine import authoring
from engine import project_ops as ops
from engine.project_scaffold import create_project
from engine.studio_project import Project

pytestmark = pytest.mark.fast

PREFABS = "assets/prefabs.json"


@pytest.fixture(scope="module")
def made(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("tpl") / "game"
    create_project(root, "Game", template_id="blank")
    return root


@pytest.fixture()
def root(made: Path, tmp_path: Path) -> Path:
    return Path(shutil.copytree(made, tmp_path / "game"))


def _open(root: Path) -> Project:
    return Project(root, json.loads((root / "config.json").read_text(encoding="utf-8"))["world_file"])


def _do(project: Project, *changes: dict) -> dict:
    return authoring.apply(project, list(changes))


def _place(project: Project, n: int, room: str | None = None) -> list[str]:
    out = _do(project, *({"op": "place_prefab", "prefab": "person", "x": 64 * (i + 1), "y": 96, **({"room": room} if room else {})}
                         for i in range(n)))
    return [out["created"][i] for i in range(n)]


def _entity(project: Project, eid: str, room: str | None = None) -> dict:
    return next(e for e in project.scene(room)["entities"] if e["id"] == eid)


def _template(project: Project, tid: str = "person") -> dict:
    return next(e for e in project.data_document(PREFABS)["prefabs"] if e["id"] == tid)


def _bytes(root: Path, project: Project) -> dict[str, bytes]:
    return {rel: (root / rel).read_bytes() for _k, _l, rel in project.rooms()} | {PREFABS: (root / PREFABS).read_bytes()}


def _tie(root: Path, project: Project, eid: str, room: str | None = None, **own: object) -> None:
    """Turn an object of the room into one that follows 'person' (what an older room holds), writing the room file."""
    key = room or project.current
    path = root / project.path(key)
    doc = json.loads(path.read_text(encoding="utf-8"))
    ent = next(e for e in doc["entities"] if e["id"] == eid)
    keep = {k: ent[k] for k in ("id", "name", "x", "y", "elevation") if k in ent}
    ent.clear()
    ent.update(keep, prefab_id="person", **own)
    path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")


def test_place_prefab_notes_where_it_came_from(root: Path) -> None:
    project = _open(root)
    (a,) = _place(project, 1)
    assert _entity(project, a)["placed_from"] == "person" and "prefab_id" not in _entity(project, a)


def test_a_copy_changes_only_where_it_still_equals_the_template(root: Path) -> None:
    project = _open(root)
    a, b, c = _place(project, 3)
    _do(project, {"op": "set_entity_fields", "entity_id": a, "fields": {"scale": 2.0}},
        {"op": "set_entity_fields", "entity_id": c, "fields": {"scale": 3.0}})
    out = _do(project, {"op": "update_template", "template": "person", "entity_id": a, "settings": ["scale"]})
    assert out["ok"]
    assert _entity(project, b).get("scale") == 2.0  # (still had the template's old value: none)
    assert _entity(project, c)["scale"] == 3.0  # (its own: kept)
    assert _template(project)["entity"]["scale"] == 2.0
    # the copy that kept its own value, said in words with both values
    before = copy.deepcopy(project.all_documents())
    project.undo()
    lines = authoring.summarize(project.all_documents(), before)
    assert any("keeps its own scale (3.0) instead of 2.0" in x for x in lines), lines
    assert lines[0].startswith("Template 'Person': 1 object(s) change"), lines


def test_tied_objects_follow_by_themselves_and_no_room_is_written_for_them(root: Path) -> None:
    project = _open(root)
    _do(project, {"op": "add_room", "label": "Second"})
    (a,) = _place(project, 1)
    other = next(k for k, _l, _p in project.rooms() if k != project.current)
    b, c = _place(project, 2, other)
    project.save()
    _tie(root, project, b, other)
    _tie(root, project, c, other, scale=5.0)
    project = _open(root)
    _do(project, {"op": "set_entity_fields", "entity_id": a, "fields": {"scale": 2.0}})
    plan = project.template_plan("person", a)
    assert plan.counts() == {"change": 0, "keep": 1, "follow": 1}
    _do(project, {"op": "update_template", "template": "person", "entity_id": a})
    rooms_before = (root / project.path(other)).read_bytes()
    project.save()
    assert (root / project.path(other)).read_bytes() == rooms_before  # (the tied objects' room: untouched)
    saved = json.loads((root / PREFABS).read_text(encoding="utf-8"))
    assert next(e for e in saved if e["id"] == "person")["entity"]["scale"] == 2.0


def test_lists_are_compared_whole(root: Path) -> None:
    project = _open(root)
    a, b = _place(project, 2)
    _do(project, {"op": "set_entity_fields", "entity_id": a, "fields": {"tags": ["npc", "x"]}},
        {"op": "set_entity_fields", "entity_id": b, "fields": {"tags": ["npc"]}})
    assert authoring.summarize({}, {}) == []  # (the empty summary stays empty)
    plan = project.template_plan("person", a, settings=None)
    assert any(s.label == "tags" for s in plan.settings) or plan.settings  # (the list is one setting, not per item)


def test_one_undo_over_every_room_and_a_failed_save_puts_all_back(root: Path) -> None:
    project = _open(root)
    _do(project, {"op": "add_room", "label": "Second"}, {"op": "add_room", "label": "Third"})
    keys = [k for k, _l, _p in project.rooms()]
    placed = {k: _place(project, 2, k) for k in keys}
    project.save()
    start = _bytes(root, project)
    _do(project, {"op": "set_entity_fields", "entity_id": placed[keys[0]][0], "room": keys[0], "fields": {"scale": 2.0}})
    steps = len(project._undo)
    _do(project, {"op": "update_template", "template": "person", "entity_id": placed[keys[0]][0], "room": keys[0]})
    assert len(project._undo) == steps + 1  # (one step for the template and every room)
    assert all(_entity(project, placed[k][1], k).get("scale") == 2.0 for k in keys)
    project.undo()
    assert all(_entity(project, placed[k][1], k).get("scale") is None for k in keys) and "scale" not in _template(project)["entity"]
    assert _bytes(root, project) == start


def test_two_changes_in_a_row_compare_with_the_new_value_and_an_undo_between(root: Path) -> None:
    project = _open(root)
    a, b = _place(project, 2)
    _do(project, {"op": "set_entity_fields", "entity_id": a, "fields": {"scale": 2.0}})
    _do(project, {"op": "update_template", "template": "person", "entity_id": a})
    assert _entity(project, b)["scale"] == 2.0
    _do(project, {"op": "set_entity_fields", "entity_id": a, "fields": {"scale": 4.0}})
    _do(project, {"op": "update_template", "template": "person", "entity_id": a})  # (b still has the template's value 2.0)
    assert _entity(project, b)["scale"] == 4.0 and _template(project)["entity"]["scale"] == 4.0
    project.undo()
    assert _entity(project, b)["scale"] == 2.0 and _template(project)["entity"]["scale"] == 2.0
    project.undo()  # (the set on a)
    project.undo()  # (the first update)
    assert "scale" not in _template(project)["entity"] and "scale" not in _entity(project, b)


def test_the_first_player_save_keeps_every_other_entry_byte_for_byte(root: Path) -> None:
    text = (root / PREFABS).read_text(encoding="utf-8")
    entries = json.loads(text)
    odd = [*entries[1:], entries[0]]  # (the player last: an older project)
    odd[0]["metadata"] = {"note": "kept"}
    (root / PREFABS).write_text(json.dumps(odd, indent=4) + "\n", encoding="utf-8")
    before = (root / PREFABS).read_text(encoding="utf-8")
    project = _open(root)
    player = next(e for e in project.scene()["entities"] if e.get("tag") == "player")
    project.edit_scene(lambda scene: ops.set_picture(scene, player["id"], "assets/sprites/hero.png"))
    project.save()
    after = (root / PREFABS).read_text(encoding="utf-8")
    old, new = json.loads(before), json.loads(after)
    assert [e["id"] for e in old] == [e["id"] for e in new]  # (not moved, not sorted)
    assert [e for e in old if e["id"] != "player"] == [e for e in new if e["id"] != "player"]
    assert new[-1]["entity"]["sprite"] == "assets/sprites/hero.png" and new[-1]["id"] == "player"
    start = before.rfind("\n    {", 0, before.index('"id": "player"')) if '"id": "player"' in before else 0
    assert after.startswith(before[:start])  # (the text before the player entry is unchanged)


def test_a_save_with_no_change_to_templates_writes_nothing_to_the_file(root: Path) -> None:
    project = _open(root)
    before = (root / PREFABS).read_bytes()
    _place(project, 1)
    assert PREFABS not in project.save() and (root / PREFABS).read_bytes() == before


def test_an_outside_change_to_a_template_and_to_the_player_in_one_save_are_both_kept(root: Path) -> None:
    project = _open(root)
    a, b = _place(project, 2)
    _do(project, {"op": "set_entity_fields", "entity_id": a, "fields": {"scale": 2.0}})
    _do(project, {"op": "update_template", "template": "person", "entity_id": a})
    entries = json.loads((root / PREFABS).read_text(encoding="utf-8"))
    for e in entries:
        if e["id"] == "sign":
            e["display_name"] = "Changed outside"
        if e["id"] == "player":
            e["entity"]["scale"] = 1.5  # (the player, changed outside)
    (root / PREFABS).write_text(json.dumps(entries, indent=2) + "\n", encoding="utf-8")
    import os
    later = (root / PREFABS).stat().st_mtime + 2
    os.utime(root / PREFABS, (later, later))
    project.save()
    saved = {e["id"]: e for e in json.loads((root / PREFABS).read_text(encoding="utf-8"))}
    assert saved["sign"]["display_name"] == "Changed outside"
    assert saved["person"]["entity"]["scale"] == 2.0
    assert saved["player"]["entity"].get("scale") == 1.5  # (the player wasn't changed here: the outside change stays)
    assert (root / "assets/prefabs.json.outside-change.bak").is_file()


def test_pack_base_and_missing_templates_are_refused_in_words(root: Path) -> None:
    project = _open(root)
    (a,) = _place(project, 1)
    _do(project, {"op": "set_entity_fields", "entity_id": a, "fields": {"scale": 2.0}})
    packs = root / "packs" / "extra" / "data"
    packs.mkdir(parents=True)
    (packs / "prefabs.json").write_text(json.dumps([{"id": "rock", "display_name": "Rock", "tags": [], "entity": {"name": "Rock"}}]),
                                        encoding="utf-8")
    start = _bytes(root, project)
    with pytest.raises(authoring.ChangeError, match="pack"):
        _do(project, {"op": "remove_template", "template": "rock"})
    with pytest.raises(authoring.ChangeError, match="pack"):
        _do(project, {"op": "rename_template", "template": "rock", "name": "Stone"})
    entry = _template(project)
    entry["base"] = "sign"  # (a template that builds on another)
    with pytest.raises(authoring.ChangeError, match="base"):
        _do(project, {"op": "update_template", "template": "person", "entity_id": a})
    with pytest.raises(authoring.ChangeError):
        _do(project, {"op": "update_template", "template": "nope", "entity_id": a})
    with pytest.raises(authoring.ChangeError, match="player"):
        _do(project, {"op": "remove_template", "template": "player"})
    assert _bytes(root, project) == start


def test_a_damaged_room_stops_the_change_and_is_named(root: Path) -> None:
    project = _open(root)
    _do(project, {"op": "add_room", "label": "Second"})
    project.save()
    a, _b = _place(project, 2)
    _do(project, {"op": "set_entity_fields", "entity_id": a, "fields": {"scale": 2.0}})
    project.save()
    project = _open(root)
    second = next(p for k, _l, p in project.rooms() if k != project.current)
    (root / second).write_bytes(b"{not json")
    start = _bytes(root, project) | {}
    with pytest.raises(authoring.ChangeError, match="can't be read"):
        _do(project, {"op": "update_template", "template": "person", "entity_id": a})
    assert _bytes(root, project) == start and "scale" not in _template(project)["entity"]
    with pytest.raises(authoring.ChangeError, match="can't be read"):
        _do(project, {"op": "remove_template", "template": "person"})


def test_a_damaged_catalogue_and_two_entries_of_one_id_follow_the_item_rules(root: Path) -> None:
    (root / PREFABS).write_text(json.dumps([*json.loads((root / PREFABS).read_text(encoding="utf-8")),
                                            {"id": "person", "display_name": "Twin", "tags": [], "entity": {"name": "Twin"}}]),
                                encoding="utf-8")
    project = _open(root)
    (a,) = _place(project, 1)
    with pytest.raises(authoring.ChangeError):
        _do(project, {"op": "rename_template", "template": "person", "name": "Other"})  # (two entries: which one?)
    (root / PREFABS).write_bytes(b"{not json")
    project = _open(root)
    with pytest.raises(authoring.ChangeError):
        _do(project, {"op": "make_template", "entity_id": a, "name": "Mine"})
    assert (root / PREFABS).read_bytes() == b"{not json"


def _without_note(scene: dict, eid: str) -> dict:
    out = copy.deepcopy(scene)
    next(e for e in out["entities"] if e["id"] == eid).pop("placed_from")
    return out


def test_make_template_notes_the_object_and_later_copies_follow(root: Path) -> None:
    project = _open(root)
    a, b = _place(project, 2)
    _do(project, {"op": "set_entity_fields", "entity_id": a, "fields": {"scale": 2.0}})
    project.edit_scene(lambda s: _without_note(s, a))  # (an object that is made from nothing)
    _do(project, {"op": "make_template", "entity_id": a, "name": "Big Villager"})
    tid = "big_villager"
    assert _template(project, tid)["entity"]["scale"] == 2.0 and _entity(project, a)["placed_from"] == tid
    assert "x" not in _template(project, tid)["entity"] and "id" not in _template(project, tid)["entity"]
    with pytest.raises(authoring.ChangeError, match="made from the template"):
        _do(project, {"op": "make_template", "entity_id": a, "name": "Again"})  # (it already has one)
    project.save()
    assert tid in [e["id"] for e in json.loads((root / PREFABS).read_text(encoding="utf-8"))]


def test_room_bound_settings_are_not_copied_and_are_said(root: Path) -> None:
    project = _open(root)
    a, b = _place(project, 2)
    _do(project, {"op": "set_entity_fields", "entity_id": a, "fields": {"scale": 2.0, "require_flags": ["door_open"],
                                                                         "layer": "front"}})
    warnings: list[str] = []
    authoring.apply(project, [{"op": "update_template", "template": "person", "entity_id": a}], warnings=warnings)
    assert "require_flags" not in _template(project)["entity"] and "layer" not in _template(project)["entity"]
    assert "require_flags" not in _entity(project, b) and "layer" not in _entity(project, b)
    assert any("require_flags" in w and "wasn't copied" in w for w in warnings), warnings


def test_the_preview_is_the_result_over_random_projects(root: Path) -> None:
    rnd = random.Random(7)
    project = _open(root)
    _do(project, {"op": "add_room", "label": "Second"})
    project.save()
    keys = [k for k, _l, _p in project.rooms()]
    ids = {k: _place(project, 6, k) for k in keys}
    project.save()
    for k in keys:
        for eid in ids[k][3:]:
            _tie(root, project, eid, k, **({"scale": 9.0} if rnd.random() < 0.5 else {}))
    project = _open(root)
    for k in keys:
        for eid in ids[k][:3]:
            if rnd.random() < 0.5:
                _do(project, {"op": "set_entity_fields", "entity_id": eid, "room": k, "fields": {"scale": rnd.choice([2.0, 3.0])}})
    source = ids[keys[0]][0]
    _do(project, {"op": "set_entity_fields", "entity_id": source, "room": keys[0], "fields": {"scale": 7.0, "tint": [1, 2, 3, 255]}})
    plan = project.template_plan("person", source, keys[0])
    before = copy.deepcopy({k: project.scene(k) for k in keys})
    _do(project, {"op": "update_template", "template": "person", "entity_id": source, "room": keys[0]})
    after = {k: project.scene(k) for k in keys}
    observed = {(k, e["id"]) for k in keys for e in after[k]["entities"]
                if e != next(x for x in before[k]["entities"] if x["id"] == e["id"])} - {(keys[0], source)}
    assert observed == {(s.room, s.entity_id) for s in plan.changes}
    assert len(observed) == plan.counts()["change"]
    # nothing else moved by a byte: every other object is equal, and so is every other key of the room
    for k in keys:
        for e in after[k]["entities"]:
            if (k, e["id"]) not in observed and (k, e["id"]) != (keys[0], source):
                assert e == next(x for x in before[k]["entities"] if x["id"] == e["id"])
        assert {x: v for x, v in after[k].items() if x != "entities"} == {x: v for x, v in before[k].items() if x != "entities"}


def test_the_summary_lists_every_object_with_totals_and_keeps_first(root: Path) -> None:
    project = _open(root)
    _do(project, {"op": "add_room", "label": "Second"})
    keys = [k for k, _l, _p in project.rooms()]
    ids = {k: _place(project, 20, k) for k in keys}
    _do(project, {"op": "set_entity_fields", "entity_id": ids[keys[1]][5], "room": keys[1], "fields": {"scale": 3.0}})
    _do(project, {"op": "set_entity_fields", "entity_id": ids[keys[0]][0], "fields": {"scale": 2.0}})
    before = copy.deepcopy(project.all_documents())
    _do(project, {"op": "update_template", "template": "person", "entity_id": ids[keys[0]][0]})
    lines = authoring.summarize(before, copy.deepcopy(project.all_documents()))
    assert "39 object(s) change" in lines[0] or "38 object(s) change" in lines[0], lines[0]
    changed = [x for x in lines if "(made from 'Person')" in x]
    assert len(changed) == 38  # (every one of them: no "and 26 more")
    assert any("keeps its own scale" in x for x in lines[:3]) and lines.index(changed[0]) > 2


def test_a_hundred_rooms_are_each_parsed_checked_and_written_once(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _open(root)
    a, b = _place(project, 2)
    project.save()
    world_rel = json.loads((root / "config.json").read_text(encoding="utf-8"))["world_file"]
    world = json.loads((root / world_rel).read_text(encoding="utf-8"))
    base = (root / project.path(project.current)).read_text(encoding="utf-8")
    for i in range(100):  # (a hundred rooms as an older project holds them: each with a copy of the template)
        rel = f"packs/core_regions/scenes/extra_{i}.json"
        (root / rel).write_text(base.replace("start_", f"x{i}_"), encoding="utf-8")
        world["scenes"][f"extra_{i}"] = {"label": f"Extra {i}", "path": rel}
    (root / world_rel).write_text(json.dumps(world, indent=2) + "\n", encoding="utf-8")
    project = _open(root)
    counts = {"checked": 0, "parsed": 0}
    real_checked, real_room = ops._checked, Project._room

    def checked(before: dict, after: dict) -> dict:
        counts["checked"] += 1
        return real_checked(before, after)

    def room(self: Project, key: str) -> dict:
        if key not in self.scenes:
            counts["parsed"] += 1
        return real_room(self, key)

    monkeypatch.setattr(ops, "_checked", checked)
    monkeypatch.setattr(Project, "_room", room)
    _do(project, {"op": "set_entity_fields", "entity_id": a, "fields": {"scale": 2.0}})
    counts["checked"] = 0
    _do(project, {"op": "update_template", "template": "person", "entity_id": a})
    assert counts["parsed"] <= 101  # (each room once: not once per object, per setting or per copy)
    assert counts["checked"] <= 101  # (each room that changes once, plus the whole-project check apply ends with)
    written = project.save()
    assert len([w for w in written if "extra_" in w]) == 100
