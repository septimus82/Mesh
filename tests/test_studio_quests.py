"""Mesh Studio's quests (engine.studio_quests) without a window (tests/_studio_rows.py): what a quests file holds, however
odd, ends nothing and is kept; every button and box works or says why not. And ``set_step_done``, the operation behind "Done
when", with what the panel reads (``done_of``, ``conversation_answers``, a quest's own warnings). The panel worked with real
clicks, and played, is tests/test_studio_quests_panel_gpu.py."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from engine import authoring, optional_arcade
from engine import project_ops as ops
from engine.project_data import QUESTS
from engine.studio_project import Project
from tests import _studio_rows as rows
from tests.test_studio_odd_files import ODD

needs_gui = pytest.mark.skipif(not optional_arcade.has_arcade(), reason="engine.studio needs arcade")


def _link(choice_id: str) -> dict[str, Any]:
    return {"type": "dialogue_choice", "payload": {"choice_id": choice_id}}


def _person(who: str, *answers: dict[str, Any]) -> dict[str, Any]:
    return {"id": who, "name": who.title(), "x": 90, "y": 90, "behaviours": ["Dialogue"], "behaviour_config": {"Dialogue": {"dialogue": {
        "start": "a", "nodes": {"a": {"text": "Hi", "choices": list(answers)}}}}}}


PEOPLE = [_person("hunter", {"text": "I'll help", "id": "wolf_start"}, {"text": "Here"}), _person("smith", {"text": "Yes"}),
          {"id": "wolf", "name": "Wolf", "x": 200, "y": 90, "behaviours": ["Health"]}]
WOLF: dict[str, Any] = {"id": "wolf", "title": "Wolf Pelts", "start_flags": {"wolf_started": True}, "stages": [
    {"id": "beat", "title": "Beat the wolf", "start_on_event": _link("wolf_start"), "complete_on": {"type": "died", "payload": {"name": "Wolf"}}},
    {"id": "bring", "title": "Bring the pelts", "text": "Five.", "complete_on": _link("gone")},
    {"id": "wait", "title": "Wait", "requirements": {"flags": {"dawn": True}}}], "reward": {"gold": 5, "set_flags": {"wolf_done": True}}}


@pytest.fixture(scope="module")
def game(tmp_path_factory: pytest.TempPathFactory) -> Path:
    from engine.project_scaffold import create_project

    root = Path(tmp_path_factory.mktemp("quests")) / "game"
    create_project(root, "game", "starter")
    rows.room_with(root, PEOPLE)
    return root


@pytest.fixture
def project(game: Path) -> Project:
    opened = Project.open(game, rows.WORLD)
    assert opened is not None
    opened.data[QUESTS] = {"quests": [copy.deepcopy(WOLF)]}
    return opened


@pytest.fixture
def panel(game: Path, monkeypatch: pytest.MonkeyPatch) -> rows.Panel:
    return rows.Panel(game, monkeypatch)


def _quest(project: Project, qid: str = "wolf") -> dict[str, Any]:
    return next(entry for found, _key, entry in ops.quests_of(project.data[QUESTS]) if found == qid)


# --- the operation ------------------------------------------------------------------------------------------------------
@pytest.mark.integration  # (a project scaffolded on disk (Studio's quest forms))
def test_what_finishes_a_step_is_one_thing_and_replaces_what_did(project: Project) -> None:
    project.set_step_done("wolf", "bring", defeated="Bear")
    assert _quest(project)["stages"][1] == {"id": "bring", "title": "Bring the pelts", "text": "Five.",
                                            "complete_on": {"type": "died", "payload": {"name": "Bear"}}}
    project.set_step_done("Wolf Pelts", "Bring the pelts", flags="dawn, dusk")
    assert _quest(project)["stages"][1] == {"id": "bring", "title": "Bring the pelts", "text": "Five.",
                                            "requirements": {"flags": {"dawn": True, "dusk": True}}}
    project.set_step_done("wolf", "bring")
    assert _quest(project)["stages"][1] == {"id": "bring", "title": "Bring the pelts", "text": "Five."}
    assert [ops.done_of(s) for s in _quest(project)["stages"]] == [("defeated", "Wolf"), ("none", None), ("flags", ["dawn"])]
    steps = len(project._undo)
    project.set_step_done("wolf", "bring")
    assert steps == 3 == len(project._undo), "nothing to take away: no undo step"
    for _ in range(3):
        project.undo()
    assert _quest(project) == WOLF


@pytest.mark.integration  # (a project scaffolded on disk (Studio's quest forms))
def test_letting_go_of_the_start_never_makes_the_game_start_the_quest(project: Project) -> None:
    project.set_step_done("wolf", "start")
    assert "start_on_event" not in _quest(project)["stages"][0] and _quest(project)["auto_start"] is False
    assert ops.start_of(_quest(project)) == "answer"
    assert project.quest_warnings("wolf")[0] == "Nothing starts the quest 'Wolf Pelts': link an answer to it, or let it start as the game starts."
    project.undo()
    project.link_answer("hunter", "a", 0, None)  # (the same from the answer's side)
    assert ops.start_of(_quest(project)) == "answer" and project.quest_warnings("wolf")
    project.data[QUESTS]["quests"][0]["auto_start"] = True
    project.set_step_done("wolf", "start")
    assert _quest(project)["auto_start"] is True, "one that starts with the game goes on doing so"


@pytest.mark.integration  # (a project scaffolded on disk (Studio's quest forms))
@pytest.mark.parametrize("step, how, words", [
    ("bring", {"defeated": "Wolf", "flags": ["x"]}, "finished by one thing"), ("start", {"defeated": "Wolf"}, "starts with an answer"),
    ("start", {"flags": "x"}, "starts with an answer"), ("nothing", {}, "no step 'nothing'. Its steps: 'Beat the wolf'"),
    ("bring", {"flags": "two words"}, "can't be a flag name"), ("bring", {"defeated": "a\nb"}, "The name")])
def test_what_cant_finish_a_step_is_refused_in_words(project: Project, step: str, how: dict[str, Any], words: str) -> None:
    with pytest.raises(ops.OpError, match=words):
        project.set_step_done("wolf", step, **how)
    assert _quest(project) == WOLF


@pytest.mark.integration  # (a project scaffolded on disk (Studio's quest forms))
@pytest.mark.parametrize("own", [
    {"complete_on": "entered_zone"}, {"complete_on": {"type": "dialogue_choice", "payload": {"choice_id": "yes", "entity": "Hunter"}}},
    {"complete_when": {"type": "died", "payload": {"name": "Wolf", "room": "x"}}}, {"requirements": {"counters": {"pelts": 5}}},
    {"requirements": {"flags": {"dawn": False}}}, {"complete_on": _link("a"), "requirements": {"flags": {"dawn": True}}},
    {"reqs": {"flags": {"dawn": True}}}, {"complete_on": 5}])
def test_a_step_finished_another_way_is_named_and_never_replaced(project: Project, own: dict[str, Any]) -> None:
    project.data[QUESTS]["quests"][0]["stages"][1] = {"id": "bring", "title": "Bring", **own}
    before = copy.deepcopy(project.data[QUESTS])
    assert ops.done_of(before["quests"][0]["stages"][1]) == ("other", None)
    for how in ({}, {"defeated": "Wolf"}, {"flags": "x"}):
        with pytest.raises(ops.OpError, match="made in the file"):
            project.set_step_done("wolf", "bring", **how)
    assert project.data[QUESTS] == before


@pytest.mark.integration  # (a project scaffolded on disk (Studio's quest forms))
def test_two_steps_of_one_title_are_never_mixed_up(project: Project) -> None:
    project.data[QUESTS]["quests"][0]["stages"] = [{"title": "Go"}, {"title": "Go"}]
    with pytest.raises(ops.OpError, match="2 steps of 'Wolf Pelts' are called 'Go'"):
        project.set_step_done("wolf", "Go", defeated="Wolf")


@pytest.mark.integration  # (a project scaffolded on disk (Studio's quest forms))
def test_an_answer_that_only_finishes_a_step_starts_nothing(project: Project) -> None:
    project.set_step_done("wolf", "start")
    assert "waits for an answer nobody gives any more, in its step 'Bring the pelts'" in project.quest_warnings("wolf")[1]
    project.link_answer("hunter", "a", 1, "wolf", "bring")
    assert len(project.quest_warnings()) == 1 == len(project.quest_warnings("wolf")) and project.quest_warnings("other") == []
    project.link_answer("smith", "a", 0, "wolf")
    assert project.quest_warnings() == []


@pytest.mark.integration  # (a project scaffolded on disk (Studio's quest forms))
@pytest.mark.parametrize("title", ["Start", "start!", "START"])
def test_a_step_called_start_is_a_step_like_any_other(project: Project, title: str) -> None:
    quest = project.add_quest("Errand", steps=[title, "Go"])
    project.link_answer("smith", "a", 0, quest)
    step = _quest(project, quest)["stages"][0]["id"]
    assert step == "start_2"
    project.link_answer("hunter", "a", 1, quest, step)
    assert [starts for _step, starts, _cid in ops.linked_answers(_quest(project, quest))] == [True, False]
    project.set_step_done(quest, step, defeated="Wolf")
    assert ops.done_of(_quest(project, quest)["stages"][0]) == ("defeated", "Wolf")


@pytest.mark.integration  # (a project scaffolded on disk (Studio's quest forms))
def test_a_step_whose_id_is_start_in_the_file_is_never_taken_for_the_quests_start(project: Project) -> None:
    project.data[QUESTS]["quests"][0]["stages"][1]["id"] = "start"
    before = copy.deepcopy(project.data[QUESTS])
    for act in (lambda: project.link_answer("smith", "a", 0, "wolf", "start"), lambda: project.set_step_done("wolf", "start", defeated="Wolf")):
        with pytest.raises(ops.OpError, match="'Bring the pelts' of 'Wolf Pelts' has the id 'start'.*give that step another id"):
            act()
    assert project.data[QUESTS] == before


@pytest.mark.integration  # (a project scaffolded on disk (Studio's quest forms))
def test_a_defeat_of_somebody_who_isnt_there_is_said(project: Project) -> None:
    done = authoring.apply(project, [{"op": "set_step_done", "quest": "wolf", "step": "bring", "defeated": "Bear"}])
    assert "Nobody called 'Bear' can be defeated in any room yet: somebody of that name needs Health." in done["warnings"]


@pytest.mark.integration  # (a project scaffolded on disk (Studio's quest forms))
def test_a_proposal_of_a_new_quest_says_all_of_it(project: Project) -> None:
    before = copy.deepcopy(project.all_documents())
    project.add_quest("Bread", steps=[{"title": "Beat him", "text": "He is strong."}, "Ask", {"title": "Wait", "toast": "Hm"}], gold=7, xp=2,
                      start_flags="bread_on", description="For the baker.")
    project.set_step_done("bread", "beat_him", defeated="Wolf")
    project.set_step_done("bread", "wait", flags="dawn, dusk")
    project.link_answer("smith", "a", 0, "bread", "ask")
    said = authoring.summarize(before, project.all_documents())
    assert said[-10:] == [
        "New quest: Bread", "'Bread': starts with an answer", "'Bread': step 1 'Beat him': 'He is strong.'; done when Wolf is defeated",
        "'Bread': step 2 'Ask': done by the answer 'bread_ask_done'", "'Bread': step 3 'Wait': done when dawn, dusk are set; toast 'Hm'",
        "'Bread': description 'For the baker.'", "'Bread': flags at the start {\"bread_on\": true}", "'Bread': gold 7", "'Bread': xp 2",
        "'Bread': flags at the end {\"bread_done\": true}"], said


@pytest.mark.integration  # (a project scaffolded on disk (Studio's quest forms))
def test_an_ai_finishes_a_step_with_a_defeat_and_hears_what_it_did(project: Project) -> None:
    project.notices = ["said long ago"]
    done = authoring.apply(project, [{"op": "set_step_done", "quest": "wolf", "step": "bring", "defeated": "Wolf"}])
    assert "warnings" not in done and project.take_notices() == [], "what was said before is not this edit's"
    assert ops.done_of(_quest(project)["stages"][1]) == ("defeated", "Wolf")
    said = authoring.apply(project, [{"op": "set_quest", "quest": "wolf", "steps": [{"id": "beat"}]}])["warnings"]
    assert len(said) == 1 and "'Bring the pelts', 'Wait' of the quest 'Wolf Pelts' are gone" in said[0]


@pytest.mark.integration  # (a project scaffolded on disk (Studio's quest forms))
def test_a_person_taken_away_leaves_a_quest_that_waits_for_nobody_and_it_is_said(project: Project) -> None:
    project.set_step_done("wolf", "bring")
    room = project.current
    said = authoring.apply(project, [{"op": "remove_entity", "room": room, "entity_id": "hunter"}])["warnings"]
    assert said == ["The quest 'Wolf Pelts' waits for an answer nobody gives any more, to start: choose another."]


@pytest.mark.integration  # (a project scaffolded on disk (Studio's quest forms))
@pytest.mark.parametrize("by_hand", [False, True])
def test_an_answer_copied_with_its_id_can_be_made_its_own(project: Project, by_hand: bool) -> None:
    if by_hand:
        project.data[QUESTS]["quests"][0]["stages"][0]["start_on_event"] = {"type": "dialogue_choice", "choice_id": "wolf_start"}
    project.edit_scene(lambda s: {**s, "entities": [*s["entities"], _person("miller", {"text": "Me too", "id": "wolf_start"})]})
    project.data[QUESTS]["quests"].append({"id": "bread", "title": "Bread", "auto_start": False, "stages": [{"id": "bake", "title": "Bake"}]})
    with pytest.raises(ops.OpError, match="the quest 'Wolf Pelts' listens to it.*own_id true"):
        project.link_answer("miller", "a", 0, "bread")
    project.link_answer("miller", "a", 0, "bread", own_id=True)
    ids = {a["who"]: a["id"] for a in project.conversation_answers() if a["index"] == 0}
    assert ids["Hunter"] == "wolf_start" and ids["Miller"] == "bread_start"
    assert ops.quests_listening(project.data[QUESTS], "wolf_start") == ["Wolf Pelts"], "it goes on waiting for the Hunter"
    said = project.take_notices()
    assert len(said) == 1 and "'Wolf Pelts' still waits for" in said[0] and "Hunter (answer 'I'll help')" in said[0]


@pytest.mark.integration  # (a project scaffolded on disk (Studio's quest forms))
def test_unlinking_an_answer_two_people_share_says_that_the_other_ends_too(project: Project) -> None:
    project.edit_scene(lambda s: {**s, "entities": [*s["entities"], _person("miller", {"text": "Me too", "id": "wolf_start"})]})
    project.link_answer("miller", "a", 0, None)
    said = project.take_notices()
    assert ops.quests_listening(project.data[QUESTS], "wolf_start") == [] and len(said) == 1
    assert "Hunter (answer 'I'll help') had the same id, so it does nothing for the quest any more either." in said[0]


@pytest.mark.integration  # (a project scaffolded on disk (Studio's quest forms))
def test_every_answer_is_found_with_its_place(project: Project) -> None:
    room = project.current
    found = [(a["room"], a["entity_id"], a["who"], a["node_id"], a["index"], a["text"], a["id"]) for a in project.conversation_answers()]
    assert found[-3:] == [(room, "hunter", "Hunter", "a", 0, "I'll help", "wolf_start"), (room, "hunter", "Hunter", "a", 1, "Here", None),
                          (room, "smith", "Smith", "a", 0, "Yes", None)]


# --- the panel ------------------------------------------------------------------------------------------------------------
def _odd_quests(value: Any) -> dict[str, Any]:
    """A quests file with ``value`` in every place the panel reads: what is odd, by a name."""
    out: dict[str, Any] = {field: {**WOLF, field: value} for field in ("title", "description", "stages", "reward", "auto_start", "start_flags",
                                                                       "requires_flags", "extra")}
    out |= {f"reward {field}": {**WOLF, "reward": {"gold": 5, field: value}} for field in ("gold", "xp", "set_flags", "items")}
    first = WOLF["stages"][0]
    out |= {f"step {field}": {**WOLF, "stages": [{**first, field: value}, *WOLF["stages"][1:]]} for field in (
        "id", "title", "text", "start_on_event", "complete_on", "requirements", "complete_when", "emit_events_on_complete")}
    out["a step"] = {**WOLF, "stages": [first, value]}
    out |= {f"{field} {key}": {**WOLF, "stages": [{**first, field: {"type": "dialogue_choice", "payload": {"choice_id": "wolf_start"}, key: value}}]}
            for field in ("start_on_event", "complete_on") for key in ("type", "payload", "more")}
    return out


def _views(panel: rows.Panel, step: Any) -> None:
    forms = panel.studio.quest_forms
    vars(panel.studio).update(panel="quest", expanded="quest_more")
    vars(forms).update(quest="wolf", pack=None, step=step, flag_step=False, asking=None, refused=None, pick=None)
    panel.build()


@pytest.mark.integration  # (a project scaffolded on disk (Studio's quest forms))
@needs_gui
@pytest.mark.parametrize("form", ["list", "object"])
@pytest.mark.parametrize("value", ODD, ids=[repr(v)[:28] for v in ODD])
def test_a_quest_opens_whatever_its_file_holds_and_looking_changes_nothing(panel: rows.Panel, value: Any, form: str) -> None:
    for what, quest in _odd_quests(value).items():
        doc = {"quests": [quest] if form == "list" else {"wolf": quest}}
        panel.project.data[QUESTS] = copy.deepcopy(doc)
        for step in (0, 1):
            try:
                _views(panel, step)
                panel.select("hunter", "dialogue")
                panel.studio.dlg_line, panel.studio.dlg_choice = "a", 0
                panel.build()
            except Exception as err:  # noqa: BLE001  (named with what was odd)
                raise AssertionError(f"{what} = {value!r}: {type(err).__name__}: {err}") from err
        assert "    Quest" in panel.words and panel.project.data[QUESTS] == doc and not panel.project.can_undo(), what


@pytest.mark.integration  # (hundreds of edits: 15 s each)
@needs_gui
@pytest.mark.parametrize("value", [None, [None]], ids=repr)
def test_every_button_and_box_of_a_quest_works_or_says_why_not(panel: rows.Panel, value: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    project, studio = panel.project, panel.studio
    monkeypatch.setattr(ops, "_checked", lambda before, after: after)
    room = project.scenes.get(project.current) or project.scene()
    for what, quest in _odd_quests(value).items():
        doc = {"quests": [quest]}
        for step in (0, 1):
            acts: list[Any] = [None]
            while acts:
                at = acts.pop()
                project.data[QUESTS], project.scenes[project.current] = copy.deepcopy(doc), room
                _views(panel, step)
                if at is None:
                    acts = [*range(len(panel.buttons)), *((key, typed) for key in panel.boxes for typed in ("3", "x", "a b", ""))]
                    continue
                name = panel.buttons[at][0] if isinstance(at, int) else at
                try:
                    if isinstance(at, int):
                        panel.buttons[at][1]()
                        if studio.panel == "quest_pick" and name != "< Quests":  # (a list: its first line taken)
                            studio.quest_forms.query = "e"
                            studio.quest_forms.take_first()
                        for text, act in list(panel.buttons):
                            if text in ("Take it out", "Delete it") and studio.quest_forms.asking is not None:
                                act()
                    else:
                        panel.boxes[at[0]][1](at[1])
                    panel.build()
                except Exception as err:  # noqa: BLE001  (named with what was clicked)
                    raise AssertionError(f"{what} = {value!r}: {name!r}: {type(err).__name__}: {err}") from err
                if project.data[QUESTS] != doc:
                    project.undo()
                    assert project.data[QUESTS] == doc, f"{what} = {value!r}: {name!r} was more than one undo step"
        project._undo.clear()
        project._redo.clear()


@pytest.mark.integration  # (a project scaffolded on disk (Studio's quest forms))
@needs_gui
def test_a_quests_file_that_cant_be_read_is_said_and_never_written_over(game: Path, panel: rows.Panel) -> None:
    file = game / QUESTS
    held = file.read_bytes() if file.exists() else None
    try:
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("{ not json", encoding="utf-8")
        panel.project.data.pop(QUESTS, None)
        panel.studio.quest_forms.open_quests()
        assert any("quests.json" in t for t in panel.words) and not any(t.startswith("No quests yet") for t in panel.words)
        next(act for text, act in panel.buttons if text == "+ New quest")()
        panel.studio.quest_forms.new.update(title="A", step="B")
        panel.build()
        next(act for text, act in panel.buttons if text == "Make it")()
        assert not panel.studio.message_ok and "quests.json" in panel.studio.message
    finally:
        assert file.read_text(encoding="utf-8") == "{ not json"
        file.write_bytes(held) if held is not None else file.unlink()


def _click(panel: rows.Panel, text: str) -> None:
    next(act for found, act in panel.buttons if found == text)()


@pytest.mark.integration  # (a project scaffolded on disk (Studio's quest forms))
@needs_gui
def test_a_start_made_by_hand_keeps_its_step_first(panel: rows.Panel) -> None:
    panel.project.data[QUESTS] = {"quests": [copy.deepcopy(WOLF)]}
    panel.project.data[QUESTS]["quests"][0]["stages"][0]["start_on_event"] = {"type": "entered_zone", "payload": {"zone": "wood"}}
    before, forms = copy.deepcopy(panel.project.data[QUESTS]), panel.studio.quest_forms
    forms.open_quest("wolf")
    forms._open_step(0)
    _click(panel, "Down")
    words = "'Beat the wolf' starts in a way of its own (made in the file, kept as it is), so another step can't be the first."
    assert words in panel.words and panel.project.data[QUESTS] == before


@pytest.mark.integration  # (a project scaffolded on disk (Studio's quest forms))
@needs_gui
def test_nobody_is_said_to_be_nowhere_while_a_room_cant_be_read(panel: rows.Panel, monkeypatch: pytest.MonkeyPatch) -> None:
    panel.project.data[QUESTS] = {"quests": [copy.deepcopy(WOLF)]}
    panel.project.data[QUESTS]["quests"][0]["stages"][0]["complete_on"]["payload"]["name"] = "Troll"
    forms = panel.studio.quest_forms
    cave = panel.project.add_room("Cave")
    for broken, more in ([], ""), ([cave], " that can be read"):
        monkeypatch.setattr(panel.project, "unreadable_rooms", lambda broken=broken: broken)
        forms.open_quest("wolf")
        forms._open_step(0)
        assert f"Nobody called Troll can be defeated in any room{more}." in panel.words
        forms._open_step(1)
        assert any(t == f"An answer that isn't in any room{more}" for t in panel.words) and "2. Bring the pelts (answer not found)" in panel.words
        assert any("nobody gives any more" in t for t in panel.words) != bool(broken)


@pytest.mark.integration  # (a project scaffolded on disk (Studio's quest forms))
@needs_gui
def test_an_item_as_pay_is_spoken_of_only_where_an_answer_ends_the_quest(panel: rows.Panel) -> None:
    panel.project.data[QUESTS] = {"quests": [copy.deepcopy(WOLF)]}
    panel.studio.quest_forms.open_quest("wolf")
    assert not any(t.startswith("An item too?") for t in panel.words), "a flag ends it"
    panel.project.link_answer("smith", "a", 0, "wolf", "bring")
    panel.project.set_quest("wolf", steps=[{"id": "beat"}, {"id": "bring"}])
    panel.build()
    assert any(t.startswith("An item too?") for t in panel.words)


@pytest.mark.integration  # (a project scaffolded on disk (Studio's quest forms))
@needs_gui
def test_two_quests_of_one_title_are_told_apart_and_an_answer_says_what_it_gives_up(panel: rows.Panel) -> None:
    project = panel.project
    project.data[QUESTS] = {"quests": []}
    for _ in range(2):
        project.link_answer("smith", "a", 0, project.add_quest("Bread", steps=["Bake"]))
    panel.select("smith", "dialogue")
    panel.studio.dlg_line, panel.studio.dlg_choice = "a", 0
    panel.build()
    assert "Starts Bread (bread_2)" in panel.words
    _click(panel, "Starts Bread (bread_2)")
    assert {"Starts Bread (bread)", "This answer no longer starts Bread (bread_2) then."} <= set(panel.words)
    assert {words for words, _name in panel.studio.quest_forms.flag_words()} >= {"Bread (bread) is started", "Bread (bread_2) is finished"}


@pytest.mark.integration  # (a project scaffolded on disk (Studio's quest forms))
@needs_gui
def test_what_finishes_a_step_is_changed_from_one_kind_to_another_in_one_undo_step(panel: rows.Panel) -> None:
    project, forms = panel.project, panel.studio.quest_forms
    project.data[QUESTS] = {"quests": [copy.deepcopy(WOLF)]}
    forms.open_quest("wolf")

    def done() -> tuple[str, Any]:
        return ops.done_of(_quest(project)["stages"][0])

    def pick(kind: str, words: str) -> None:
        _click(panel, kind)
        forms.query = words
        forms.take_first()

    forms._open_step(0)
    pick("An answer", "yes")
    assert done() == ("answer", "wolf_beat_done") and len(project._undo) == 1, "the defeat went as the answer came"
    pick("A defeat", "wolf")
    assert done() == ("defeated", "Wolf")
    _click(panel, "A flag is set")
    assert done() == ("defeated", "Wolf"), "nothing changes before a flag is named"
    panel.boxes["quest_done_flags"][1]("dawn")
    assert done() == ("flags", ["dawn"]) and len(project._undo) == 3
    pick("An answer", "yes")
    assert done()[0] == "answer"
    for _ in range(4):
        project.undo()
    assert _quest(project) == WOLF


@pytest.mark.integration  # (a project scaffolded on disk (Studio's quest forms))
@needs_gui
def test_an_answer_shared_with_another_person_is_asked_about_first(panel: rows.Panel) -> None:
    project, forms = panel.project, panel.studio.quest_forms
    project.data[QUESTS] = {"quests": [copy.deepcopy(WOLF), {
        "id": "bread", "title": "Bread", "auto_start": False, "stages": [{"id": "bake", "title": "Bake"}]}]}
    project.edit_scene(lambda s: {**s, "entities": [*s["entities"], _person("miller", {"text": "Me too", "id": "wolf_start"})]})
    before = copy.deepcopy(project.data[QUESTS])
    forms.open_quest("bread")
    _click(panel, "Choose the answer...")
    forms.query = "me too"
    forms.take_first()
    assert any("and Wolf Pelts waits for it. Make this one an answer of its own?" in t for t in panel.words) and project.data[QUESTS] == before
    _click(panel, "Leave it as it is")
    assert forms.asking is None and panel.studio.panel == "quest" and project.data[QUESTS] == before
    forms._choose_start()
    forms.query = "me too"
    forms.take_first()
    _click(panel, "Make it its own")
    assert [u["id"] for u in project.conversation_answers() if u["who"] in ("Hunter", "Miller")] == ["wolf_start", None, "bread_start"]
    assert any("still waits for" in t for t in panel.words)
    project.undo()
    assert project.data[QUESTS] == before


@pytest.mark.integration  # (a project scaffolded on disk (Studio's quest forms))
@needs_gui
def test_a_packs_quests_are_shown_and_not_changed(game: Path, panel: rows.Panel) -> None:
    folder = game / "packs" / "harbour" / "assets" / "data"
    folder.mkdir(parents=True)
    try:
        (folder / "quests.json").write_text(json.dumps({"quests": [{**WOLF, "id": "sea", "title": "By the Sea"}]}), encoding="utf-8")
        panel.project.data[QUESTS] = {"quests": [copy.deepcopy(WOLF)]}
        panel.studio.quest_forms.open_quests()
        assert [t for t, _a in panel.buttons][-2:] == ["Wolf Pelts", "By the Sea (from the pack harbour)"]
        panel.buttons[-1][1]()
        assert "It comes from the pack harbour: Mesh shows it, and doesn't change a pack's quests." in panel.words
        assert [t for t, _a in panel.buttons][-1] == "< Quests" and panel.boxes == {}
        assert "1. Beat the wolf (Wolf defeated)" in panel.words
    finally:
        (folder / "quests.json").unlink()
        for empty in (folder, folder.parent, folder.parent.parent):
            empty.rmdir()


@pytest.mark.integration  # (a project scaffolded on disk (Studio's quest forms))
@needs_gui
def test_things_of_one_long_name_and_flags_a_quest_sets_are_told_apart(panel: rows.Panel) -> None:
    from engine.project_data import ITEMS

    project, studio = panel.project, panel.studio
    name = "A very long name of a sword that nobody can read"
    project.data[ITEMS] = {"items": [{"id": "first", "name": name}, {"id": "second", "name": name}]}
    studio.item_forms.open_items()
    assert [t[-9:] for t, _a in panel.buttons][-2:] == ["\u2026 (first)", " (second)"] and all(len(t) <= 40 for t in panel.words)
    project.data[QUESTS] = {"quests": [copy.deepcopy(WOLF)]}
    project.edit_scene(lambda s: ops.set_show_when(s, "smith", ["wolf_started", "night"], []))
    studio.quest_forms.pick_flag("", lambda text: None, "box")
    assert [t for t, _a in panel.buttons][-4:] == ["night", "Wolf Pelts is started", "Wolf Pelts is finished", "New flag... (type it in the box)"]
