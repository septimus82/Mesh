"""Who is called one thing and found by another (``engine.entity_naming``), as Mesh Studio lists them, and the room's name box, without a
window (tests/_studio_rows.py). Clicked and played: tests/test_studio_rename_gpu.py; the operations: tests/test_rename_keeps_names.py
and tests/test_rename_room.py."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from engine import project_name_uses, runtime_debug
from engine import project_ops as ops
from engine.project_ops import both_names
from tests import _studio_rows as rows
from tests.test_studio_quests import needs_gui
from tests.test_studio_templates import WOLF, _hp, _wolf

BEAST = "Beast (found as Wolf)"


def _talks(eid: str, name: str, **more: Any) -> dict[str, Any]:
    nodes = {"root": {"text": "Grr.", "choices": [{"text": "Good dog", "give_item": "axe", "set_flags": {"fed": True}}]}}
    return {"id": eid, "name": name, "x": 90, "y": 90, "tag": "npc", "placed_from": "person", "behaviours": ["Health", "Dialogue"],
            "behaviour_config": {"Health": {"max_hp": 5}, "Dialogue": {"dialogue": {"speaker": name, "start": "root", "nodes": nodes}}}, **more}


@pytest.fixture(scope="module")
def game(tmp_path_factory: pytest.TempPathFactory) -> Path:
    from engine.project_scaffold import create_project

    root = Path(tmp_path_factory.mktemp("rename")) / "game"
    create_project(root, "game", "starter")
    rows.room_with(root, [_talks("beast", "Beast", mesh_name="Wolf"), _talks("miller", "Miller"),
                          {"id": "cat", "name": "Cat", "x": 5, "y": 5, "behaviours": ["FollowTarget"],
                           "behaviour_config": {"FollowTarget": {"follow_target": "Wolf"}}}])
    return root


@pytest.fixture
def panel(game: Path, monkeypatch: pytest.MonkeyPatch) -> rows.Panel:
    return rows.Panel(game, monkeypatch)


@pytest.mark.fast
def test_both_names_only_where_they_differ() -> None:
    assert both_names({"name": "Beast", "mesh_name": "Wolf"}, "x") == BEAST
    assert [both_names(e, "x") for e in ({"name": "Wolf"}, {"name": "Wolf", "mesh_name": "Wolf"}, {"mesh_name": "Wolf"}, {})] == ["Wolf"] * 3 + ["x"]


@pytest.mark.fast
@needs_gui
def test_every_list_shows_both_names_of_a_renamed_one_and_one_of_anybody_else(panel: rows.Panel) -> None:
    from engine.studio_inspector import Rows

    project, forms = panel.project, panel.studio.quest_forms
    home = project.label(project.current)
    quest = project.add_quest("Hunt", steps=["Go"])
    forms.open_quest(quest)
    forms.step = 0
    assert [(o.text, o.note) for o in forms._beaten_options()] == [(BEAST, f"In {home}"), ("Miller", f"In {home}")], "by what is read"
    next(o for o in forms._beaten_options() if o.text == BEAST).act()
    step = project.data_document("assets/data/quests.json")["quests"][-1]["stages"][0]
    assert ops.done_of(step) == ("defeated", "Wolf"), "the quest waits for the name the game finds it by"
    assert panel.studio.message == f"The step is done when {BEAST} is defeated." and BEAST in panel.words
    assert forms._done_words(step) == f"{BEAST} defeated"
    assert f'{BEAST}, {home}: "Good dog"' in [o.text for o in forms._answer_options(False, print)]
    assert {f"{p.listed}, {p.where}" for p in forms._people()} >= {f"{BEAST}, {home}", f"Miller, {home}"}
    assert f"{home}: {BEAST}" in [u["place"] for u in project.template_uses()]
    assert any(u["place"].startswith(f"{home}: {BEAST}") for u in project.item_uses("axe"))
    assert f"{home}: {BEAST} sets it" in panel.studio._flag_uses()["fed"]
    project.link_answer("beast", "root", 0, quest, "start")
    assert any(u["place"].startswith(f"{home}: {BEAST} (answer") for u in project.quest_uses())
    forms.errand = {"who": next(p for p in forms._people() if p.entity_id == "beast"), "item": None, "why": ""}
    panel.words.clear()
    forms.errand_form(Rows(), 300)
    assert f"{BEAST}, {home}" in panel.words
    project.edit_scene(lambda s: ops.rename_entity(s, "beast", "Wolf"))
    assert [o.text for o in forms._beaten_options()] == ["Miller", "Wolf"] and forms._done_words(step) == "Wolf defeated"


@pytest.mark.fast
def test_who_keeps_something_of_their_own_is_named_both_ways() -> None:
    from engine.project_ops_templates import plan_update

    room = {"entities": [_hp(_wolf("one"), 2), _hp(_wolf("beast", "Beast", mesh_name="Wolf"), 14), _hp(_wolf("old", "Old"), 30)]}
    plan = plan_update("wolf", WOLF, room["entities"][0], ("home", "one"), {"home": room})
    assert [spot.name for spot in plan.keeps] == [BEAST, "Old"]


@pytest.mark.fast
@needs_gui
def test_two_who_are_found_by_one_name_are_both_named(panel: rows.Panel) -> None:
    project = panel.project
    assert project.shown_as() == {"Wolf": "Beast"}
    for n, name in enumerate(("Wolf", "Ghoul", "Bear")):
        more = {} if name == "Wolf" else {"mesh_name": "Wolf"}
        project.edit_scene(lambda s, n=n, name=name, more=more: {**s, "entities": [*s["entities"], _talks(f"w{n}", name, **more)]})  # type: ignore[misc]
    assert project.shown_as() == {"Wolf": "Beast, Wolf and 2 more"}
    assert project.found_by("follow_target", "Ghoul") == "Wolf", "each of them is found, not only the first"


@pytest.mark.fast
@needs_gui
def test_under_the_name_box_stands_what_still_uses_the_old_name(panel: rows.Panel, monkeypatch: pytest.MonkeyPatch) -> None:
    project, read, looked = panel.project, [], []
    found_in = project_name_uses.found_in
    monkeypatch.setattr(project_name_uses, "found_in", lambda *a, **k: (looked.append(1), found_in(*a, **k))[1])
    real = project_name_uses.in_files
    monkeypatch.setattr(project_name_uses, "in_files", lambda *a, **k: (read.append(a[1]), real(*a, **k))[1])
    home = project.label(project.current)
    panel.select("miller", "look")
    assert not any("find" in w for w in panel.words) and not read, "nothing extra, and nothing read, for somebody with one name"
    panel.select("beast", "look")
    assert panel.words[1] == f"Your room {home} goes on finding it as 'Wolf', so nothing breaks."
    times = len(looked)
    panel.build()
    assert len(looked) == times, "a click that changes nothing looks through nothing"
    project.edit_scene(lambda s: ops.set_behaviour_param(s, "cat", "FollowTarget", "follow_target", "Miller"))
    panel.build()
    assert panel.words[1] == "The game finds it as 'Wolf'. Nothing uses that name any more."
    assert len(read) == 1, "the other files are read once while it is open, not at every click"
    panel.select("miller", "look")
    (project.root / "main.py").write_text("find('Wolf')\n", encoding="utf-8")
    try:
        panel.select("beast", "look")
        assert panel.words[1] == "Your main.py goes on finding it as 'Wolf', so nothing breaks."
    finally:
        (project.root / "main.py").unlink()


@pytest.mark.fast
@needs_gui
def test_a_setting_that_names_a_renamed_one_says_who_that_is(panel: rows.Panel) -> None:
    panel.select("cat", "behaviours", "FollowTarget")
    assert panel.boxes["param_FollowTarget_follow_target"][0] == "Wolf" and f"That is {BEAST}." in panel.words
    panel.boxes["param_FollowTarget_follow_target"][1]("Beast")
    assert panel.studio.message.startswith("Written as 'Wolf'")
    panel.boxes["param_FollowTarget_follow_target"][1]("Miller")
    assert panel.studio.message == "Changed.", "what was said before is no longer true"
    assert not any(w.startswith("That is") for w in panel.words)


@pytest.mark.fast
@needs_gui
def test_a_rooms_name_box_renames_it_with_its_doors_or_without_and_keeps_what_was_refused(panel: rows.Panel) -> None:
    project, studio = panel.project, panel.studio
    home, other = project.current, project.add_room("Forest")
    project.link_rooms(home, (96, 96), other)
    studio.rename_doors, drawn = True, rows.Box()
    project.current = other

    def names() -> set[str]:
        return {e.get("name") for e in project.scene(home)["entities"] if e.get("tag") == "door"}

    def show() -> None:
        panel.boxes.clear()
        studio._room_name_rows(drawn, 200)

    show()
    assert panel.boxes["room_label"][0] == "Forest"
    panel.boxes["room_label"][1](project.label(home))
    assert not studio.message_ok and "already called" in studio.message and project.label(other) == "Forest"
    panel.boxes["room_label"][1]("Dark Wood")
    assert studio.message == "The room is now called 'Dark Wood'. 1 door and 1 arrival spot were renamed with it."
    assert "Door to Dark Wood" in names()
    (project.root / "main.py").write_text("find('Door to Dark Wood')\n", encoding="utf-8")
    try:
        studio.rename_room("Deep Wood")
    finally:
        (project.root / "main.py").unlink()
    assert studio.message.startswith("The room is now called 'Deep Wood'. 1 door"), "what was asked for first"
    assert "Your main.py goes on finding it as 'Door to Dark Wood'" in studio.message
    project.undo()
    studio._rebuild_keeping_typed = lambda: None
    studio._tick_doors()
    assert studio.rename_doors is False
    studio.rename_room("Glade")
    assert (project.label(other), names() & {"Door to Dark Wood", "Door to Glade"}) == ("Glade", {"Door to Dark Wood"})
    assert studio.rename_doors is True, "the next rename takes the doors along again"
    studio.rename_room("Moor")
    assert studio.message == "The room is now called 'Moor'. 1 door keeps its old name."
    project.undo()
    project.undo()
    assert project.label(other) == "Dark Wood"


@pytest.mark.fast
@needs_gui
def test_a_room_many_doors_lead_to_is_renamed_with_the_files_read_once_for_each_name(panel: rows.Panel, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each reading is of every file of the project: one for every door took half a minute where a hundred lead to a room."""
    project, studio, read, seen = panel.project, panel.studio, [], []
    hub = project.current
    for n in range(10):
        project.link_rooms(hub, (96 + 48 * (n % 5), 96 + 48 * (n // 5)), project.add_room(f"Cave {n}"))
    project.current, studio.rename_doors = hub, True
    real = project_name_uses.in_files
    monkeypatch.setattr(project_name_uses, "in_files", lambda *a, **k: (read.append(a[1]), real(*a, **k))[1])
    studio.window.dispatch_event = lambda name: seen.append((name, studio.message, project.label(hub)))
    studio.window.flip = lambda: seen.append("flip")
    was = project.label(hub)
    studio.rename_room("Hall")
    assert studio.message == "The room is now called 'Hall'. 10 doors and 10 arrival spots were renamed with it."
    assert len(read) == 2, "once for the doors' name, once for the arrival spots'"
    assert seen == [("on_draw", "One moment...", was), "flip"], "said on the screen first"


@pytest.mark.fast
def test_one_counts_and_two_count() -> None:
    assert project_name_uses.counts(["quest 'Hunt'"]) == "Quest 'Hunt' now counts this one too."
    assert project_name_uses.counts(["room Start", "quest 'Hunt'"]) == "Room Start and quest 'Hunt' now count this one too."


@pytest.mark.fast
def test_the_debugger_gives_both_names_of_a_renamed_one() -> None:
    beast = SimpleNamespace(mesh_name="Wolf", mesh_shown_name="Beast")
    assert runtime_debug.plain(beast) == {"entity": "Wolf", "shown_name": "Beast"}
    assert runtime_debug.plain(SimpleNamespace(mesh_name="Wolf", mesh_shown_name="Wolf")) == {"entity": "Wolf"}
    assert runtime_debug.plain(SimpleNamespace(mesh_name="Wolf")) == {"entity": "Wolf"}


@pytest.mark.fast
def test_an_ais_short_view_of_an_object_says_what_it_is_found_by() -> None:
    from engine.mcp_server.tools import _entity_summary

    assert {k: v for k, v in _entity_summary({"name": "Beast", "mesh_name": "Wolf"}).items() if "name" in k} == {"name": "Beast", "mesh_name": "Wolf"}
    assert "mesh_name" not in _entity_summary({"name": "Beast"})
