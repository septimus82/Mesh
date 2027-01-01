"""The Quests panel of Mesh Studio (engine.studio_quests) in a real hidden window: a quest made from an answer and in the
panel with Studio's own clicks and typing (tests/_studio_forms.py), then played from its start to its pay. GL-gated
(MESH_GL_SMOKE=1, the gpu lane)."""

from __future__ import annotations

import copy
import os
from typing import Any

import pytest

from engine import optional_arcade
from engine import project_ops as ops
from engine.project_data import QUESTS
from tests import _studio_forms as forms
from tests import test_studio_items_gpu as items_gpu
from tests._studio_forms import Game, beside, made, panel

pytestmark = [pytest.mark.integration,  # (a real hidden window: the gpu lane runs this)
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens a real hidden window: the gpu lane runs this on MESH_GL_SMOKE=1"),
              pytest.mark.filterwarnings("ignore:UIInputText is now a UIStyledWidget:DeprecationWarning")]

opened = items_gpu.opened  # (Studio on a new project)
PICTURE = "assets/sprites/starter_villager.png"


def _person(name: str, x: float, **lines: dict[str, Any]) -> dict[str, Any]:
    return {"id": name.lower(), "name": name, "x": x, "y": 240, "sprite": PICTURE, "tag": "npc", "behaviours": ["Dialogue"], "behaviour_config": {
        "Dialogue": {"once": False, "dialogue": {"speaker": name, "start": "root", "nodes": lines}}}}


HUNTER = _person("Hunter", 420, root={"text": "Will you help?", "choices": [{"text": "I'll help"}, {"text": "Not now"}]},
                 back={"text": "Do you have the pelts?", "choices": [{"text": "Here are your pelts"}]})
SMITH = _person("Smith", 520, root={"text": "Yes?", "choices": [{"text": "Mend my sword"}]})
WOLF = {"id": "wolf", "name": "Wolf", "x": 200, "y": 120, "sprite": "assets/sprites/starter_sign.png", "behaviours": ["Health"],
        "behaviour_config": {"Health": {"max_hp": 3}}}


def _quests(d: Any) -> list[dict[str, Any]]:
    return copy.deepcopy(list(d.studio.project.data_document(QUESTS)["quests"]))


def _answer(d: Any, who: str, line: str, answer: str) -> None:
    """The person selected, the line and its answer open."""
    d.studio.select(who)
    d.button(line, prefix=True)
    d.button(f"  {answer}", prefix=True)


def _new(d: Any, title: str, step: str) -> None:
    d.button("Objects")
    if not d.studio.quest_forms.listing():
        d.button("Quests...")
    d.button("+ New quest")
    d.type_into("quest_title", title)
    d.type_into("quest_first_step", step)
    d.button("Make it")
    assert d.studio.panel == "quest" and d.studio._focusable["quest_called"].text == title


def test_a_quest_given_beaten_and_paid_made_with_clicks_then_played(opened: Any) -> None:
    d = opened([], [HUNTER, WOLF])
    s, k = d.studio, d.arcade.key
    before = _quests(d)
    _answer(d, "hunter", "1. Will", "a) I'll")
    beside(d, "Quest", "None")
    assert any(text.startswith("No quests yet") for text in panel(d))
    d.button("+ New quest")
    d.type_into("quest_title", "Wolf Pelts")
    d.button("Make it")
    assert "Say what the first step is: what the player has to do." in panel(d) and _quests(d) == before
    d.type_into("quest_first_step", "Beat the wolf")
    assert not any(text.startswith("Say what the first") for text in panel(d))
    d.button("Make it")
    assert s.panel == "inspect" and "Starts Wolf Pelts" in forms.scrolled(d) and s.message == "New quest: Wolf Pelts."
    room = copy.deepcopy(s.project.scene())
    d.key(k.Z, k.MOD_CTRL)
    assert _quests(d) == before and not any("id" in c for c in made(d, "Hunter")["behaviour_config"]["Dialogue"]["dialogue"]["nodes"]["root"]["choices"])
    d.key(k.Y, k.MOD_CTRL)
    assert s.project.scene() == room and len(_quests(d)) == len(before) + 1, "the quest and the answer's part in it: one step"

    d.button("+ Opening")
    d.type_into("open_node_0", "2")
    beside(d, "when flags set", "Pick")
    d.button("Wolf Pelts is started")
    assert ops.conversation(made(d, "Hunter"))["starts"] == [
        {"node": "back", "require_flags": ["wolf_pelts_started"], "forbid_flags": []}]

    d.button("Objects")
    d.button("Quests...")
    d.button("Wolf Pelts")
    d.button("1. Beat", prefix=True)
    assert "Nothing finishes this step yet." in panel(d)
    d.button("A defeat")
    d.button("Wolf")
    d.button("+ Step")
    forms.types(d, "Bring the pelts", over=True)
    d.key(k.ENTER)
    d.type_into("quest_log", "The Hunter waits.")
    d.button("An answer")
    forms.types(d, "your pelts")
    d.key(k.ENTER)
    assert 'Hunter, Start: "Here are your pelts" finishes the step.' == s.message
    d.type_into("quest_gold", "50")
    quest = _quests(d)[-1]
    assert [ops.done_of(stage)[0] for stage in quest["stages"]] == ["defeated", "answer"] and quest["reward"]["gold"] == 50
    assert quest["stages"][1]["text"] == "The Hunter waits." and s.project.quest_warnings("wolf_pelts") == []

    with Game(d) as game:
        def state() -> tuple[str, Any, float]:
            quests = d.window.quest_manager._ensure_state("wolf_pelts")
            return str(quests["status"]), quests.get("stage_id"), float(d.window.get_counter("gold"))

        assert state()[0] == "inactive"
        game.use("Hunter")
        game.answer("I'll help")
        game.step(5)
        assert state()[0] == "active"
        next(b for b in game.named("Wolf").mesh_behaviours_runtime if type(b).__name__ == "Health").apply_damage(99)
        game.step(10)
        assert game.named("Wolf") is None and state()[0] == "active"
        game.use("Hunter")
        assert list(game.answers()) == ["Here are your pelts"], "the opening for a quest that is started"
        game.answer("Here are your pelts")
        game.step(5)
        flags = d.window.game_state_controller.state.flags
        assert state()[0] == "completed" and state()[2] == 50 and flags["wolf_pelts_done"] is True
    assert _quests(d)[-1] == quest


def test_the_steps_are_moved_taken_out_and_the_start_stays_the_first_ones(opened: Any) -> None:
    d = opened([], [HUNTER, SMITH, WOLF])
    s, k = d.studio, d.arcade.key
    _new(d, "Wolf Pelts", "Beat the wolf")
    assert "Nothing starts the quest 'Wolf Pelts': link an answer to it, or let it start as the game starts." in panel(d)
    d.button("Choose the answer...")
    d.button('Hunter, Start: "I\'ll help"')
    d.button("+ Step")
    forms.types(d, "Tell the smith", over=True)
    d.key(k.ENTER)
    d.button("An answer")
    assert "Now it starts Wolf Pelts: that ends if you choose it." in panel(d)
    d.button('Smith, Start: "Mend my sword"')
    linked = _quests(d)[-1]
    d.button("Up")
    moved = _quests(d)[-1]["stages"]
    assert [stage["title"] for stage in moved] == ["Tell the smith", "Beat the wolf"]
    assert moved[0]["start_on_event"] == linked["stages"][0]["start_on_event"] and "start_on_event" not in moved[1]
    assert s.quest_forms.step == 0 and "1. Tell the smith (Smith's answer)" in panel(d)

    d.button("Take it out")
    asked = next(text for text in panel(d) if text.startswith("If you take it out: "))
    assert "a player whose save is at it" in asked and asked.endswith('Smith, Start: "Mend my sword" is then linked to nothing.')
    d.key(k.ESCAPE)
    assert s.panel == "quest" and _quests(d)[-1]["stages"] == moved, "Esc: only the question goes"
    d.button("Take it out")
    d.button("Leave it as it is")
    d.button("Take it out")
    d._scroll_panels(lambda: d.has_button("Leave it as it is"))
    yes = max((w for w in s.ui.walk_widgets() if getattr(w, "text", None) == "Take it out"), key=lambda w: -w.rect.y)
    d.click(yes.rect.x, yes.rect.y)
    left = _quests(d)[-1]["stages"]
    assert [stage["title"] for stage in left] == ["Beat the wolf"] and left[0]["start_on_event"] == linked["stages"][0]["start_on_event"]
    d.button("1. Beat", prefix=True)
    d.button("Take it out")
    assert "A quest needs at least one step: add another first, or delete the quest." in panel(d)
    d.key(k.Z, k.MOD_CTRL)
    assert _quests(d)[-1]["stages"] == moved

    d.button("As the game starts")
    assert _quests(d)[-1]["auto_start"] is True and 'Hunter, Start: "I\'ll help" no longer starts it.' in s.message
    d.key(k.Z, k.MOD_CTRL)
    assert _quests(d)[-1]["stages"] == moved and _quests(d)[-1]["auto_start"] is False
    if s.quest_forms.step is not None:
        d.button("1. Tell", prefix=True)  # (closed: one answer in sight, the start's)
    beside(d, "Answer", "")
    assert ops.linked_answers(_quests(d)[-1]) == [("step_2", False, "wolf_pelts_step_2_done")]
    assert ops.start_of(_quests(d)[-1]) == "answer", "nothing starts it, not the game either"

    d.button("Delete")
    assert any(text.endswith("is linked to it. The quest goes, the answer stays, linked to nothing.") for text in panel(d))
    d.button("Delete it")
    assert s.quest_forms.listing() and s.message == "Deleted Wolf Pelts. Undo brings it back." and "Wolf Pelts" not in panel(d)
    d.key(k.Z, k.MOD_CTRL)
    assert "Wolf Pelts" in panel(d)


def test_what_cant_work_is_said_beside_its_box_and_stays_to_correct(opened: Any) -> None:
    d = opened([], [HUNTER])
    s, k = d.studio, d.arcade.key
    _new(d, "Wolf Pelts", "Beat the wolf")
    kept = _quests(d)[-1]
    d.button("1. Beat", prefix=True)
    d.button("A flag is set")
    for box, typed, why in (("quest_called", "", "A quest needs a title."), ("quest_step", "", "Step 1 needs a title."),
                            ("quest_gold", "-5", "Gold can't be below 0, not -5."), ("quest_gold", "x", "Gold must be a number, like 20 (empty: none)."),
                            ("quest_xp", "many", "Experience must be a number, like 20 (empty: none)."),
                            ("quest_done_flags", "two words", "'two words' can't be a flag name: use letters, digits and _ (like met_the_hunter).")):
        d.type_into(box, typed)
        assert why in panel(d) and s._focusable[box].text == typed and _quests(d)[-1] == kept, box
        d.button("+ Step")
        assert _quests(d)[-1] == kept, f"{box}: what is typed there waits to be corrected first"
        rect = s._focusable[box].rect
        d.click(rect.x, rect.y)
        d.key(k.ESCAPE)
        assert why not in panel(d)
    d.type_into("quest_done_flags", "dawn, dusk")
    d.type_into("quest_gold", "12,5")
    assert _quests(d)[-1]["stages"][0]["requirements"] == {"flags": {"dawn": True, "dusk": True}} and _quests(d)[-1]["reward"]["gold"] == 12.5


def test_the_list_is_searched_left_and_found_again_and_an_answer_is_gone_to(opened: Any) -> None:
    d = opened([], [HUNTER, SMITH])
    s, k = d.studio, d.arcade.key
    for n in range(12):
        s.project.add_quest(f"Quest {n}", steps=["Go"])
    here = s.project.current
    d.button("Objects")
    d.button("Quests...")
    forms.types(d, "quest 11")
    assert panel(d)[-1] == "Quest 11"
    d.key(k.ENTER)
    assert s.panel == "quest" and s.quest_forms.quest == "quest_11"
    d.key(k.ESCAPE)
    assert s.quest_forms.listing() and s._focusable["quest_search"].text == "quest 11"
    d.key(k.ENTER)
    d.button("Choose the answer...")
    d.key(k.ESCAPE)  # (the box first)
    d.key(k.ESCAPE)
    assert s.panel == "quest", "out of the answers, back to the quest"
    d.button("Choose the answer...")
    forms.types(d, "sword")
    d.key(k.ENTER)
    s.switch_room(s.project.add_room("Harbour"))
    s.quest_forms.open_quest("quest_11")
    assert s.project.current != here
    d.button("Go to this answer")
    assert (s.project.current, s.selected, s.panel, s.dlg_line, s.dlg_choice) == (here, "smith", "inspect", "root", 0)
    assert "Starts Quest 11" in forms.scrolled(d)
    beside(d, "Quest", "")
    assert s.message == "This answer does nothing for a quest now." and s.project.quest_warnings("quest_11")
    beside(d, "Quest", "None")
    forms.types(d, "finishes go (quest 3")
    d.key(k.ENTER)
    assert ops.linked_answers(_quests(d)[-9]) == [("go", False, _smith_id(d))]
    d.button("Quests...")
    d.button("Close")
    assert s.panel == "inspect"


def _smith_id(d: Any) -> str:
    return str(made(d, "Smith")["behaviour_config"]["Dialogue"]["dialogue"]["nodes"]["root"]["choices"][0]["id"])


def test_an_answer_that_asks_too_early_is_told(opened: Any) -> None:
    lines = {"root": {"text": "Will you help?", "choices": [{"text": "I'll help", "next": "good"}]},
             "good": {"text": "Good!", "choices": [{"text": "Where to?"}]}}
    d = opened([], [_person("Hunter", 420, **lines)])
    d.studio.project.add_quest("Wolf Pelts", steps=["Go"])
    d.studio.project.link_answer("hunter", "root", 0, "wolf_pelts")
    late = "Coming here straight from the answer for Wolf Pelts, the player doesn't have that yet: it counts from the next line on."
    _answer(d, "hunter", "2. Good", "a) Where")
    assert late not in forms.scrolled(d)
    beside(d, "Requires flags", "Pick")
    d.button("Wolf Pelts is started")
    assert late in forms.scrolled(d)


def test_it_fits_the_smallest_window(opened: Any) -> None:
    d = opened([], [HUNTER, SMITH, WOLF])
    s = d.studio
    forms.resize(d, 480, 270)
    _new(d, "Wolf Pelts", "Beat the wolf")
    d.button("Choose the answer...")
    d.button('Smith, Start: "Mend my sword"')
    d.button("1. Beat", prefix=True)
    d.button("A defeat")
    d.button("Wolf")
    d.type_into("quest_gold", "7")
    d.button("+ Step")
    forms.types(d, "Tell the smith", over=True)
    d.key(d.arcade.key.ENTER)
    assert _quests(d)[-1]["stages"][1]["title"] == "Tell the smith", "a new step is in view, its title ready to type"
    d.button("Take it out")
    d.button("Leave it as it is")
    d.button("> More")
    shown = forms.scrolled(d)
    assert {"Title", "Starts", "Go to this answer", "To do", "Log says", "Done when", "Gold", "Experience", "Delete", "Description",
            "Its id, which never changes: wolf_pelts"} <= set(shown), shown
    edge = d.window.width
    assert all(w.rect.right <= edge for w in s.ui.walk_widgets() if w.rect.top < d.window.height - 44), "nothing past the window's edge"
    assert ops.done_of(_quests(d)[-1]["stages"][0]) == ("defeated", "Wolf") and _quests(d)[-1]["reward"]["gold"] == 7


def test_bring_me_something_filled_in_with_clicks_then_played(opened: Any) -> None:
    d = opened([], [{**{k: v for k, v in HUNTER.items() if k not in ("behaviours", "behaviour_config")}}, SMITH])
    s, k = d.studio, d.arcade.key
    before = copy.deepcopy(s.project.scene())
    d.button("Objects")
    d.button("Quests...")
    d.button("Bring me something...")
    d.key(k.ESCAPE)
    assert s.quest_forms.listing()
    forms.resize(d, 480, 270)
    d.button("Bring me something...")
    beside(d, "Who asks", "Choose...")
    forms.types(d, "hunt")
    d.key(k.ENTER)
    beside(d, "Wants", "Choose...")
    forms.types(d, "Wolf Pelt")
    d.button('+ Make "Wolf Pelt"')
    d.button("Make it")
    assert s.panel == "errand", "the new item is what they want"
    d.type_into("errand_count", "200")
    d.button("Make it")
    assert "Only 99 Wolf Pelt can be carried, not 200. Ask for fewer, or change how many can be carried." in panel(d)
    d.type_into("errand_count", "2")
    assert not any(text.startswith("Only 99") for text in panel(d)) and s._focusable["errand_count"].text == "2"
    d.type_into("errand_gold", "20")
    beside(d, "Gives", "+ Item")
    forms.types(d, "rusty")
    d.key(k.ENTER)
    forms.resize(d, 1280, 720)
    d.button("Make it")
    assert s.message == "Hunter asks for 2 x Wolf Pelt and gives Rusty Sword and 20 gold. Go to this answer: there the words are yours to change."
    made_room = copy.deepcopy(s.project.scene())
    d.key(k.Z, k.MOD_CTRL)
    assert s.project.scene() == before and not any(q["id"].startswith("bring") for q in _quests(d)), "one undo step"
    d.key(k.Y, k.MOD_CTRL)
    assert s.project.scene() == made_room
    d.button("Go to this answer")
    assert (s.selected, s.dlg_line, s.dlg_choice) == ("hunter", "root", 0)

    with Game(d) as game:
        from engine.inventory import get_or_create_inventory

        bag = get_or_create_inventory(d.window.game_state_controller.state.values)
        game.use("Hunter")
        assert game.answers() == {"I'll do it": True, "Not now": True}
        game.answer("I'll do it")
        game.step(5)
        game.use("Hunter")
        assert game.answers() == {"Here you are": False, "Not yet": True}, "they have no pelts yet"
        game.answer("Not yet")
        bag.add_item("wolf_pelt", 2)
        game.use("Hunter")
        game.answer("Here you are")
        game.step(5)
        assert game.bag() == {"rusty_sword": 1} and float(d.window.get_counter("gold")) == 20
        assert d.window.quest_manager._ensure_state("bring_2_x_wolf_pelt")["status"] == "completed"
        game.press(k.E)
        game.use("Hunter")
        assert (d.window.ui_controller.dialogue_box._current_entry or {}).get("text") == "Thank you!" and not game.answers()


def test_a_flag_is_picked_from_a_list_however_many_quests_there_are(opened: Any) -> None:
    d = opened([], [HUNTER, {"id": "gate", "name": "Gate", "x": 100, "y": 100, "behaviours": ["ConditionalActivator"], "behaviour_config": {
        "ConditionalActivator": {"require_flags": ["gate_open"]}}}])
    s, k = d.studio, d.arcade.key
    for n in range(20):
        s.project.add_quest(f"Quest {n}", steps=["Go"], start_flags=f"on_{n}", flags=f"off_{n}")
    for size in ((1280, 720), (480, 270)):
        forms.resize(d, *size)
        _answer(d, "hunter", "1. Will", "a) I'll")
        beside(d, "Requires flags", "Pick")
        assert s.panel == "quest_pick" and s.menu is None
        listed = forms.scrolled(d)
        places = [listed.index(t) for t in ("gate_open", "Quest 0 is started", "Quest 19 is finished", "New flag... (type it in the box)")]
        assert places == sorted(places), "the rooms' flags first"
        d.type_into("quest_search", "quest 0 is s")
        assert s.panel == "inspect" and s._focusable["choice_req"].text == "on_0", "back at the box, the flag in it"
        beside(d, "Requires flags", "Pick")
        assert "Quest 0 is started" not in forms.scrolled(d), "it has that one"
        d.button("New flag... (type it in the box)")
        forms.types(d, "dusk", over=True)
        d.key(k.ENTER)
        assert s._focusable["choice_req"].text == "dusk"
        beside(d, "Requires flags", "Pick")
        forms.types(d, "my flag")
        d.button('+ Make "my flag"')
        assert s.panel == "inspect" and not s.message_ok and s._focusable["choice_req"].text == "dusk", "no name for a flag: said"
        beside(d, "Requires flags", "Pick")
        forms.types(d, "dawn")
        d.button('+ Make "dawn"')
        assert s._focusable["choice_req"].text == "dusk, dawn"
        d.type_into("choice_req", "dusk")
        beside(d, "Requires flags", "Pick")
        d.key(k.ESCAPE)
        d.key(k.ESCAPE)
        assert s.panel == "inspect" and s._focusable["choice_req"].text == "dusk"
        d.type_into("choice_req", "")
        s.select(None)


def test_somebody_who_already_talks_gets_an_errand_and_nothing_old_breaks(opened: Any) -> None:
    """The Smith ends the Hunter's quest and once gave a potion: given an errand, both are as they were (played)."""
    from tests.test_studio_errand import PARCEL, _smith

    smith = {**_smith(require_flags=["parcel_on"], forbid_flags=["parcel_off"]), "x": 520, "y": 240, "sprite": PICTURE, "tag": "npc"}
    d = opened([], [smith])
    s = d.studio
    s.project.data_document(QUESTS)["quests"].append({**copy.deepcopy(PARCEL), "reward": {"set_flags": {"parcel_off": True}}})
    s._reload()
    s.select("smith")
    d.button("Objects")
    d.button("Quests...")
    d.button("Bring me something...")
    beside(d, "Wants", "Choose...")
    d.type_into("item_search", "rusty")
    d.type_into("errand_gold", "5")
    d.button("Make it")
    assert s.message == "Smith asks for Rusty Sword and gives 5 gold. Go to this answer: there the words are yours to change."
    note = " ".join(panel(d))
    assert "first, where that applies: a quest waits for an answer there." in note and "'Thirsty', 'Yes' are \"Choice once\" now." in note
    with Game(d) as game:
        def text() -> str:
            return str((d.window.ui_controller.dialogue_box._current_entry or {}).get("text"))

        game.use("Smith")
        assert text() == "You come from the hunter?", "the parcel's end is still asked for"
        game.answer("Yes")
        game.step(5)
        assert d.window.quest_manager._ensure_state("parcel")["status"] == "completed" and game.bag() == {"rusty_sword": 1}
        for visit in range(3):
            game.use("Smith")
            assert text() == "Can you bring me Rusty Sword? I'll give you 5 gold."
            game.answer("Not now")
            assert text() == "Hot work." and game.answers()["Thirsty"] is (visit == 0)
            game.answer("Thirsty" if visit == 0 else "Bye")
            game.step(5)
        assert game.bag() == {"rusty_sword": 1, "healing_potion": 1} and float(d.window.get_counter("gold")) == 50
        game.use("Smith")
        game.answer("I'll do it")
        game.step(5)
        game.use("Smith")
        game.answer("Here you are")
        game.step(5)
        assert game.bag() == {"healing_potion": 1} and float(d.window.get_counter("gold")) == 55
        assert d.window.quest_manager._ensure_state("bring_rusty_sword")["status"] == "completed"
