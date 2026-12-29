"""The "bring me something" recipe (``add_errand``): one edit makes the quest, the conversation and its pay, as ordinary lines
to rewrite; what a person said before stays reachable. The panel's form of it without a window (tests/_studio_rows.py). Played, with
real clicks: tests/test_studio_quests_panel_gpu.py."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest

from engine import authoring
from engine import project_ops as ops
from engine.project_data import ITEMS, QUESTS
from engine.studio_project import Project
from tests import _studio_rows as rows
from tests.test_studio_quests import _click, needs_gui

pytestmark = pytest.mark.fast
PEOPLE: list[dict[str, Any]] = [
    {"id": "new", "name": "Hunter", "x": 90, "y": 90, "tag": "npc"},
    {"id": "old", "name": "Smith", "x": 190, "y": 90, "tag": "npc", "behaviours": ["Dialogue"], "behaviour_config": {"Dialogue": {"dialogue": {
        "speaker": "Smith", "start": "root", "starts": [{"node": "late", "require_flags": ["night"]}],
        "nodes": {"root": {"text": "Hot work.", "next": "more"}, "more": {"text": "Very hot."}, "late": {"text": "I sleep."}}}}}},
    {"id": "lines", "name": "Miller", "x": 290, "y": 90, "behaviours": ["Dialogue"], "behaviour_config": {"Dialogue": {"dialogue_lines": ["One.", "Two."]}}}]


@pytest.fixture(scope="module")
def game(tmp_path_factory: pytest.TempPathFactory) -> Path:
    from engine.project_scaffold import create_project

    root = Path(tmp_path_factory.mktemp("errand")) / "game"
    create_project(root, "game", "starter")
    rows.room_with(root, PEOPLE)
    return root


@pytest.fixture
def project(game: Path) -> Project:
    opened = Project.open(game, rows.WORLD)
    assert opened is not None
    opened.add_item("Wolf Pelt")
    return opened


def _talk(project: Project, who: str) -> dict[str, Any]:
    return ops.conversation(ops.find_entity(project.scene(), who))


def _all(project: Project) -> Any:
    return copy.deepcopy((project.scene(), project.data_document(QUESTS), project.data_document(ITEMS)))


def test_somebody_with_nothing_to_say_asks_waits_and_thanks(project: Project) -> None:
    before, steps = _all(project), len(project._undo)
    quest = project.add_errand("new", "Wolf Pelt", 5, "rusty_sword", gold=20)
    assert quest == "bring_5_x_wolf_pelt" and len(project._undo) == steps + 1
    talk = _talk(project, "new")
    lines = [(talk["nodes"][n]["text"], [c["text"] for c in talk["nodes"][n].get("choices") or []]) for n in ops.line_order(talk["nodes"])]
    assert lines == [("Can you bring me 5 x Wolf Pelt? I'll give you Rusty Sword and 20 gold.", ["I'll do it", "Not now"]),
                     ("Do you have 5 x Wolf Pelt?", ["Here you are", "Not yet"]), ("Thank you!", [])]
    gives = talk["nodes"]["line_2"]["choices"][0]
    assert (gives["take_item"], gives["give_item"], gives["next"]) == ([{"id": "wolf_pelt", "count": 5}], ["rusty_sword"], "line_3")
    assert talk["starts"] == [{"node": "line_3", "require_flags": [f"{quest}_done"], "forbid_flags": []},
                              {"node": "line_2", "require_flags": [f"{quest}_started"], "forbid_flags": []}] and talk["start"] == "root"
    entry = ops.find_quest(project.data_document(QUESTS), quest)[2]
    assert entry["title"] == "Bring 5 x Wolf Pelt" and entry["reward"]["gold"] == 20 and entry["stages"][0]["text"] == "Bring 5 x Wolf Pelt to Hunter."
    assert [starts for _step, starts, _cid in ops.linked_answers(entry)] == [True, False]
    assert not talk["once"] and project.quest_warnings() == [] and project.item_warnings() == [] and project.take_notices() == []
    project.undo()
    assert _all(project) == before


@pytest.mark.parametrize("who, first", [("old", "root"), ("lines", "line_1")])
def test_what_somebody_said_before_stays_and_is_led_to(project: Project, who: str, first: str) -> None:
    before = _talk(project, who)
    project.add_errand(who, "old_key")
    talk = _talk(project, who)
    assert talk["start"] == first and {n: v for n, v in talk["nodes"].items() if n in before["nodes"]} == before["nodes"]
    assert [talk["nodes"][n]["text"] for n in ops.line_order(talk["nodes"])][:len(before["legacy_lines"])] == before["legacy_lines"]
    by_text = {node["text"]: (n, node) for n, node in talk["nodes"].items()}
    (ask, asks), (waits, waiting) = by_text["Can you bring me Old Key?"], by_text["Do you have Old Key?"]
    assert asks["choices"][1] == {"text": "Not now", "next": first} and waiting["choices"][1] == {"text": "Not yet", "next": first}
    assert [rule["node"] for rule in talk["starts"]] == [waits, ask, *(r["node"] for r in before["starts"])]
    assert "give_item" not in waiting["choices"][0] and "reward" in ops.find_quest(project.data_document(QUESTS), "bring_old_key")[2]
    assert len(project.take_notices()) == 1, "that they can be talked to again is said"


@pytest.mark.parametrize("who", ["new", "old"])
def test_a_second_errand_of_one_person_comes_after_the_first(project: Project, who: str) -> None:
    from engine.studio_inspector import InspectorMixin

    one, two = project.add_errand(who, "Wolf Pelt"), project.add_errand(who, "old_key")
    talk = _talk(project, who)

    def says(*flags: str) -> tuple[str, list[str]]:
        node = talk["nodes"][InspectorMixin._preview_opening(talk, set(flags))]
        after = [talk["nodes"][c["next"]]["text"] if c.get("next") else "" for c in node.get("choices") or []]
        return node["text"], after[-1:]

    rest = ["Hot work."] if who == "old" else [""]
    began, ended, began2, ended2 = f"{one}_started", f"{one}_done", f"{two}_started", f"{two}_done"
    assert says() == ("Can you bring me Wolf Pelt?", rest) and says(began) == ("Do you have Wolf Pelt?", rest)
    assert says(began, ended) == ("Can you bring me Old Key?", rest) and says(began, ended, began2) == ("Do you have Old Key?", rest)
    assert says(began, ended, began2, ended2)[0] == ("Hot work." if who == "old" else "Thank you!")


@pytest.mark.parametrize("how, words", [
    ({"entity_id": "nobody"}, "nobody"), ({"item": "gone"}, "no item 'gone'"), ({"give": "gone"}, "no item 'gone'"),
    ({"count": 0}, "whole number from 1"), ({"count": 2.5}, "whole number from 1"), ({"count": True}, "whole number from 1"),
    ({"item": "rusty_sword", "count": 3}, "Only 1 Rusty Sword can be carried, not 3"), ({"gold": -1}, "below 0"), ({"gold": "x"}, "number"),
    ({"title": " "}, "needs a title"), ({"room": "moon"}, "no room 'moon'")])
def test_what_cant_work_is_refused_and_nothing_is_changed(project: Project, how: dict[str, Any], words: str) -> None:
    before, steps = _all(project), len(project._undo)
    with pytest.raises(ops.OpError, match=words):
        project.add_errand(**{"entity_id": "new", "item": "Wolf Pelt", **how})
    assert _all(project) == before and len(project._undo) == steps and project.notices == []


def test_the_player_isnt_asked_by_the_player(project: Project) -> None:
    hero = next(e["id"] for e in project.scene()["entities"] if e.get("tag") == "player")
    with pytest.raises(ops.OpError, match="choose somebody else"):
        project.add_errand(hero, "Wolf Pelt")


def test_an_ai_makes_one_with_a_name_and_a_new_item(project: Project) -> None:
    done = authoring.apply(project, [{"op": "add_item", "name": "Berry"}, {"op": "add_errand", "entity_id": "new", "item": "@0", "count": 3}])
    assert done["created"] == {0: "berry", 1: "bring_3_x_berry"} and "warnings" not in done
    lines = authoring.quests(project)[-1]["answers"]
    assert [(a["who"], a["text"], a["starts"]) for a in lines] == [("Hunter", "I'll do it", True), ("Hunter", "Here you are", False)]


# --- the panel's form -----------------------------------------------------------------------------------------------------
@pytest.fixture
def panel(game: Path, monkeypatch: pytest.MonkeyPatch) -> rows.Panel:
    made = rows.Panel(game, monkeypatch)
    made.project.add_item("Wolf Pelt")
    return made


def _open(panel: rows.Panel) -> None:
    panel.studio.quest_forms.open_quests()
    _click(panel, "Bring me something...")


@needs_gui
def test_the_form_says_what_is_missing_and_makes_it_in_one_undo_step(panel: rows.Panel) -> None:
    project, studio = panel.project, panel.studio
    before, steps = _all(project), len(project._undo)

    def refused(words: str) -> None:
        _click(panel, "Make it")
        assert any(words in t for t in panel.words) and studio.message.startswith(words[:20]) and studio.panel == "errand", panel.words
        assert _all(project) == before

    _open(panel)
    refused("Choose who asks for it.")
    panel.buttons[1 if panel.buttons[0][0] != "Choose..." else 0][1]()
    assert {"Hunter, Start", "Smith, Start", "Miller, Start"} <= {t for t, _a in panel.buttons} and not any(t.startswith("Player") for t, _a in panel.buttons)
    _click(panel, "Hunter, Start")
    refused("Choose what they want.")
    _click(panel, "Choose...")
    studio.item_forms.query = "pelt"
    studio.item_forms.take_first()
    for typed, words in (("five", "How many must be a whole number, like 5."), ("0", "How many Wolf Pelt must be a whole number from 1, not 0."),
                         ("500", "Only 99 Wolf Pelt can be carried, not 500.")):
        panel.boxes["errand_count"][1](typed)
        refused(words)
    panel.boxes["errand_count"][1]("5")
    panel.boxes["errand_gold"][1]("-3")
    refused("Gold can't be below 0")
    panel.boxes["errand_gold"][1]("20")
    assert studio.message_ok and not any("below 0" in w for w in panel.words), "said until something else is typed"
    _click(panel, "+ Item")
    studio.item_forms.query = "rusty"
    studio.item_forms.take_first()
    _click(panel, "Make it")
    assert studio.panel == "quest" and studio.quest_forms.quest == "bring_5_x_wolf_pelt" and len(project._undo) == steps + 1
    assert "Can you bring me 5 x Wolf Pelt? I'll give you Rusty Sword and 20 gold." in str(project.scene())
    project.undo()
    assert _all(project) == before


@needs_gui
def test_the_person_selected_is_the_one_who_asks_and_leaving_makes_nothing(panel: rows.Panel) -> None:
    panel.select("old", "dialogue")
    steps = len(panel.project._undo)
    _open(panel)
    assert "Smith, Start" in panel.words
    panel.studio.quest_forms.leave()
    assert panel.studio.quest_forms.listing() and len(panel.project._undo) == steps


@needs_gui
def test_odd_people_and_items_end_nothing(panel: rows.Panel) -> None:
    from tests.test_studio_odd_files import ODD, _talks

    project = panel.project
    room = project.scene()
    for value in ODD:
        for what, entity in {**_talks(value), "name": {"name": value}, "tag": {"tag": value}}.items():
            whole = {"id": "odd", "name": "Odd", "x": 1, "y": 1, "tag": "npc", **copy.deepcopy(entity)}
            project.scenes[project.current] = {**room, "entities": [*room["entities"], whole]}
            before = copy.deepcopy(whole)
            panel.studio.panel = "inspect"
            _open(panel)
            try:
                project.add_errand("odd", "Wolf Pelt")
            except ops.OpError:
                assert ops.find_entity(project.scene(), "odd") == before, f"{what} = {value!r}: refused, and changed all the same"
