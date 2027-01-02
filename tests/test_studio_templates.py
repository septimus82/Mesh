"""Mesh Studio's templates (engine.studio_templates) without a window (tests/_studio_rows.py): what an object was made from, a page's
words, and the table of "Use this one's settings for every ...": what it counts, whom it names, when it is worked out. Clicked in a
window and played: tests/test_studio_templates_panel_gpu.py; the operations themselves: tests/test_project_data_templates.py."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from engine import project_ops as ops
from engine.project_data import PREFABS
from tests import _studio_rows as rows
from tests.test_studio_odd_files import ODD
from tests.test_studio_quests import _click, needs_gui

WOLF: dict[str, Any] = {"id": "wolf", "display_name": "Wolf", "tags": ["custom"], "metadata": {"author": "project"}, "entity": {
    "name": "Wolf", "sprite": "assets/sprites/starter_villager.png", "tag": "npc", "behaviours": ["Health", "Dialogue"], "behaviour_config": {
        "Health": {"max_hp": 10}, "Dialogue": {"dialogue": {"speaker": "Wolf", "start": "root", "nodes": {"root": {"text": "Grr."}}}}}}}


def _wolf(eid: str, name: str = "Wolf", **more: Any) -> dict[str, Any]:
    made = {"id": eid, "x": 90, "y": 90, "placed_from": "wolf", **copy.deepcopy(WOLF["entity"]), "name": name}
    made["behaviour_config"]["Dialogue"]["dialogue"]["speaker"] = name
    return {**made, **more}


def _hp(entity: dict[str, Any], hp: int) -> dict[str, Any]:
    entity["behaviour_config"]["Health"]["max_hp"] = hp
    return entity


@pytest.fixture(scope="module")
def game(tmp_path_factory: pytest.TempPathFactory) -> Path:
    from engine.project_scaffold import create_project

    root = Path(tmp_path_factory.mktemp("templates")) / "game"
    create_project(root, "game", "starter")
    file = root / PREFABS
    file.write_text(json.dumps([*json.loads(file.read_text(encoding="utf-8")), WOLF]), encoding="utf-8")
    rows.room_with(root, [_wolf("one"), _wolf("two", "Grey"), _hp(_wolf("three", "Old"), 14), {"id": "tied", "prefab_id": "wolf", "x": 5, "y": 5},
                          {"id": "crate", "name": "Crate", "x": 9, "y": 9}, {"id": "villager", "name": "Al", "placed_from": "person", "x": 7, "y": 7}])
    return root


@pytest.fixture
def panel(game: Path, monkeypatch: pytest.MonkeyPatch) -> rows.Panel:
    return rows.Panel(game, monkeypatch)


def _entity(panel: rows.Panel, eid: str) -> dict[str, Any]:
    return copy.deepcopy(ops.find_entity(panel.project.scene(), eid))


def _change(panel: rows.Panel, eid: str, **fields: Any) -> None:
    hp = fields.pop("hp", None)

    def edit(scene: dict[str, Any]) -> dict[str, Any]:
        out = copy.deepcopy(scene)
        entity = ops.find_entity(out, eid)
        entity.update(fields)
        if hp is not None:
            _hp(entity, hp)
        return out

    panel.project.edit_scene(edit)


def _page(panel: rows.Panel, eid: str) -> None:
    panel.select(eid, "look")
    next(act for text, act in panel.buttons if text.startswith(("Made from", "Follows")))()


# --- what an object was made from ---------------------------------------------------------------------------------------------
@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
@needs_gui
def test_the_row_of_an_object_says_what_it_was_made_from(panel: rows.Panel) -> None:
    said = {}
    for eid in ("one", "tied", "crate", "villager"):
        panel.select(eid, "look")
        said[eid] = [t for t in panel.words if t.startswith(("Made from", "Follows", "Make a", "What isn't"))]
    assert said == {"one": ["Made from Wolf (4 in 1 room)"], "tied": ["Follows Wolf (4 in 1 room)", "What isn't set here comes from Wolf."],
                    "crate": ["Make a template from this..."], "villager": ["Made from Person (1 in 1 room)"]}
    panel.project.remove_template("person")
    panel.select("villager", "look")
    assert {"Made from a template that isn't there any more.", "Make a template from this..."} <= set(panel.words)
    hero = next(e["id"] for e in panel.project.scene()["entities"] if e.get("tag") == "player")
    panel.select(hero, "look")
    assert "Make a template from this..." not in panel.words


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_a_copy_may_become_a_template_of_its_own_and_one_that_follows_may_not(panel: rows.Panel) -> None:
    project = panel.project
    before = _entity(panel, "villager")
    assert project.make_template("villager", "Miller") == "miller"
    assert _entity(panel, "villager") == {**before, "placed_from": "miller"}, "nothing else changes"
    project.undo()
    assert _entity(panel, "villager") == before
    with pytest.raises(ops.OpError, match="already follows the template 'wolf'"):
        project.make_template("tied", "Miller")


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_a_name_said_as_the_speaker_is_not_a_difference_and_stays_with_each(panel: rows.Panel) -> None:
    project = panel.project
    with pytest.raises(ops.NothingToTake):
        project.template_plan("wolf", "two")
    kept = copy.deepcopy(WOLF["entity"]["behaviour_config"])
    _change(panel, "three", behaviour_config=kept)  # (called Old, and speaking as Wolf: as the second one placed does, or on purpose)
    project.edit_scene(lambda s: ops.set_dialogue_text(s, "one", "Woof."))
    plan = project.template_plan("wolf", "one")
    assert [s.label for s in plan.settings] == ["Dialogue.dialogue"] and {s.entity_id for s in plan.changes} == {"two", "three"}
    project.update_template("wolf", "one")
    assert ops.conversation(_entity(panel, "two"))["speaker"] == "Grey" and ops.dialogue_text(_entity(panel, "two")) == "Woof."
    assert ops.conversation(_entity(panel, "three"))["speaker"] == "Wolf", "nobody's speaker is changed"


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_the_second_one_placed_speaks_for_itself_and_so_does_every_wolf_made_of_it(panel: rows.Panel) -> None:
    project = panel.project

    def place(template: str, name: str) -> str:
        entry, made = panel.studio.template_forms._entries()[template][0], []
        project.edit_scene(lambda s: (lambda found: (made.append(found[1]), found[0])[1])(ops.place_prefab(s, project.current, entry, 30, 30)))
        assert ops.conversation(_entity(panel, made[0]))["speaker"] == _entity(panel, made[0])["name"]
        project.edit_scene(lambda s: ops.rename_entity(s, made[0], name))
        return str(made[0])

    place("person", "Bo")
    second = place("person", "Person")
    third = place("person", "Fang")  # (placed as Person_1)
    project.make_template(third, "Fang")
    everyone = [second, third, place("fang", "Grim"), place("fang", "Hoar")]
    assert [ops.conversation(_entity(panel, i))["speaker"] for i in everyone] == ["Person", "Fang", "Grim", "Hoar"]
    voice = {"id": "ghost", "entity": {"name": "Ghost", "behaviours": ["Dialogue"], "behaviour_config": {"Dialogue": {"dialogue": {
        "speaker": "A voice", "start": "a", "nodes": {"a": {"text": "Boo."}}}}}}}
    scene, ghost = ops.place_prefab(project.scene(), project.current, voice, 9, 9)
    assert ops.conversation(ops.find_entity(scene, ghost))["speaker"] == "A voice", "somebody else stays somebody else"


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_a_pasted_ones_old_speaker_never_reaches_the_others(panel: rows.Panel) -> None:
    project = panel.project
    _change(panel, "three", name="Pup", behaviour_config=_entity(panel, "two")["behaviour_config"])  # (pasted from Grey, before paste renamed it)
    assert ops.conversation(_entity(panel, "three"))["speaker"] == "Grey"
    with pytest.raises(ops.NothingToTake):
        project.template_plan("wolf", "three")
    project.edit_scene(lambda s: ops.set_dialogue_text(s, "three", "Yip."))
    project.update_template("wolf", "three")
    said = [(ops.dialogue_text(_entity(panel, i)), ops.conversation(_entity(panel, i))["speaker"]) for i in ("one", "two")]
    assert said == [("Yip.", "Wolf"), ("Yip.", "Grey")]
    talk = next(e for i, e in ops.templates_of(project.data_document(PREFABS)) if i == "wolf")["entity"]["behaviour_config"]["Dialogue"]["dialogue"]
    assert talk["speaker"] == "Wolf"
    project.edit_scene(lambda s: ops.set_conversation(s, "three", speaker="A voice"))
    project.update_template("wolf", "three")
    assert ops.conversation(_entity(panel, "one"))["speaker"] == "A voice", "somebody else's voice is a setting"


LOOT: dict[str, Any] = {"item_id": "old_key", "chance": 1.0}


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
def test_a_behaviour_taken_away_or_given_leaves_those_who_have_their_own(panel: rows.Panel) -> None:
    from engine import authoring

    project = panel.project
    _change(panel, "two", behaviours=["Dialogue"], behaviour_config={"Dialogue": WOLF["entity"]["behaviour_config"]["Dialogue"]})
    before = copy.deepcopy(project.all_documents())
    project.update_template("wolf", "two")
    old, one = _entity(panel, "three"), _entity(panel, "one")
    assert "Health" in ops.entity_behaviours(old) and old["behaviour_config"]["Health"] == {"max_hp": 14}, "Old can still be defeated"
    assert "Health" not in ops.entity_behaviours(one) and "Health" not in one["behaviour_config"]
    said = authoring.summarize(before, project.all_documents())
    assert any("'Old' keeps its own the Health behaviour" in line for line in said), said
    project.undo()

    for eid, text in (("three", "My own words."), ("one", "Grr.")):
        project.edit_scene(lambda s, eid=eid, text=text: ops.set_dialogue_text(s, eid, text))
    _change(panel, "two", behaviours=["Health"], behaviour_config={"Health": {"max_hp": 10}})
    project.update_template("wolf", "two")
    assert "Dialogue" in ops.entity_behaviours(_entity(panel, "three")) and "Dialogue" not in ops.entity_behaviours(_entity(panel, "one"))

    config = {"Health": {"max_hp": 10}, "DropTable": {"drops": [LOOT]}}
    _change(panel, "three", behaviours=["Health", "DropTable"], behaviour_config=copy.deepcopy(config))
    config["DropTable"] = {"drops": [LOOT], "gold": 5}
    _change(panel, "two", behaviours=["Health", "DropTable"], behaviour_config=config)
    project.update_template("wolf", "two")
    assert _entity(panel, "three")["behaviour_config"]["DropTable"] == {"drops": [LOOT]} and _entity(panel, "one")["behaviour_config"]["DropTable"]["gold"] == 5


# --- the page ---------------------------------------------------------------------------------------------------------------------
@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
@needs_gui
def test_a_changed_villager_is_offered_a_template_of_its_own_first(panel: rows.Panel) -> None:
    own, every = "Make a template of its own from this one...", "Use this one's settings for every Person..."
    _change(panel, "villager", scale=2)
    _page(panel, "villager")
    texts = [t for t, _a in panel.buttons]
    assert texts.index(own) < texts.index(every)
    _change(panel, "villager", sprite="assets/sprites/starter_sign.png")
    panel.build()
    assert "Every Person will look and act like this one." in panel.words
    _change(panel, "one", scale=2)
    _page(panel, "one")
    texts = [t for t, _a in panel.buttons]
    assert texts.index("Use this one's settings for every Wolf...") < texts.index(own), "one made as a template is meant to change them all"
    assert not any(t.startswith("Every Wolf will") for t in panel.words)


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
@needs_gui
def test_making_one_says_what_stays_out_and_why_a_name_wont_do(panel: rows.Panel) -> None:
    _change(panel, "crate", follow_target="Al")
    steps = len(panel.project._undo)
    panel.select("crate", "look")
    _click(panel, "Make a template from this...")
    assert panel.boxes["template_new"][0] == "Crate" and "Not in the template: whom it follows." in panel.words
    for name, why in (("", "A template needs a name"), ("Wolf", "There is a template called 'Wolf' already: give the new one another name.")):
        panel.boxes["template_new"][1](name)
        _click(panel, "Make it")
        assert any(why in t for t in panel.words) and not panel.studio.message_ok and len(panel.project._undo) == steps, panel.words
    panel.boxes["template_new"][1]("Box")
    assert not any("There is a template called" in t for t in panel.words)
    _click(panel, "Make it")
    assert panel.studio.message == "New template: Box. This one is made from it now, and Box is among the objects to place."
    assert "This one is just like the template." not in panel.words, "whom it follows is this one's own"
    assert "What is different here stays with each Box: whom it follows." in panel.words
    panel.project.undo()
    panel.build()
    assert "This template isn't there (it was undone, or deleted)." in panel.words


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
@needs_gui
def test_one_that_is_followed_is_not_deleted_and_the_places_are_named(panel: rows.Panel) -> None:
    _page(panel, "one")
    assert "1 of them follows it: when Wolf changes, it changes by itself." in panel.words
    _click(panel, "Delete")
    assert "The 4 made from it stay as they are: only the way to change them all at once goes." in panel.words
    _click(panel, "Delete it")
    assert any("still used by: Start: tied" in t for t in panel.words) and not panel.project.can_undo()
    panel.project.edit_scene(lambda s: ops.remove_entity(s, "tied"))
    _click(panel, "Delete")
    _click(panel, "Delete it")
    assert panel.studio.template_forms.listing() and panel.studio.message == "Deleted Wolf. Undo brings it back."
    panel.project.undo()
    assert "wolf" in panel.studio.template_forms._entries()


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
@needs_gui
def test_a_packs_template_is_shown_and_not_changed(game: Path, panel: rows.Panel) -> None:
    folder = game / "packs" / "harbour" / "data"
    folder.mkdir(parents=True)
    try:
        (folder / "prefabs.json").write_text(json.dumps([{"id": "gull", "display_name": "Gull", "entity": {"name": "Gull"}}]), encoding="utf-8")
        _change(panel, "crate", placed_from="gull")
        panel.studio.template_forms.open_templates()
        assert [t for t, _a in panel.buttons][-1] == "Gull (from a pack)"
        _page(panel, "crate")
        assert any(t.startswith("It comes from the pack harbour") for t in panel.words) and "template_name" not in panel.boxes
        assert [t for t, _a in panel.buttons][-1] == "Make a template of its own from this one..."
    finally:
        (folder / "prefabs.json").unlink()
        folder.rmdir()
        folder.parent.rmdir()


# --- the table ---------------------------------------------------------------------------------------------------------------------
@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
@needs_gui
def test_the_table_says_who_changes_and_who_keeps_their_own_and_does_just_that(panel: rows.Panel) -> None:
    project = panel.project
    _change(panel, "one", hp=20, scale=2, follow_target="Al")
    project.edit_scene(lambda s: ops.set_dialogue_text(s, "one", "Woof."))
    before, steps = copy.deepcopy(project.all_documents()), len(project._undo)
    _page(panel, "one")
    _click(panel, "Use this one's settings for every Wolf...")
    assert project.all_documents() == before, "looked at, not changed"
    words = panel.words
    assert words[words.index("[x] Health") + 1] == "10 -> 20 (1 changes, 1 keeps its own)"
    assert words[words.index("[x] Size") + 1] == "1 -> 2 (2 change)"
    assert words[words.index("[  ] What it says") + 1] == "Other words (2 change)"
    assert {"Start: Old, Health: 14", "Stays with each Wolf: whom it follows.", "1 follows Wolf and changes by itself."} <= set(words)
    _click(panel, "[x] Health")
    assert "Start: Old, Health: 14" not in panel.words and "[  ] Health" in panel.words
    _click(panel, "[x] Size")
    _click(panel, "Change them")
    assert "Tick what they should all have." in panel.words and len(project._undo) == steps
    _click(panel, "[  ] Health")
    _click(panel, "[  ] Size")
    _click(panel, "Change them")
    assert panel.studio.message == "Wolf: Size, Health. 2 changed in 1 room, 1 keeps its own." or panel.studio.message == (
        "Wolf: Health, Size. 2 changed in 1 room, 1 keeps its own.")
    grey, old = _entity(panel, "two"), _entity(panel, "three")
    assert (grey["scale"], grey["behaviour_config"]["Health"]["max_hp"], ops.dialogue_text(grey)) == (2, 20, "Grr.")
    assert (old["scale"], old["behaviour_config"]["Health"]["max_hp"]) == (2, 14) and "follow_target" not in grey and len(project._undo) == steps + 1
    project.undo()
    assert project.all_documents() == before


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
@needs_gui
def test_what_it_drops_is_said_in_the_words_of_its_rows(panel: rows.Panel) -> None:
    from engine.project_data import ITEMS

    panel.project.data[ITEMS] = {"items": [{"id": "wolf_pelt", "name": "Wolf Pelt"}, {"id": "bone", "name": "Bone"}]}

    def said(old: Any, new: Any) -> str:
        return panel.studio.template_forms._rows_of(old, new)

    pelt, gold = {"item_id": "wolf_pelt", "chance": 1.0}, {"gold": 5, "chance": 1.0}
    assert said([pelt, gold], [{**pelt, "min_quantity": 3, "max_quantity": 3}, {**gold, "gold": 50}]) == "Wolf Pelt x3 (was x1), 50 gold (was 5)"
    assert said([pelt], [{**pelt, "min_quantity": 1, "max_quantity": 3, "chance": 0.5}, {"item_id": "bone"}]) == (
        "Wolf Pelt x1 to 3, 50% of the time (was x1), + Bone x1")
    assert said([pelt, gold], [pelt]) == "- 5 gold" and said([gold, gold], [gold]) == "- 5 gold"
    assert said(None, [pelt, gold]) == "Wolf Pelt x1, 5 gold"
    shop = {"item_id": "bone", "price": 10}
    assert said([shop], [{**shop, "price": 12, "quantity": 3}]) == "Bone for 12 gold, 3 left (was for 10 gold)"
    assert said([{"id": "bone", "amount": 2}], [{"id": "bone", "amount": 4}]) == "Bone x4 (was x2)" and said(["a"], ["a", "b"]) == "+ b"
    assert said([{"x": 1}], [{"x": 2}]) == "" == said([pelt], [5])

    config = copy.deepcopy(WOLF["entity"]["behaviour_config"])
    dropped = {"drops": [pelt, gold], "listen_event": "died", "match_self": True}
    _change(panel, "one", behaviours=["Health", "Dialogue", "DropTable"], behaviour_config={**config, "DropTable": dropped},
            components={"collider": {"kind": "box"}})
    _page(panel, "one")
    _click(panel, "Use this one's settings for every Wolf...")
    assert "The template doesn't have it yet: Wolf Pelt x1, 5 gold (2 change)" in panel.words
    assert panel.words[panel.words.index("[x] What it blocks") + 1] == "Changed (2 change)"
    panel.studio.template_forms.out = set()
    _click(panel, "Change them")
    _change(panel, "one", behaviour_config={**config, "DropTable": {**dropped, "drops": [{**pelt, "max_quantity": 2}, {**gold, "gold": 50}]}})
    _change(panel, "two", behaviour_config={**_entity(panel, "two")["behaviour_config"], "DropTable": {**dropped, "drops": [pelt]}})
    _page(panel, "one")
    _click(panel, "Use this one's settings for every Wolf...")
    assert {"Wolf Pelt x1 to 2 (was x1), 50 gold (was 5) (1 changes, 1 keeps its own)", "Start: Grey, Drops: Wolf Pelt x1"} <= set(panel.words)
    assert not any("{" in t or "_" in t for t in panel.words if "Drops" in t or "gold" in t)


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
@needs_gui
def test_a_tick_taken_away_stays_away_and_odd_numbers_are_said_rightly(panel: rows.Panel) -> None:
    config = {**copy.deepcopy(WOLF["entity"]["behaviour_config"]), "Wander": {"speed": 3}}
    _change(panel, "one", behaviour_config=config, scale=2)
    _change(panel, "two", scale=1.0)
    _page(panel, "one")
    _click(panel, "Use this one's settings for every Wolf...")
    _click(panel, "[x] Speed")
    _change(panel, "one", behaviour_config={**config, "ChaseTarget": {"speed": 1234567.0}})  # (an AI's edit: "Speed" says which now)
    panel.build()
    assert {"[  ] Wander around: Speed", "[x] Chase a target: Speed", "nothing -> 1234567 (2 change)", "Start: Grey, Size: 1"} <= set(panel.words)


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
@needs_gui
def test_the_numbers_follow_every_edit_and_old_notices_are_not_passed_on(panel: rows.Panel) -> None:
    panel.select("one", "look")
    assert "Made from Wolf (4 in 1 room)" in panel.words
    panel.project.edit_scene(lambda s: ops.remove_entity(s, "two"))
    panel.build()
    assert "Made from Wolf (3 in 1 room)" in panel.words
    _change(panel, "one", hp=20, follow_target="Al")
    _page(panel, "one")
    _click(panel, "Use this one's settings for every Wolf...")
    _click(panel, "Change them")
    assert panel.project.take_notices() == [], "they were said in the table"
    panel.studio.template_forms._open_all()
    panel.project.edit_scene(lambda s: ops.remove_entity(s, "one"))
    panel.build()
    assert "The one you came from isn't there any more." in panel.words


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
@needs_gui
def test_a_change_of_many_rooms_is_announced_on_the_screen_first(panel: rows.Panel) -> None:
    project, seen = panel.project, []
    for n in range(10):
        key = project.add_room(f"Room {n}")
        project.edit_scene(lambda s, n=n: {**s, "entities": [*s["entities"], _wolf(f"far_{n}")]}, key)
    _change(panel, "one", hp=20)
    panel.studio.window.dispatch_event = lambda name: seen.append((name, panel.studio.message, len(project._undo)))
    panel.studio.window.flip = lambda: seen.append("flip")
    _page(panel, "one")
    _click(panel, "Use this one's settings for every Wolf...")
    steps = len(project._undo)
    _click(panel, "Change them")
    assert seen == [("on_draw", "One moment...", steps), "flip"] and panel.studio.message.startswith("Wolf: Health. 11 changed in 11 rooms")


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
@needs_gui
def test_undoing_everything_with_any_page_open_ends_nothing(panel: rows.Panel) -> None:
    """Every page that remembers a room, an object, an item or a quest, drawn again after each undo, until the room itself is gone."""
    project, studio = panel.project, panel.studio
    forms, quests, items = studio.template_forms, studio.quest_forms, studio.item_forms

    def made() -> str:
        key = project.add_room("Forest")
        project.add_item("Claw")
        project.edit_scene(lambda s: {**s, "entities": [*s["entities"], _hp(_wolf("far"), 12)]}, key)
        quest = project.add_quest("Hunt", steps=["Go"])
        project.edit_scene(lambda s: ops.add_choice(s, "far", "root", "Yes"), key)
        project.link_answer("far", "root", 0, quest, "start", key)
        return key

    def templates(key: str) -> None:
        forms.open_template("wolf", (key, "far"))

    def table(key: str) -> None:
        templates(key)
        forms._open_all()

    def own(key: str) -> None:
        templates(key)
        forms._open_making((key, "far"))

    def pick(key: str) -> None:
        panel.select("far", "dialogue")
        items.open_picker("Which item?", lambda item: bool(project.link_answer("far", "root", 0, None, room=key)))

    def role(key: str) -> None:
        panel.select("far", "dialogue")
        studio.dlg_line, studio.dlg_choice = "root", 0
        panel.build()
        _click(panel, "Starts Hunt")

    def errand(key: str) -> None:
        panel.select("far", "dialogue")
        quests.open_quests()
        quests._open_errand()
        quests.errand["item"] = "claw"  # type: ignore[index]

    pages = {"page": templates, "table": table, "a new one": own, "item": lambda _key: items.open_item("claw"), "items": lambda _key: items.open_items(),
             "picker": pick, "quest": lambda _key: quests.open_quest("hunt"), "quests": lambda _key: quests.open_quests(), "role": role, "errand": errand,
             "dialogue": lambda _key: panel.select("far", "dialogue")}
    steps = len(project._undo)
    for name, open_page in pages.items():
        studio.panel = "inspect"
        key = made()
        project.current = key
        try:
            open_page(key)
            while len(project._undo) > steps:
                project.undo()
                studio._after_change()
            assert key not in {k for k, _label, _path in project.rooms()} and panel.words, name
            for text, act in list(panel.buttons):
                if text in ("Make it", "Change them", "Delete", "Delete it", "+ Step", "As the game starts"):
                    act()
        except Exception as err:  # noqa: BLE001  (named with the page that was open)
            raise AssertionError(f"{name}: {type(err).__name__}: {err}") from err
        project._redo.clear()


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
@needs_gui
def test_the_plan_is_worked_out_once_however_often_it_is_ticked_and_again_after_an_edit(panel: rows.Panel, monkeypatch: pytest.MonkeyPatch) -> None:
    _change(panel, "one", hp=20, scale=2)
    made: list[Any] = []
    real = panel.project.template_plan
    monkeypatch.setattr(panel.project, "template_plan", lambda *a, **k: made.append(a) or real(*a, **k))
    _page(panel, "one")
    _click(panel, "Use this one's settings for every Wolf...")
    for _ in range(5):
        _click(panel, "[x] Size")
        _click(panel, "[  ] Size")
    assert len(made) == 1
    _change(panel, "two", hp=11)  # (as an AI's edit does, the table open)
    panel.build()
    assert len(made) == 2 and "Start: Grey, Health: 11" in panel.words, "what is shown is what a click does"


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
@needs_gui
def test_a_room_that_cant_be_read_is_said_in_place_of_the_table(panel: rows.Panel, monkeypatch: pytest.MonkeyPatch) -> None:
    _change(panel, "one", hp=20)
    monkeypatch.setattr(panel.project, "unreadable_rooms", lambda: [panel.project.current])
    monkeypatch.setattr(panel.project, "template_uses", lambda **_k: [])
    _page(panel, "one")
    assert any("can't be read, so Mesh can't tell whether objects there were made from a template" in t for t in panel.words)
    assert not any(t.startswith("Use this one's") for t, _a in panel.buttons)


@pytest.mark.integration  # (a project scaffolded on disk (Studio's template forms))
@needs_gui
def test_things_are_named_as_the_tabs_name_them(panel: rows.Panel) -> None:
    from engine.studio_templates import _things

    config = {"Health": {"max_hp": 10}, "Dialogue": WOLF["entity"]["behaviour_config"]["Dialogue"], "Wander": {"speed": 3}, "ChaseTarget": {"speed": 9},
              "DropTable": {"drops": [{"item_id": "wolf_pelt"}]}, "Animator": {"fps": 3}}
    _change(panel, "one", behaviours=["Health", "Dialogue", "DropTable"], behaviour_config=config, solid=True, animations={"idle": {}})
    names = [thing.name for thing in _things(panel.project.template_plan("wolf", "one"))]
    assert sorted(names) == ["Animation", "Blocks the way", "Chase a target: Speed", "Drops items when defeated", "Wander around: Speed"]


def _odd_wolves(value: Any) -> dict[str, dict[str, Any]]:
    """What a hand-written Wolf may hold: a name for it, and its fields."""
    out: dict[str, dict[str, Any]] = {field: {field: value} for field in ("sprite", "scale", "tag", "tags", "solid", "components", "animations", "name",
                                                                         "behaviours", "extra")}
    for name, key in (("Health", "max_hp"), ("Dialogue", "dialogue"), ("DropTable", "drops"), ("Wander", "speed")):
        out[f"{name}.{key}"] = {"behaviours": ["Health", "Dialogue", name], "behaviour_config": {**WOLF["entity"]["behaviour_config"], name: {key: value}}}
        out[name] = {"behaviour_config": {**WOLF["entity"]["behaviour_config"], name: value}}
    return out


@needs_gui
@pytest.mark.parametrize("values", [pytest.param(slice(12, 14), marks=pytest.mark.integration), pytest.param(slice(None), marks=pytest.mark.integration)],
                         ids=["two", "every one"])
def test_whatever_an_object_or_a_template_holds_ends_nothing(panel: rows.Panel, values: slice) -> None:
    project, forms = panel.project, panel.studio.template_forms
    room, clean = project.scene(), copy.deepcopy(project.data_document(PREFABS))
    for value in ODD[values]:
        for what, fields in _odd_wolves(value).items():
            for side in ("source", "copy", "template"):
                entities = [{**_wolf("one"), **(copy.deepcopy(fields) if side == "source" else {"scale": 3})},
                            {**_wolf("two"), **(copy.deepcopy(fields) if side == "copy" else {})}]
                doc = {"prefabs": [{**WOLF, "entity": {**WOLF["entity"], **copy.deepcopy(fields)}} if side == "template" else WOLF]}
                acts: list[Any] = [None]
                while acts:
                    act = acts.pop()
                    project.scenes[project.current] = {**room, "entities": copy.deepcopy(entities)}
                    project.data[PREFABS], forms._plan_of, forms._uses_of = copy.deepcopy(doc), None, None
                    project._undo.clear()
                    panel.studio.panel, panel.studio.selected = "inspect", "one"
                    try:
                        forms.open_template("wolf", (project.current, "one"))
                        forms.out = set()
                        forms._open_all()
                        if act is None:
                            acts = list(range(len(panel.buttons)))
                            assert project.scene()["entities"] == entities and project.data[PREFABS] == doc
                        elif act < len(panel.buttons):
                            panel.buttons[act][1]()
                        forms._open_making((project.current, "one"))
                    except Exception as err:  # noqa: BLE001  (named with what was odd)
                        raise AssertionError(f"{side}: {what} = {value!r}, button {act}: {type(err).__name__}: {err}") from err
    project.data[PREFABS] = clean
