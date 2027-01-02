"""The "bring me something" recipe (``add_errand``): one edit makes the quest, the conversation and its pay, as ordinary lines
to rewrite; what a person said before stays reachable. The panel's form of it without a window (tests/_studio_rows.py). Played, with
real clicks: tests/test_studio_quests_panel_gpu.py."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from engine import authoring
from engine import project_ops as ops
from engine.project_data import ITEMS, QUESTS
from engine.studio_project import Project
from tests import _studio_rows as rows
from tests.test_studio_quests import _click, needs_gui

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


@pytest.mark.integration  # (a project scaffolded on disk (Studio's errand forms))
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
    assert talk["starts"] == [{"node": "line_2", "require_flags": [f"{quest}_started"], "forbid_flags": [f"{quest}_done"]},
                              {"node": "line_3", "require_flags": [f"{quest}_done"], "forbid_flags": []}] and talk["start"] == "root"
    entry = ops.find_quest(project.data_document(QUESTS), quest)[2]
    assert entry["title"] == "Bring 5 x Wolf Pelt" and entry["reward"]["gold"] == 20 and entry["stages"][0]["text"] == "Bring 5 x Wolf Pelt to Hunter."
    assert [starts for _step, starts, _cid in ops.linked_answers(entry)] == [True, False]
    assert not talk["once"] and project.quest_warnings() == [] and project.item_warnings() == [] and project.take_notices() == []
    project.undo()
    assert _all(project) == before


@pytest.mark.integration  # (a project scaffolded on disk (Studio's errand forms))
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
    said = project.take_notices()
    assert ("Until this is done, Smith doesn't open with 'I sleep.'." in said) == (who == "old")
    assert said[-1].startswith(f"{ops.find_entity(project.scene(), who)['name']} can be talked to again and again now")


@pytest.mark.integration  # (a project scaffolded on disk (Studio's errand forms))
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


PARCEL = {"id": "parcel", "title": "Parcel", "auto_start": True, "start_flags": {"parcel_on": True}, "stages": [
    {"id": "go", "title": "To the smith", "complete_on": {"type": "dialogue_choice", "payload": {"choice_id": "from_hunter"}}}]}


def _smith(**rule: Any) -> dict[str, Any]:
    return {"id": "smith", "name": "Smith", "x": 90, "y": 190, "behaviours": ["Dialogue"], "behaviour_config": {"Dialogue": {"dialogue": {
        "start": "root", "starts": [{"node": "late", "require_flags": ["night"]}, {"node": "came", **rule}, {"node": "fire", "require_flags": ["fire"]}],
        "nodes": {
            "root": {"text": "Hot work.", "choices": [{"text": "Thirsty", "give_item": "healing_potion", "inc_counters": {"gold": 50}}, {"text": "Bye"},
                                                      {"text": "Shout", "event": "shout", "once": True}]},
            "came": {"text": "You come from the hunter?", "choices": [{"text": "Yes", "id": "from_hunter", "give_item": "rusty_sword"}]},
            "late": {"text": "I sleep."}, "fire": {"text": "The mill burns!"}}}}}}


@pytest.mark.integration  # (a project scaffolded on disk (Studio's errand forms))
def test_an_opening_a_quest_waits_for_stays_before_the_errand_and_the_others_are_named(project: Project) -> None:
    project.data[QUESTS] = {"quests": [copy.deepcopy(PARCEL)]}
    project.edit_scene(lambda s: {**s, "entities": [*s["entities"], _smith(require_flags=["parcel_on"])]})
    project.add_errand("smith", "rusty_sword")
    talk = _talk(project, "smith")
    texts = [talk["nodes"][rule["node"]]["text"] for rule in talk["starts"]]
    assert texts == ["I sleep.", "You come from the hunter?", "Do you have Rusty Sword?", "Can you bring me Rusty Sword?", "The mill burns!"]
    said = project.take_notices()
    assert said[:2] == ["Smith opens with 'I sleep.' or 'You come from the hunter?' first, where that applies: a quest waits for an answer there.",
                        "Until this is done, Smith doesn't open with 'The mill burns!'."]


@pytest.mark.integration  # (a project scaffolded on disk (Studio's errand forms))
@pytest.mark.parametrize("ends", [False, True])
def test_an_opening_that_goes_on_after_its_quest_hides_the_errand_and_the_way_out_is_said(project: Project, ends: bool) -> None:
    project.data[QUESTS] = {"quests": [{**copy.deepcopy(PARCEL), "reward": {"set_flags": {"parcel_off": True}}}]}
    rule = {"require_flags": ["parcel_on"], **({"forbid_flags": ["parcel_off"]} if ends else {})}
    project.edit_scene(lambda s: {**s, "entities": [*s["entities"], _smith(**rule)]})
    project.add_errand("smith", "rusty_sword")
    said = project.take_notices()
    never = ("Once 'Parcel' is taken, Smith always opens with 'You come from the hunter?', also when it is done, and never asks for this. "
             'Pick "Parcel is finished" under "and not set" of that opening.')
    assert (never in said) != ends
    assert any(n.startswith("Smith opens with 'I sleep.' or 'You come from") for n in said) == ends
    assert any(n.startswith("Smith opens with 'I sleep.' first") for n in said) != ends


@pytest.mark.integration  # (a project scaffolded on disk (Studio's errand forms))
def test_a_quest_made_by_hand_that_takes_nothing_keeps_its_lines(project: Project) -> None:
    hunter = {"id": "careful", "name": "Al", "x": 1, "y": 9, "behaviours": ["Dialogue"], "behaviour_config": {"Dialogue": {"once": False, "dialogue": {
        "start": "root", "starts": [{"node": "back", "require_flags": ["wolf_started"], "forbid_flags": ["wolf_done"]}], "nodes": {
            "root": {"text": "Will you help?", "choices": [{"text": "Yes"}, {"text": "No"}]},
            "back": {"text": "Is the wolf dead?", "choices": [{"text": "It is"}, {"text": "Not yet"}]}}}}}}
    project.edit_scene(lambda s: {**s, "entities": [*s["entities"], hunter]})
    quest = project.add_quest("Wolf", steps=["Beat it"])
    project.link_answer("careful", "root", 0, quest)
    project.link_answer("careful", "back", 0, quest, "beat_it")
    before = _talk(project, "careful")
    errand = project.errand_of(quest)
    assert (errand.started, errand.done, errand.made) == (["wolf_started"], ["wolf_done"], {})
    project.remove_quest(quest, unlink=True)
    assert _talk(project, "careful") == before


@pytest.mark.integration  # (a project scaffolded on disk (Studio's errand forms))
def test_an_opening_that_always_applies_would_hide_the_errand_and_is_refused(project: Project) -> None:
    project.data[QUESTS] = {"quests": [copy.deepcopy(PARCEL)]}
    project.edit_scene(lambda s: {**s, "entities": [*s["entities"], _smith()]})
    before = _all(project)
    with pytest.raises(ops.OpError, match="Smith always opens with 'You come from the hunter.', so this would never be asked"):
        project.add_errand("smith", "rusty_sword")
    assert _all(project) == before


@pytest.mark.integration  # (a project scaffolded on disk (Studio's errand forms))
def test_what_was_given_once_is_still_given_once(project: Project) -> None:
    project.edit_scene(lambda s: {**s, "entities": [*s["entities"], _smith(require_flags=["parcel_on"])]})
    project.add_errand("smith", "Wolf Pelt")
    root, talk = _talk(project, "smith")["nodes"]["root"]["choices"], _talk(project, "smith")
    assert [bool(c.get("once")) for c in root] == [True, False, True] and not talk["once"]
    waits = next(node for node in talk["nodes"].values() if node["text"] == "Do you have Wolf Pelt?")
    assert not waits["choices"][0].get("once"), "the errand's own answers are asked for as often as they come"
    assert "What Smith gave once is still given once: 'Thirsty', 'Yes' are \"Choice once\" now." in project.take_notices()[-1]


@pytest.mark.integration  # (a project scaffolded on disk (Studio's errand forms))
def test_only_once_kept_with_the_lines_goes_off_too(project: Project) -> None:
    from engine.behaviours.dialogue import Dialogue

    smith = _smith(require_flags=["x"])
    smith["behaviour_config"]["Dialogue"]["dialogue"]["once"] = True
    project.edit_scene(lambda s: {**s, "entities": [*s["entities"], smith]})
    project.add_errand("smith", "Wolf Pelt")
    assert Dialogue.heard(ops.find_entity(project.scene(), "smith")["behaviour_config"]["Dialogue"], "Smith") == (True, False)


@pytest.mark.integration  # (a project scaffolded on disk (Studio's errand forms))
@pytest.mark.parametrize("form", [
    {"behaviours": [{"type": "Dialogue", "params": {"dialogue_lines": ["From params."]}}]},
    {"behaviours": ["Dialogue"], "behaviour_config": {"Dialogue": {"dialogue_text": "Hot work."}}},
    {"behaviours": ["Dialogue"], "behaviour_config": {"Dialogue": {"dialogue": {"lines": ["One.", "Two."]}}}},
    {"behaviours": ["Dialogue"], "behaviour_config": {"Dialogue": {"dialogue": ["One.", "Two."]}}},
    {"behaviours": ["Dialogue"], "dialogue_text": "On the object."},
    {"behaviours": ["Dialogue"], "behaviour_config": {"Dialogue": {"dialogue": {"nodes": [{"id": "a", "text": "Listed."}]}}}}])
def test_words_mesh_cant_change_are_never_lost(project: Project, form: dict[str, Any]) -> None:
    project.edit_scene(lambda s: {**s, "entities": [*s["entities"], {"id": "odd", "name": "Al", "x": 1, "y": 1, "tag": "npc", **form}]})
    before = _all(project)
    with pytest.raises(ops.OpError, match="made in the file in a way Mesh can't change without losing it"):
        project.add_errand("odd", "Wolf Pelt")
    assert _all(project) == before


@pytest.mark.integration  # (a project scaffolded on disk (Studio's errand forms))
def test_somebody_made_from_a_template_keeps_what_the_template_says(project: Project) -> None:
    from engine.paths import project_content_roots, using_content_roots
    from engine.prefabs import get_prefab_manager, with_prefab

    file = project.root / "assets" / "prefabs.json"
    held = file.read_bytes()
    talks = {"id": "smith_kind", "display_name": "Smith", "tags": [], "entity": {
        "name": "Smith", "tag": "npc", "behaviours": ["Dialogue", "Health"], "behaviour_config": {
        "Health": {"max_hp": 7}, "Dialogue": {"once": False, "dialogue": {"start": "root", "nodes": {"root": {"text": "Hot work."}}}}}}}
    try:
        old = {"id": "old_kind", "display_name": "Old", "tags": [], "entity": {"name": "Old", "behaviours": ["Dialogue"], "behaviour_config": {
            "Dialogue": {"dialogue_text": "Listen."}}}}
        file.write_text(json.dumps([*json.loads(held), talks, old]), encoding="utf-8")
        with using_content_roots(project_content_roots(project.root)):
            get_prefab_manager().load(force=True)
            project.edit_scene(lambda s: {**s, "entities": [*s["entities"], {"id": "made", "prefab_id": "smith_kind", "x": 1, "y": 1},
                                                            {"id": "listen", "prefab_id": "old_kind", "x": 9, "y": 1}]})
            with pytest.raises(ops.OpError, match="What Old says is made in the file"):
                project.add_errand("listen", "Wolf Pelt")
            quest = project.add_errand("made", "Wolf Pelt")
            seen, errand = with_prefab(ops.find_entity(project.scene(), "made")), project.errand_of(quest)
        nodes = seen["behaviour_config"]["Dialogue"]["dialogue"]["nodes"]
        assert nodes["root"] == {"text": "Hot work."} and {n["text"] for n in nodes.values()} >= {"Can you bring me Wolf Pelt?", "Thank you!"}
        assert seen["behaviour_config"]["Health"] == {"max_hp": 7} and errand.who == "Smith"
        assert ops.find_quest(project.data_document(QUESTS), quest)[2]["stages"][0]["text"] == "Bring Wolf Pelt to Smith."
    finally:
        file.write_bytes(held)
        get_prefab_manager().load(force=True)


@pytest.mark.integration  # (a project scaffolded on disk (Studio's errand forms))
@pytest.mark.parametrize("who", ["new", "old"])
def test_deleting_an_errand_takes_its_lines_and_the_next_one_goes_on(project: Project, who: str) -> None:
    from engine.studio_inspector import InspectorMixin

    was = _talk(project, who)
    first = project.add_errand(who, "Wolf Pelt", 2)
    project.take_notices()
    second = project.add_errand(who, "old_key", gold=5)
    name = ops.find_entity(project.scene(), who)["name"]
    assert project.take_notices()[0] == f"{name} asks for this once 'Bring 2 x Wolf Pelt' is done."
    third = project.add_errand(who, "rusty_sword")
    assert project.take_notices()[0] == f"{name} asks for this once 'Bring 2 x Wolf Pelt' and 'Bring Old Key' are done."
    assert project.errand_of(third).words([]) == f"{name} asks for rusty_sword for nothing but thanks"
    steps, before = len(project._undo), _all(project)
    with pytest.raises(ops.OpError, match="still used in"):
        project.remove_quest(second)
    project.remove_quest(second, unlink=True)
    talk = _talk(project, who)

    def says(*done: str) -> str:
        text: str = talk["nodes"][InspectorMixin._preview_opening(talk, {f for q in done for f in (f"{q}_started", f"{q}_done")})]["text"]
        return text

    assert not any("Old Key" in node["text"] for node in talk["nodes"].values())
    assert (says(), says(first)) == ("Can you bring me 2 x Wolf Pelt?", "Can you bring me Rusty Sword?")
    project.undo()
    assert _all(project) == before and len(project._undo) == steps
    project.remove_quest(first, unlink=True)
    talk = _talk(project, who)
    assert (says(), says(second)) == ("Can you bring me Old Key? I'll give you 5 gold.", "Can you bring me Rusty Sword?")
    assert says(second, third) == ("Thank you!" if who == "new" else "Hot work.")
    project.remove_quest(third, unlink=True)
    project.remove_quest(second, unlink=True)
    assert _talk(project, who)["nodes"] == was["nodes"] and _talk(project, who)["starts"] == was["starts"]
    assert ("Dialogue" in ops.entity_behaviours(ops.find_entity(project.scene(), who))) == (who == "old"), "nothing to say, as before"


@pytest.mark.integration  # (a project scaffolded on disk (Studio's errand forms))
def test_a_line_given_another_answer_and_an_errand_made_by_hand_stay(project: Project) -> None:
    quest = project.add_errand("new", "Wolf Pelt")
    project.edit_scene(lambda s: ops.add_choice(s, "new", "root", "Why?"))
    project.remove_quest(quest, unlink=True)
    talk = _talk(project, "new")
    assert [node["text"] for node in talk["nodes"].values()] == ["Can you bring me Wolf Pelt?"] and talk["starts"] == []
    project.undo()
    project.edit_scene(lambda s: ops.set_start_rules(s, "new", [{"node": "line_2", "require_flags": ["mine"]}]))
    before = _talk(project, "new")
    assert project.errand_of(quest).made == {}
    project.remove_quest(quest, unlink=True)
    assert _talk(project, "new") == before


@pytest.mark.integration  # (a project scaffolded on disk (Studio's errand forms))
def test_a_proposal_says_who_asks_for_what_and_gives_what(project: Project) -> None:
    before = copy.deepcopy(project.all_documents())
    quest = project.add_errand("new", "Wolf Pelt", 2, "rusty_sword", gold=5)
    said = authoring.summarize(before, project.all_documents())
    assert f"'{quest}': Hunter asks for 2 x Wolf Pelt and gives Rusty Sword and 5 gold" in said
    middle = copy.deepcopy(project.all_documents())
    project.set_quest(quest, gold=1000)
    assert f"'{quest}': Hunter asks for 2 x Wolf Pelt and gives Rusty Sword and 1000 gold" in authoring.summarize(middle, project.all_documents())
    middle = copy.deepcopy(project.all_documents())
    project.set_quest(quest, title="Pelts!")
    assert not any("asks for" in line for line in authoring.summarize(middle, project.all_documents()))


@pytest.mark.integration  # (a project scaffolded on disk (Studio's errand forms))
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


@pytest.mark.integration  # (a project scaffolded on disk (Studio's errand forms))
def test_the_player_isnt_asked_by_the_player(project: Project) -> None:
    hero = next(e["id"] for e in project.scene()["entities"] if e.get("tag") == "player")
    with pytest.raises(ops.OpError, match="choose somebody else"):
        project.add_errand(hero, "Wolf Pelt")


@pytest.mark.integration  # (a project scaffolded on disk (Studio's errand forms))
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


@pytest.mark.integration  # (a project scaffolded on disk (Studio's errand forms))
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
    assert studio.message == "Hunter asks for 5 x Wolf Pelt and gives Rusty Sword and 20 gold. Go to this answer: there the words are yours to change."
    assert "Can you bring me 5 x Wolf Pelt? I'll give you Rusty Sword and 20 gold." in str(project.scene())
    project.undo()
    assert _all(project) == before


@pytest.mark.integration  # (a project scaffolded on disk (Studio's errand forms))
@needs_gui
def test_the_person_selected_is_the_one_who_asks_and_leaving_makes_nothing(panel: rows.Panel) -> None:
    panel.select("old", "dialogue")
    steps = len(panel.project._undo)
    _open(panel)
    assert "Smith, Start" in panel.words
    panel.studio.quest_forms.leave()
    assert panel.studio.quest_forms.listing() and len(panel.project._undo) == steps


@needs_gui
@pytest.mark.parametrize("values", [pytest.param(slice(12, 14), marks=pytest.mark.integration), pytest.param(slice(None), marks=pytest.mark.integration)],
                         ids=["two", "every one"])  # (every odd value: 40 s)
def test_odd_people_and_items_end_nothing(panel: rows.Panel, values: slice) -> None:
    from tests.test_studio_odd_files import ODD, _talks

    project = panel.project
    room = project.scene()
    for value in ODD[values]:
        for what, entity in {**_talks(value), "name": {"name": value}, "tag": {"tag": value}}.items():
            whole = {"id": "odd", "name": "Odd", "x": 1, "y": 1, "tag": "npc", **copy.deepcopy(entity)}
            project.scenes[project.current] = {**room, "entities": [*room["entities"], whole]}
            before = copy.deepcopy(whole)
            project.data[QUESTS] = {"quests": []}
            project._undo.clear()
            panel.studio.panel = "inspect"
            _open(panel)
            try:
                project.add_errand("odd", "Wolf Pelt")
            except ops.OpError:
                assert ops.find_entity(project.scene(), "odd") == before, f"{what} = {value!r}: refused, and changed all the same"


@pytest.mark.integration  # (a project scaffolded on disk (Studio's errand forms))
@needs_gui
def test_deleting_an_errand_in_the_panel_names_what_goes_first(panel: rows.Panel) -> None:
    project, forms = panel.project, panel.studio.quest_forms
    before = _all(project)
    forms.open_quest(project.add_errand("old", "Wolf Pelt"))
    held = _all(project)
    _click(panel, "Delete")
    assert ('Smith asks for it. The quest goes, and what Smith says for it, with the words you gave it: "Can you bring me Wolf Pelt?", '
            '"Do you have Wolf Pelt?", "Thank you!".') in panel.words and _all(project) == held
    _click(panel, "Delete it")
    room, quests, _items = _all(project)
    assert quests == before[1] and ops.conversation(ops.find_entity(room, "old"))["nodes"] == ops.conversation(ops.find_entity(before[0], "old"))["nodes"]
    project.undo()
    assert _all(project) == held
