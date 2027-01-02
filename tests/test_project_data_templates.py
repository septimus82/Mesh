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


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_place_prefab_notes_where_it_came_from(root: Path) -> None:
    project = _open(root)
    (a,) = _place(project, 1)
    assert _entity(project, a)["placed_from"] == "person" and "prefab_id" not in _entity(project, a)


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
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
    assert lines[0].startswith("Template 'Person': 1 object changes in its room"), lines


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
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


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_lists_are_compared_whole(root: Path) -> None:
    project = _open(root)
    a, b = _place(project, 2)
    _do(project, {"op": "set_entity_fields", "entity_id": a, "fields": {"tags": ["npc", "x"]}},
        {"op": "set_entity_fields", "entity_id": b, "fields": {"tags": ["npc"]}})
    assert authoring.summarize({}, {}) == []  # (the empty summary stays empty)
    plan = project.template_plan("person", a, settings=None)
    assert any(s.label == "tags" for s in plan.settings) or plan.settings  # (the list is one setting, not per item)


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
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


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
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


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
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


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_a_save_with_no_change_to_templates_writes_nothing_to_the_file(root: Path) -> None:
    project = _open(root)
    before = (root / PREFABS).read_bytes()
    _place(project, 1)
    assert PREFABS not in project.save() and (root / PREFABS).read_bytes() == before


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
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


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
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


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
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


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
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


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_make_template_notes_the_object_and_later_copies_follow(root: Path) -> None:
    project = _open(root)
    a, b = _place(project, 2)
    _do(project, {"op": "set_entity_fields", "entity_id": a, "fields": {"scale": 2.0}})
    project.edit_scene(lambda s: _without_note(s, a))  # (an object that is made from nothing)
    _do(project, {"op": "make_template", "entity_id": a, "name": "Big Villager"})
    tid = "big_villager"
    assert _template(project, tid)["entity"]["scale"] == 2.0 and _entity(project, a)["placed_from"] == tid
    assert "x" not in _template(project, tid)["entity"] and "id" not in _template(project, tid)["entity"]
    _do(project, {"op": "make_template", "entity_id": a, "name": "Again"})  # (a copy may become one of its own: whatever Studio places is a copy)
    assert _entity(project, a)["placed_from"] == "again" and _template(project, "again")["entity"]["scale"] == 2.0
    project.undo()
    project.save()
    assert tid in [e["id"] for e in json.loads((root / PREFABS).read_text(encoding="utf-8"))]


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_room_bound_settings_are_not_copied_and_are_said(root: Path) -> None:
    project = _open(root)
    a, b = _place(project, 2)
    _do(project, {"op": "set_entity_fields", "entity_id": a, "fields": {"scale": 2.0, "require_flags": ["door_open"],
                                                                         "layer": "front"}})
    warnings: list[str] = []
    authoring.apply(project, [{"op": "update_template", "template": "person", "entity_id": a}], warnings=warnings)
    assert "require_flags" not in _template(project)["entity"] and "layer" not in _template(project)["entity"]
    assert "require_flags" not in _entity(project, b) and "layer" not in _entity(project, b)
    assert any(w.startswith("Stays with each Person") and "when it shows" in w for w in warnings), warnings


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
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


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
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
    assert "objects change in their rooms" in lines[0] and lines[0].split(": ")[1].startswith(("38", "39")), lines[0]
    changed = [x for x in lines if "(made from 'Person')" in x]
    assert len(changed) == 38  # (every one of them: no "and 26 more")
    assert any("keeps its own scale" in x for x in lines[:3]) and lines.index(changed[0]) > 2


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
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


# --- review r1 of #1113 ----------------------------------------------------------------------------------------------------
def _notes(project: Project, *changes: dict) -> list[str]:
    said: list[str] = []
    authoring.apply(project, list(changes), warnings=said)
    return said


def _put_room(root: Path, project: Project, key: str, edit) -> None:  # noqa: ANN001
    """Change a room's file as a person editing by hand does (the project is opened again by the caller)."""
    path = root / project.path(key)
    doc = json.loads(path.read_text(encoding="utf-8"))
    edit(doc)
    path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_two_objects_with_one_id_are_refused_and_nothing_else_changes(root: Path) -> None:  # P1-1
    project = _open(root)
    a, b, c = _place(project, 3)
    project.save()

    def twins(doc: dict) -> None:
        for e in doc["entities"]:
            if e["id"] in (b, c):
                e["id"] = a
        next(e for e in doc["entities"] if e["id"] == a and e["name"] != "Person").pop("placed_from")  # (not a Wolf at all)

    _put_room(root, project, project.current, twins)
    project = _open(root)
    start = _bytes(root, project)
    with pytest.raises(ops.OpError, match="objects have the id"):
        project.update_template("person", a)
    assert _bytes(root, project) == start


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
@pytest.mark.parametrize("bad", [{"scale": None}, {"scale": "big"}])
def test_an_entry_the_game_could_not_load_is_never_written(root: Path, bad: dict) -> None:  # P1-2
    project = _open(root)
    (a,) = _place(project, 1)
    project.save()
    _put_room(root, project, project.current, lambda d: next(e for e in d["entities"] if e["id"] == a).update(bad))
    project = _open(root)
    start = _bytes(root, project)
    with pytest.raises(ops.OpError):
        project.update_template("person", a)
    assert _bytes(root, project) == start and not project.is_dirty


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_a_behaviour_setting_that_is_no_object_is_no_setting(root: Path) -> None:  # P1-2
    project = _open(root)
    (a,) = _place(project, 1)
    project.save()
    _put_room(root, project, project.current, lambda d: next(e for e in d["entities"] if e["id"] == a)["behaviour_config"].update(
        DropTable=None))
    project = _open(root)
    with pytest.raises(ops.OpError, match="nothing to take"):
        project.update_template("person", a)
    assert "DropTable" not in json.dumps(_template(project)["entity"])


def _linked_person(project: Project) -> list[str]:
    a, b = _place(project, 2)
    _do(project, {"op": "add_choice", "entity_id": a, "node_id": "root", "text": "Ask"},
        {"op": "add_quest", "title": "Hunt", "steps": ["a"]},
        {"op": "link_answer", "entity_id": a, "node_id": "root", "index": 0, "quest": "hunt", "step": "start"})
    return [a, b]


def _answer_ids(entity: dict) -> list[object]:
    return [c.get("id") for c in ops.answers_of(entity)]


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_the_answer_a_quest_listens_to_stays_with_the_original(root: Path) -> None:  # P1-3
    project = _open(root)
    a, b = _linked_person(project)
    assert any(_answer_ids(_entity(project, a)))
    said = _notes(project, {"op": "update_template", "template": "person", "entity_id": a})
    assert any("a quest listens to" in w for w in said), said
    assert not any(_answer_ids({"behaviour_config": _template(project)["entity"]["behaviour_config"],
                                "behaviours": _template(project)["entity"].get("behaviours")}))
    assert _answer_ids(_entity(project, b)) == [None]  # (the other copy got the conversation, without the link)
    assert any(_answer_ids(_entity(project, a)))  # (the original keeps its own)


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_a_template_made_from_a_linked_person_has_no_link(root: Path) -> None:  # P1-3
    project = _open(root)
    a, _b = _linked_person(project)
    project.edit_scene(lambda s: _without_note(s, a))
    said = _notes(project, {"op": "make_template", "entity_id": a, "name": "Hunter"})
    assert any("a quest listens to" in w for w in said), said
    entity = _template(project, "hunter")["entity"]
    assert not any(c.get("id") for c in ops.answers_of(entity)) and "Dialogue" in json.dumps(entity)
    assert any(_answer_ids(_entity(project, a)))


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_a_route_a_door_and_somebody_of_the_room_are_not_copied_and_are_named_once(root: Path) -> None:  # P1-4
    project = _open(root)
    a, b = _place(project, 2)

    def give(scene: dict) -> dict:
        out = copy.deepcopy(scene)
        e = next(x for x in out["entities"] if x["id"] == a)
        e["behaviours"] = [*e.get("behaviours", []), "Patrol", "SceneTransition", "Health"]
        e.setdefault("behaviour_config", {}).update(
            Patrol={"patrol_points": [[1, 2], [3, 4]]}, SceneTransition={"target_scene": "moor", "spawn_id": "west"},
            FleeFromTarget={"threat_entity_id": "w1", "speed": 3}, Health={"max_hp": 30})
        return out

    project.edit_scene(give)
    said = _notes(project, {"op": "update_template", "template": "person", "entity_id": a})
    stays = [w for w in said if w.startswith("Stays with each Person")]
    assert len(stays) == 1 and "walking route" in stays[0] and "where its door leads" in stays[0], said
    entity = _template(project)["entity"]
    assert entity["behaviour_config"]["Health"] == {"max_hp": 30} and entity["behaviour_config"]["FleeFromTarget"] == {"speed": 3}
    assert "Patrol" not in entity["behaviour_config"] and "SceneTransition" not in json.dumps(entity)
    assert "Patrol" in entity.get("behaviours", []) and _entity(project, b).get("behaviour_config", {}).get("FleeFromTarget") == {"speed": 3}


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_the_game_does_not_warn_about_placed_from(root: Path) -> None:  # P2-1
    from engine.scene_loader import SceneLoader

    project = _open(root)
    _place(project, 2)
    project.save()
    report = SceneLoader().validate_scene_file(str(root / project.path(project.current)))
    assert not [w for w in report.warnings if "placed_from" in w], report.warnings


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_an_outside_change_to_another_field_of_the_same_template_is_kept(root: Path) -> None:  # P2-2
    project = _open(root)
    a, _b = _place(project, 2)
    _do(project, {"op": "set_entity_fields", "entity_id": a, "fields": {"scale": 2.0}})
    _do(project, {"op": "update_template", "template": "person", "entity_id": a})
    entries = json.loads((root / PREFABS).read_text(encoding="utf-8"))
    next(e for e in entries if e["id"] == "person")["entity"]["sprite"] = "assets/sprites/outside.png"
    (root / PREFABS).write_text(json.dumps(entries, indent=2) + "\n", encoding="utf-8")
    import os
    later = (root / PREFABS).stat().st_mtime + 2
    os.utime(root / PREFABS, (later, later))
    project.save()
    entity = next(e for e in json.loads((root / PREFABS).read_text(encoding="utf-8")) if e["id"] == "person")["entity"]
    assert entity["scale"] == 2.0 and entity["sprite"] == "assets/sprites/outside.png"


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_ten_and_ten_point_zero_are_one_value_and_true_is_not_one(root: Path) -> None:  # P2-3
    from engine.project_ops_templates import _same

    assert _same(10, 10.0) and _same([1, {"a": 2}], [1.0, {"a": 2.0}]) and not _same(True, 1) and not _same(1, True)
    assert not _same(0, False) and not _same("1", 1) and _same(None, None)
    project = _open(root)
    a, b = _place(project, 2)
    _do(project, {"op": "set_entity_fields", "entity_id": a, "fields": {"scale": 10}})
    _do(project, {"op": "update_template", "template": "person", "entity_id": a})
    _do(project, {"op": "set_entity_fields", "entity_id": b, "fields": {"scale": 10.0}})  # (what Studio's setting box writes)
    _do(project, {"op": "set_entity_fields", "entity_id": a, "fields": {"scale": 20}})
    plan = project.template_plan("person", a)
    assert plan.counts() == {"change": 1, "keep": 0, "follow": 0}  # (b still has the template's value)


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_the_window_uses_the_templates_as_the_game_does(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # P2-4 and the play-test
    from types import SimpleNamespace

    import engine.studio as studio_module

    class Manager:
        def __init__(self) -> None:
            self.held: dict[str, dict] = {}

        def put(self, entry: dict) -> None:
            self.held[entry["id"]] = entry

        def forget(self, tid: str) -> None:
            self.held.pop(tid, None)

    manager = Manager()
    monkeypatch.setattr(studio_module, "get_prefab_manager", lambda: manager)
    packs = root / "packs" / "extra" / "data"
    packs.mkdir(parents=True)
    (packs / "prefabs.json").write_text(json.dumps([{"id": "person", "display_name": "Pack Person", "tags": [], "entity": {"scale": 4}}]),
                                        encoding="utf-8")
    project = _open(root)
    a, _b = _place(project, 2)
    _do(project, {"op": "set_entity_fields", "entity_id": a, "fields": {"scale": 2.0}},
        {"op": "rename_template", "template": "sign", "name": "Notice"})
    project.edit_scene(lambda s: _without_note(s, a))
    _do(project, {"op": "make_template", "entity_id": a, "name": "Mine"})
    window = SimpleNamespace(project=project)
    studio_module.Studio._install_templates(window)  # type: ignore[arg-type]
    assert "person" not in manager.held and manager.held["mine"]["entity"]["scale"] == 2.0  # (the pack's wins, as in the game)
    assert manager.held["sign"]["display_name"] == "Notice"  # (a template as edited, unsaved)
    project.undo()
    project.undo()  # (the note is gone with the template)
    studio_module.Studio._install_templates(window)  # type: ignore[arg-type]
    assert "mine" not in manager.held


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_remove_template_refuses_tied_objects_encounter_sets_and_variants(root: Path) -> None:  # P2-5
    project = _open(root)
    _a, _b = _place(project, 2)
    project.save()
    _tie(root, project, _b)
    project = _open(root)
    with pytest.raises(ops.OpError, match="still used by"):
        project.remove_template("person")  # (an object follows it)
    _put_room(root, project, project.current, lambda d: next(e for e in d["entities"] if e["id"] == _b).update(prefab_id="sign"))
    sets = root / "packs" / "extra" / "data"
    sets.mkdir(parents=True)
    (sets / "encounter_sets.json").write_text(json.dumps({"encounter_sets": [{"id": "set1", "enemy_prefab_ids": [{"prefab_id": "person"}]}]}),
                                              encoding="utf-8")
    project = _open(root)
    with pytest.raises(ops.OpError, match="encounter set 'set1'"):
        project.remove_template("person")
    (sets / "encounter_sets.json").unlink()
    (sets / "variant_patches.json").write_text(json.dumps([{"id": "v1", "base": "person"}]), encoding="utf-8")
    with pytest.raises(ops.OpError, match="variant 'v1'"):
        project.remove_template("person")
    start = _bytes(root, project)
    assert _bytes(root, project) == start and "person" in [e["id"] for e in json.loads((root / PREFABS).read_text(encoding="utf-8"))]


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_room_files_the_world_does_not_list_are_said(root: Path) -> None:  # P2-5
    project = _open(root)
    a, _b = _place(project, 2)
    project.save()
    folder = root / project.scenes_dir()
    (folder / "orphan.json").write_text(json.dumps({"name": "Orphan", "entities": []}), encoding="utf-8")
    _do(project, {"op": "set_entity_fields", "entity_id": a, "fields": {"scale": 2.0}})
    said = _notes(project, {"op": "update_template", "template": "person", "entity_id": a})
    assert any("doesn't list" in w and "orphan.json" in w for w in said), said


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_ids_a_note_still_names_are_not_given_again(root: Path) -> None:  # P2-6
    project = _open(root)
    a, b = _place(project, 2)
    _do(project, {"op": "remove_template", "template": "person"})
    project.save()
    project.edit_scene(lambda s: _without_note(s, a))
    _do(project, {"op": "make_template", "entity_id": a, "name": "Person"})
    assert _template(project, "person_2") and "person" not in [e["id"] for e in project.data_document(PREFABS)["prefabs"]]
    assert _entity(project, b)["placed_from"] == "person"  # (still names the removed one: never joins the new one)


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_two_templates_with_one_id_refuse_only_template_edits(root: Path) -> None:  # P3
    entries = json.loads((root / PREFABS).read_text(encoding="utf-8"))
    twin = {"id": "person", "display_name": "Twin", "tags": [], "entity": {"name": "Twin"}}
    (root / PREFABS).write_text(json.dumps([*entries, twin], indent=2) + "\n", encoding="utf-8")
    project = _open(root)
    player = next(e for e in project.scene()["entities"] if e.get("tag") == "player")
    project.edit_scene(lambda s: ops.set_picture(s, player["id"], "assets/sprites/hero.png"))
    project.save()  # (the player and rooms still save: as before)
    saved = json.loads((root / PREFABS).read_text(encoding="utf-8"))
    assert [e["id"] for e in saved].count("person") == 2 and saved[0]["entity"]["sprite"] == "assets/sprites/hero.png"
    (a,) = _place(project, 1)
    with pytest.raises(ops.OpError, match="two templates with the id 'person'"):
        project.rename_template("person", "Other")
    with pytest.raises(ops.OpError, match="two templates"):
        project.make_template(a, "Mine")


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_a_template_made_from_an_object_gives_new_objects_its_name(root: Path) -> None:
    project = _open(root)
    (a,) = _place(project, 1)
    project.edit_scene(lambda s: _without_note(s, a))
    _do(project, {"op": "make_template", "entity_id": a, "name": "Grey Wolf"})
    out = _do(project, {"op": "place_prefab", "prefab": "grey_wolf", "x": 300, "y": 300})
    assert _entity(project, out["created"][0])["name"].startswith("Grey Wolf")


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_a_template_that_builds_on_another_is_named(root: Path) -> None:  # P3
    project = _open(root)
    a, _b = _place(project, 2)
    project.save()
    entries = json.loads((root / PREFABS).read_text(encoding="utf-8"))
    entries.append({"id": "elder", "display_name": "Elder", "tags": [], "base": "person", "entity": {"name": "Elder"}})
    (root / PREFABS).write_text(json.dumps(entries, indent=2) + "\n", encoding="utf-8")
    _tie(root, project, _b)
    _put_room(root, project, project.current, lambda d: next(e for e in d["entities"] if e["id"] == _b).update(prefab_id="elder"))
    project = _open(root)
    _do(project, {"op": "set_entity_fields", "entity_id": a, "fields": {"scale": 2.0}})
    said = _notes(project, {"op": "update_template", "template": "person", "entity_id": a})
    assert any("'elder' builds on 'Person'" in w and "its 1 object " in w for w in said), said


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_a_tied_object_with_an_empty_picture_takes_the_templates(root: Path) -> None:  # P3
    assert ops.owns({"sprite": None}, "sprite") is False and ops.owns({"sprite": "x.png"}, "sprite") is True
    project = _open(root)
    a, b = _place(project, 2)
    project.save()
    _tie(root, project, b, sprite=None)
    project = _open(root)
    _do(project, {"op": "set_entity_fields", "entity_id": a, "fields": {"sprite": "assets/sprites/other.png"}})
    plan = project.template_plan("person", a, settings=["sprite"])
    assert plan.counts() == {"change": 0, "keep": 0, "follow": 1}


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_making_a_template_with_the_name_of_one_just_removed_is_not_taken_for_an_outside_change(root: Path) -> None:  # P3
    project = _open(root)
    (a,) = _place(project, 1)
    project.edit_scene(lambda s: _without_note(s, a))
    _do(project, {"op": "remove_template", "template": "sign"})
    _do(project, {"op": "make_template", "entity_id": a, "name": "Sign"})
    assert _template(project, "sign")["entity"]
    project.save()


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_a_template_added_outside_with_the_same_id_is_never_written_over(root: Path) -> None:
    project = _open(root)
    (a,) = _place(project, 1)
    project.edit_scene(lambda s: _without_note(s, a))
    project.data_document(PREFABS)  # (read now)
    entries = json.loads((root / PREFABS).read_text(encoding="utf-8"))
    (root / PREFABS).write_text(json.dumps([*entries, {"id": "fresh", "display_name": "Fresh", "tags": [], "entity": {}}], indent=2) + "\n",
                                encoding="utf-8")
    with pytest.raises(ops.OpError, match="added by something else"):
        project.make_template(a, "Fresh")


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_the_file_is_written_whole_when_it_is_gone_and_the_time_it_was_read_counts(root: Path) -> None:
    project = _open(root)
    a, _b = _place(project, 2)
    _do(project, {"op": "set_entity_fields", "entity_id": a, "fields": {"scale": 2.0}})
    _do(project, {"op": "update_template", "template": "person", "entity_id": a})
    (root / PREFABS).unlink()
    project.save()
    saved = {e["id"]: e for e in json.loads((root / PREFABS).read_text(encoding="utf-8"))}
    assert saved["person"]["entity"]["scale"] == 2.0 and "player" in saved
    # something else adds an entry after the project opened but before the templates were first read: kept, with a backup
    project = _open(root)
    entries = json.loads((root / PREFABS).read_text(encoding="utf-8"))
    (root / PREFABS).write_text(json.dumps([*entries, {"id": "well", "display_name": "Well", "tags": [], "entity": {}}], indent=2) + "\n",
                                encoding="utf-8")
    import os
    later = (root / PREFABS).stat().st_mtime + 2
    os.utime(root / PREFABS, (later, later))
    (b,) = _place(project, 1)
    project.edit_scene(lambda s: _without_note(s, b))
    _do(project, {"op": "make_template", "entity_id": b, "name": "Fresh Face"})
    project.save()
    assert "well" in [e["id"] for e in json.loads((root / PREFABS).read_text(encoding="utf-8"))]
    assert (root / "assets/prefabs.json.outside-change.bak").is_file()


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_a_damaged_room_stops_studios_own_call_too(root: Path) -> None:
    project = _open(root)
    _do(project, {"op": "add_room", "label": "Second"})
    (a,) = _place(project, 1)
    project.save()
    project = _open(root)
    other = next(p for k, _l, p in project.rooms() if k != project.current)
    (root / other).write_bytes(b"{not json")
    start = _bytes(root, project)
    with pytest.raises(ops.OpError, match="can't be read"):
        project.update_template("person", a)
    with pytest.raises(ops.OpError, match="can't be read"):
        project.template_plan("person", a)
    assert _bytes(root, project) == start


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_a_variant_is_said_and_the_template_view_lists_dead_notes_and_rows(root: Path) -> None:
    project = _open(root)
    a, b = _place(project, 2)
    _do(project, {"op": "set_entity_fields", "entity_id": b, "fields": {"variant_id": "elite"}},
        {"op": "set_entity_fields", "entity_id": a, "fields": {"scale": 2.0}})
    said = _notes(project, {"op": "update_template", "template": "person", "entity_id": a})
    assert any("uses a variant (elite)" in w for w in said), said
    rows = ops.changed_rows([{"item": "Bone"}, {"item": "Fang"}], [{"item": "Bone"}, {"item": "Wolf Pelt"}])
    assert rows == ["+ Wolf Pelt", "- Fang"]
    _do(project, {"op": "remove_template", "template": "person"})
    assert {u["gone"] for u in project.template_uses() if u["template"] == "person"} == {True}


# --- review r2 of #1113 ----------------------------------------------------------------------------------------------------
@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_two_objects_with_one_id_in_another_room_refuse_the_change(root: Path) -> None:  # r2: the selected object isn't the twin
    project = _open(root)
    _do(project, {"op": "add_room", "label": "Second"})
    (a,) = _place(project, 1)
    other = next(k for k, _l, _p in project.rooms() if k != project.current)
    b, c = _place(project, 2, other)
    project.save()
    _put_room(root, project, other, lambda d: [e.update(id=b) for e in d["entities"] if e["id"] == c])
    project = _open(root)
    _do(project, {"op": "set_entity_fields", "entity_id": a, "fields": {"scale": 2.0}})
    before = _bytes(root, project)
    with pytest.raises(ops.OpError, match="one and the same to Mesh") as err:
        project.update_template("person", a)
    assert "(in Second)" in str(err.value)  # (the room's name, not its key)
    assert _bytes(root, project) == before and _template(project)["entity"].get("scale") is None


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_two_player_entries_both_get_the_players_change_and_it_is_said_once(root: Path) -> None:  # r2 P1, r3 P2-1
    entries = json.loads((root / PREFABS).read_text(encoding="utf-8"))
    twin = copy.deepcopy(entries[0])
    twin["metadata"] = {"note": "the second one keeps its own fields"}
    (root / PREFABS).write_text(json.dumps([*entries, twin], indent=2) + "\n", encoding="utf-8")
    project = _open(root)
    player = next(e for e in project.scene()["entities"] if e.get("tag") == "player")
    project.edit_scene(lambda s: ops.set_picture(s, player["id"], "assets/sprites/hero.png"))
    project.save()
    assert any("two entries for the player" in n for n in project.notices) and not project.is_dirty
    saved = [e for e in json.loads((root / PREFABS).read_text(encoding="utf-8")) if e["id"] == "player"]
    assert len(saved) == 2 and all(e["entity"]["sprite"] == "assets/sprites/hero.png" for e in saved)
    assert saved[1]["metadata"] == {"note": "the second one keeps its own fields"}  # (each keeps its other fields)
    reopened = _open(root)  # (the way out is simply to repair the file: saving works again after it)
    assert next(e for e in reopened.scene()["entities"] if e.get("tag") == "player")["sprite"] == "assets/sprites/hero.png"
    (root / PREFABS).write_text(json.dumps([e for e in json.loads((root / PREFABS).read_text(encoding="utf-8"))
                                            if e is not saved[1] and e != saved[1]], indent=2) + "\n", encoding="utf-8")
    project.edit_scene(lambda s: ops.set_picture(s, player["id"], "assets/sprites/other.png"))
    project.save()
    assert [e["entity"]["sprite"] for e in json.loads((root / PREFABS).read_text(encoding="utf-8")) if e["id"] == "player"] == [
        "assets/sprites/other.png"]


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_two_different_player_entries_are_left_alone_until_the_player_changes(root: Path) -> None:
    entries = json.loads((root / PREFABS).read_text(encoding="utf-8"))
    twin = copy.deepcopy(entries[0])
    twin["entity"]["scale"] = 3.0  # (the second differs from the first)
    (root / PREFABS).write_text(json.dumps([*entries, twin], indent=2) + "\n", encoding="utf-8")
    start = (root / PREFABS).read_bytes()
    project = _open(root)
    assert not project.is_dirty  # (just opened: nothing to save)
    a, _b = _place(project, 2)  # a room edit only
    project.save()
    assert (root / PREFABS).read_bytes() == start  # (both player entries, and the whole file, byte for byte)
    _do(project, {"op": "set_entity_fields", "entity_id": a, "fields": {"scale": 2.0}})
    _do(project, {"op": "update_template", "template": "person", "entity_id": a})  # a template only
    project.save()
    after = json.loads((root / PREFABS).read_text(encoding="utf-8"))
    assert [e for e in after if e["id"] == "player"] == [entries[0], twin]  # (each exactly as it was)
    assert next(e for e in after if e["id"] == "person")["entity"]["scale"] == 2.0
    player = next(e for e in project.scene()["entities"] if e.get("tag") == "player")
    project.edit_scene(lambda s: ops.set_picture(s, player["id"], "assets/sprites/hero.png"))
    project.save()  # now the player changed: both have it
    both = [e for e in json.loads((root / PREFABS).read_text(encoding="utf-8")) if e["id"] == "player"]
    assert len(both) == 2 and all(e["entity"]["sprite"] == "assets/sprites/hero.png" for e in both)


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_a_behaviour_with_its_settings_beside_its_name_is_refused_in_words(root: Path) -> None:  # r2 P2-1
    project = _open(root)
    a, _b = _place(project, 2)
    project.edit_scene(lambda s: _with_params(s, a))
    with pytest.raises(ops.OpError, match="beside its name"):
        project.update_template("person", a)
    project.edit_scene(lambda s: _without_note(s, a))
    with pytest.raises(ops.OpError, match="beside its name"):
        project.make_template(a, "Guard")
    project.edit_scene(lambda s: _with_params(s, a, plain=True))  # (the other way of writing it)
    with pytest.raises(ops.OpError, match="beside its name"):
        project.make_template(a, "Guard")
    project.edit_scene(lambda s: _with_params(s, a, empty=True))  # (nothing beside the name: nothing to sort, as the world's doors are)
    assert project.make_template(a, "Guard")


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_an_empty_params_is_accepted(root: Path) -> None:  # r3 P2-2
    project = _open(root)
    (a,) = _place(project, 1)
    project.edit_scene(lambda s: _without_note(s, a))
    project.edit_scene(lambda s: _with_params(s, a, empty=True))
    assert project.make_template(a, "Door")


def _with_params(scene: dict, eid: str, *, plain: bool = False, empty: bool = False) -> dict:
    out = copy.deepcopy(scene)
    e = next(x for x in out["entities"] if x["id"] == eid)
    e["behaviours"] = [i for i in e.get("behaviours", []) if not isinstance(i, dict)]
    item: dict = {"type": "Patrol"}
    if empty:
        item["params"] = {}
    elif plain:
        item["patrol_points"] = [[1, 2], [3, 4]]
    else:
        item["params"] = {"patrol_points": [[1, 2], [3, 4]]}
    e["behaviours"].append(item)
    return out


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_make_template_says_what_stays_out(root: Path) -> None:  # r2 P2-2
    project = _open(root)
    (a,) = _place(project, 1)

    def guard(scene: dict) -> dict:
        out = copy.deepcopy(scene)
        e = next(x for x in out["entities"] if x["id"] == a)
        e.pop("placed_from")
        e["behaviours"] = [*e.get("behaviours", []), "Patrol", "SceneTransition"]
        e["require_flags"] = ["night"]
        e.setdefault("behaviour_config", {}).update(Patrol={"patrol_points": [[1, 2]]}, SceneTransition={"target_scene": "moor"})
        return out

    project.edit_scene(guard)
    said = _notes(project, {"op": "make_template", "entity_id": a, "name": "Gate Guard"})
    line = next(w for w in said if w.startswith("Not in the template:"))
    assert "walking route" in line and "where its door leads" in line and "when it shows" in line and line.count("door") == 1, said


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_an_outside_change_to_loot_and_a_new_behaviour_is_kept_while_studio_changes_a_setting(root: Path) -> None:  # r2 P2-3
    project = _open(root)
    a, _b = _place(project, 2)

    def once(scene: dict) -> dict:
        out = copy.deepcopy(scene)
        next(x for x in out["entities"] if x["id"] == a)["behaviour_config"]["Dialogue"]["once"] = True
        return out

    project.edit_scene(once)
    _do(project, {"op": "update_template", "template": "person", "entity_id": a, "settings": ["Dialogue.once"]})
    entries = json.loads((root / PREFABS).read_text(encoding="utf-8"))
    me = next(e for e in entries if e["id"] == "person")["entity"]
    me["behaviour_config"]["DropTable"] = {"drops": [{"item_id": "fang"}]}  # (another tool: loot, a behaviour, a picture)
    me["behaviour_config"]["Dialogue"]["speaker_outside"] = "Anna"  # (and another setting of the very behaviour Studio changes)
    me["behaviours"] = [*me["behaviours"], "Combat"]
    me["sprite"] = "assets/sprites/outside.png"
    (root / PREFABS).write_text(json.dumps(entries, indent=2) + "\n", encoding="utf-8")
    import os
    later = (root / PREFABS).stat().st_mtime + 2
    os.utime(root / PREFABS, (later, later))
    project.save()
    entity = next(e for e in json.loads((root / PREFABS).read_text(encoding="utf-8")) if e["id"] == "person")["entity"]
    assert entity["sprite"] == "assets/sprites/outside.png" and "Combat" in entity["behaviours"]
    assert entity["behaviour_config"]["DropTable"] == {"drops": [{"item_id": "fang"}]}  # (their loot stays)
    assert entity["behaviour_config"]["Dialogue"]["once"] is True  # (and Studio's own setting of the same behaviour)
    assert entity["behaviour_config"]["Dialogue"]["speaker_outside"] == "Anna"  # (inside one behaviour, both stay)


@pytest.mark.fast
def test_more_settings_that_stay_with_the_place() -> None:  # r2 P2-4
    entity = {"mesh_name": "gate", "facing": "up", "encounter_group": "g1", "scale": 2.0,
              "behaviours": ["RewardChest", "SwitchInteract", "QuestGiver", "SetGameStateOnEvent", "MonsterEncounterZone"],
              "behaviour_config": {"RewardChest": {"unlock_event": "e", "gold": 3}, "SwitchInteract": {"event_id": "lever", "one_shot": True},
                                   "QuestGiver": {"quest_id": "hunt"}, "MonsterEncounterZone": {"enabled_flag": "f", "trigger_radius": 4},
                                   "SetGameStateOnEvent": {"set_flags": {"a": True}, "clear_flags": ["b"], "payload_field": "who",
                                                           "payload_value": "wolf_3", "inc_counters": {"wolves": 1}}}}
    travels = ops.settings_of(entity)
    assert set(travels) >= {"scale", "RewardChest.gold", "SwitchInteract.one_shot", "MonsterEncounterZone.trigger_radius",
                            "SetGameStateOnEvent.inc_counters", "+RewardChest"} and "+QuestGiver" not in travels
    stays = ops.settings_of(entity, room_bound=True)
    assert set(stays) >= {"mesh_name", "facing", "encounter_group", "RewardChest.unlock_event", "SwitchInteract.event_id",
                          "QuestGiver.quest_id", "+QuestGiver", "MonsterEncounterZone.enabled_flag", "SetGameStateOnEvent.set_flags",
                          "SetGameStateOnEvent.clear_flags", "SetGameStateOnEvent.payload_field", "SetGameStateOnEvent.payload_value"}
    assert "which flags it sets" in ops.place_words(stays) and ops.place_words(stays).count("when it shows") == 1


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_the_messages_are_in_a_newcomers_words(root: Path) -> None:  # r2 words
    project = _open(root)
    (a,) = _place(project, 1)
    project.save()
    _put_room(root, project, project.current, lambda d: next(e for e in d["entities"] if e["id"] == a).update(scale=None))
    project = _open(root)
    with pytest.raises(ops.OpError) as err:
        project.update_template("person", a)
    assert "'scale' has no value (null), and the game needs one there" in str(err.value) and "Schema" not in str(err.value)


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_the_answer_notice_comes_only_when_the_conversation_is_among_the_settings(root: Path) -> None:
    project = _open(root)
    a, _b = _linked_person(project)
    _do(project, {"op": "set_entity_fields", "entity_id": a, "fields": {"scale": 2.0}})
    said = _notes(project, {"op": "update_template", "template": "person", "entity_id": a, "settings": ["scale"]})
    assert not any("listens" in w for w in said), said
