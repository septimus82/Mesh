"""Whole creator journeys, each told as one story through the real parts, the way a person goes through it. Most bugs of late
came from things that work on their own and were used together.

Each sitting is a process of its own (tests/_e2e_creator_driver.py; what the person does in it: tests/_creator_journeys.py):
``mesh edit``, the game's own ``main.py``, Mesh's own window with its project browser, or an exported game, in a hidden,
silent window, with keys, mouse and text sent to the window's own handlers and stepped frames of 1/60 s of game time.
What a person would look at is read from the drawn frame: its texts, and whose picture is in it.

1. An enemy made in Mesh Studio out of a Person, fought in two play-tests.
2. A quest over three rooms: taken from one person, two stages elsewhere, back for the reward, once.
3. That quest saved half done, another project played, and back: Continue goes on where it was.
4. In an HD-2D room an enemy chases the player over a bridge, down stairs and up again, with a fight on each level.
5. A filled HD-2D room edited in Studio after a play-test, undone, redone, saved, opened again and played.
6. The same small adventure exported and its project deleted: New Game, a save, Quit, a new process, Continue, the end.

2, 3 and 6 are 2D and need no GL: Extended's ``extended`` lane. 1 and 5
open Studio, 4 and 5 are HD-2D: the gpu lane (MESH_GL_SMOKE=1).
What one step alone does is tested elsewhere, e.g. tests/test_studio_creator_fixes_gpu.py (the enemy's tag and aim),
tests/test_quest_rewards_pay.py, tests/test_quests_follow_project_switch_real_window.py, tests/test_e2e_creator_workflow.py.
"""

from __future__ import annotations

import contextlib
import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import engine.optional_arcade as optional_arcade
from tests.test_e2e_creator_workflow import _GL, REPO, SIGN, _child, _files, _in_folder, _mesh

pytestmark = [pytest.mark.e2e,
              pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")]

JOB = "A thief took the lamp key and ran to the harbour."
WAITING = "The thief is still down at the harbour, or the lamp is still dark."
LIT = "The lamp is burning again! This is for you."
AFTER = "Ships find their way home now."
QUEST = {
    "id": "lamp_key", "title": "The Lamp Key", "description": "The lighthouse is dark.", "auto_start": False,
    "stages": [
        {"id": "thief", "title": "Catch the thief", "text": "Defeat the thief at the harbour.",
         "start_on_event": {"type": "dialogue_choice", "payload": {"entity": "Mira", "choice_text": "I will help"}},
         "complete_on": {"type": "died", "payload": {"name": "Thief"}}},
        {"id": "deliver", "title": "Bring the key", "text": "Give the key to the Keeper in the lighthouse.",
         "complete_on": {"type": "dialogue_choice", "payload": {"entity": "Keeper", "choice_text": "Here is your key"}}},
        {"id": "report", "title": "Tell Mira", "text": "Go back to Mira.",
         "complete_on": {"type": "dialogue_choice", "payload": {"entity": "Mira", "choice_text": "The lamp is lit"}}}],
    "reward": {"gold": 25, "xp": 10}}


def _enemy(changes: list[dict[str, Any]], room: str, name: str, x: float, y: float, elevation: float | None = None,
           **behaviours: dict[str, Any]) -> None:
    """The room edits that place a Person as an enemy with these behaviours."""
    ref = {"room": room, "entity_id": f"@{len(changes)}"}
    changes.extend([{"op": "place_prefab", "room": room, "prefab": "person", "x": x, "y": y, "elevation": elevation or 0.0},
                    {"op": "rename_entity", "name": name, **ref}, {"op": "remove_behaviour", "behaviour": "Dialogue", **ref},
                    {"op": "set_entity_fields", "fields": {"tag": "enemy"}, **ref}])
    for behaviour, settings in behaviours.items():
        changes.append({"op": "add_behaviour", "behaviour": behaviour, **ref})
        changes.extend({"op": "set_behaviour_param", "behaviour": behaviour, "param": key, "value": value, **ref}
                       for key, value in settings.items())


PLAYER_FIGHTS = [{"op": "add_behaviour", "room": "start", "entity_id": "Player", "behaviour": "Combat"},
                 {"op": "set_behaviour_param", "room": "start", "entity_id": "Player", "behaviour": "Combat",
                  "param": "damage", "value": 5}]


def _apply(root: Path, changes: list[dict[str, Any]]) -> None:
    """``mesh author apply``."""
    plan = root.with_suffix(".json")
    plan.write_text(json.dumps(changes), encoding="utf-8")
    code, said = _mesh("author", "apply", str(plan), "--project", str(root))
    assert code == 0 and json.loads(said)["ok"], said


def _village(folder: Path) -> Path:
    assert _mesh("new", "village", "--template", "hd2d_rpg", "--dest", str(folder))[0] == 0
    return folder / "village"


def _adventure(folder: Path, name: str, title: str = "The Lamp Key", gold: int = 25) -> Path:
    """A small finished adventure of three rooms, made with ``mesh new``, ``mesh author apply``, ``mesh new-quest`` and a
    text editor for what the docs say to write by hand: the quest's stages, and the title screen."""
    assert _mesh("new", name, "--template", "starter", "--dest", str(folder))[0] == 0
    root = folder / name
    changes: list[dict[str, Any]] = [{"op": "add_room", "label": "Harbour"}, {"op": "add_room", "label": "Lighthouse"}]

    def person(room: str, who: str, x: float, y: float, says: str) -> dict[str, Any]:
        ref = {"room": room, "entity_id": f"@{len(changes)}"}
        changes.extend([{"op": "place_prefab", "room": room, "prefab": "person", "x": x, "y": y},
                        {"op": "rename_entity", "name": who, **ref}, {"op": "set_conversation", "speaker": who, **ref},
                        {"op": "set_dialogue_text", "text": says, **ref}])
        return ref

    def answer(ref: dict[str, Any], node: str, index: int, text: str, **does: Any) -> None:
        changes.extend([{"op": "add_choice", "node_id": node, "text": text, **ref},
                        {"op": "set_choice", "node_id": node, "index": index, **does, **ref}])

    mira = person("start", "Mira", 300, 330, JOB)
    changes.extend({"op": "add_line", "text": text, "link": False, **mira} for text in (WAITING, LIT, AFTER))
    answer(mira, "root", 0, "I will help", set_flags="lamp_hunt")
    answer(mira, "root", 1, "Not now")
    answer(mira, "line_3", 0, "The lamp is lit", set_flags="lamp_done")
    changes.append({"op": "set_start_rules", "rules": [
        {"node": "line_4", "require_flags": "lamp_done"}, {"node": "line_3", "require_flags": "lamp_lit"},
        {"node": "line_2", "require_flags": "lamp_hunt"}], **mira})
    keeper = person("lighthouse", "Keeper", 300, 330, "No key, no light.")
    answer(keeper, "root", 0, "Here is your key", require_items="old_key", take_item="old_key", set_flags="lamp_lit")
    answer(keeper, "root", 1, "Goodbye")
    _enemy(changes, "harbour", "Thief", 520, 330, Health={"max_hp": 15}, Combat={"damage": 5, "target_tag": "player"},
           EnemyAI={"detect_radius": 160}, DropTable={"drops": [{"item_id": "old_key", "chance": 1.0}, {"gold": 5, "chance": 1.0}]})
    changes += [*PLAYER_FIGHTS,
                {"op": "link_rooms", "key_a": "start", "at_a": [640, 200], "key_b": "harbour", "at_b": [120, 200]},
                {"op": "link_rooms", "key_a": "harbour", "at_a": [540, 120], "key_b": "lighthouse", "at_b": [120, 200]}]
    _apply(root, changes)
    with _in_folder(root):
        assert _mesh("new-quest", "Lamp Key")[0] == 0
    quests = root / "assets" / "data" / "quests.json"
    written = json.loads(quests.read_text(encoding="utf-8"))
    assert [q["id"] for q in written["quests"]] == ["lamp_key"]
    quests.write_text(json.dumps({"quests": [{**QUEST, "title": title, "reward": {"gold": gold, "xp": 10}}]}, indent=2), encoding="utf-8")
    config = json.loads((root / "config.json").read_text(encoding="utf-8"))
    config["main_menu_scene"] = config["start_scene"]
    (root / "config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    with _in_folder(root):
        code, said = _mesh("doctor")
        assert code == 0, said
    return root


@pytest.fixture()
def desk(tmp_path: Path) -> Iterator[Path]:
    """A folder for the projects, and in ``home`` this person's per-user files; removed at the end."""
    yield tmp_path
    shutil.rmtree(tmp_path, ignore_errors=True)


def _same(saved: dict[str, Any], loaded: dict[str, Any]) -> None:
    assert saved == loaded, {k: [saved.get(k), loaded.get(k)] for k in {*saved, *loaded} if saved.get(k) != loaded.get(k)}


def _same_rooms(one: dict[str, Any], other: dict[str, Any], what: str) -> None:
    """Rooms compared object by object, so that a difference is named: room, object, field, both values."""
    def fields(rooms: dict[str, Any]) -> dict[str, Any]:
        found: dict[str, Any] = {}
        for room, scene in rooms.items():
            found.update({f"{room}: {k}": v for k, v in scene.items() if k != "entities"})
            found[f"{room}: order"] = [e["id"] for e in scene["entities"]]
            found.update({f"{room}: {e.get('name', e['id'])} ({e['id']}): {k}": v for e in scene["entities"] for k, v in e.items()})
        return found

    a, b = fields(one), fields(other)
    different = {k: (a.get(k, "absent"), b.get(k, "absent")) for k in {**a, **b} if a.get(k, "absent") != b.get(k, "absent")}
    assert not different, f"{what}: " + "; ".join(f"{k}: {str(x)[:80]} / {str(y)[:80]}" for k, (x, y) in [*different.items()][:8])
    assert one == other, what


# ----------------------------------------------------------------------------------------- 1. an enemy made in Studio
@_GL
def test_an_enemy_made_from_a_person_in_studio_fights_dies_and_leaves_its_loot(desk: Path) -> None:
    assert _mesh("new", "game", "--template", "starter", "--dest", str(desk))[0] == 0
    room = desk / "game" / "packs" / "core_regions" / "scenes" / "start.json"
    facts = _child("edit:enemy", desk / "game", desk)
    assert facts["player"] == "Player" and facts["saved"]
    goblin = facts["goblin"]
    assert goblin["tag"] == "enemy" and goblin["behaviours"] == ["Animator", "Health", "Combat", "EnemyAI", "DropTable"]
    _same_rooms(facts["made"], facts["after_play"], "in Studio, before and after the play-tests")
    written = next(e for e in json.loads(room.read_text(encoding="utf-8"))["entities"] if e.get("name") == "Goblin")
    assert written == goblin, "saved again after the play-tests, the file has the goblin as it was made"
    first, second = facts["rounds"]
    assert first == second, "the second play-test starts as the first did"
    assert first["mode"] == "play" and first["start"] == {"hud": {"hp": "30 / 30"}, "bag": {}, "gold": 0.0}
    assert first["seen"] > 200 and first["came"] > 60, "it is drawn, and it came to the player who stood still"
    assert first["hurt"]["hp"] < 30 and first["hurt"]["hud"]["hp"] == f"{first['hurt']['hp']:.0f} / 30", first["hurt"]
    blows = first["fight"]["blows"]
    assert [amount for who, amount in blows if who == "Goblin"] == [5.0] * 4 and first["fight"]["gone"], blows
    after = first["after"]
    assert (after["bag"], after["gold"]) == ({"healing_potion": 1}, 7.0)
    assert any("Healing Potion x1" in line for line in after["bag_drawn"]), after["bag_drawn"]
    assert 0 < after["hp"] < 30 and after["hud"]["hp"] == f"{after['hp']:.0f} / 30"
    assert first["back"] == {"mode": "edit", "goblin": True} and not facts["dirty_after_play"]


# ------------------------------------------------------------------------------------ 2. a quest over several rooms
def _begins(facts: dict[str, Any], title: str = "The Lamp Key") -> None:
    """A new game with nothing in it, then the job taken from Mira."""
    start, taken = facts["at_start"], facts["job_taken"]
    assert "Start Game" in facts["title"] and "Continue" not in facts["title"], facts["title"]
    assert start["log"] == ["No tracked quests yet."] and "objective" not in start["hud"], start
    assert (start["room"], start["hp"], start["bag"], start["gold"], start["xp"]) == ("start", 30.0, {}, 0.0, 0)
    assert start["quests"] == ["lamp_key"] and start["quest"] == ["inactive", None]
    assert start["here"] == ["Arrival from Harbour", "Door to Harbour", "Guide", "Mira", "Player"]
    assert start["flags"] == ["auto_opened_quest_log", "hint_shown_controls"], f"not a new game's flags: {start['flags']}"
    assert facts["mira_seen"] > 200, "Mira's picture is on the screen"
    assert facts["job"]["said"] == [JOB] and facts["job"]["answers"] == ["I will help", "Not now"] and facts["job"]["over"]
    assert taken["quest"] == ["active", "thief"] and taken["log"][:2] == [title, "Status: Active"], taken
    assert taken["hud"]["objective"] == "Objective: Catch the thief\nDefeat the thief at the harbour."
    assert facts["mira_again"]["said"] == [WAITING]


def _catches_the_thief(facts: dict[str, Any]) -> None:
    caught = facts["thief_caught"]
    assert facts["harbour"] == "harbour" and facts["thief_seen"] > 200 and facts["thief"]["gone"], facts["thief"]
    assert {who for who, _amount in facts["thief"]["blows"]} == {"Player", "Thief"}, facts["thief"]
    assert caught["quest"] == ["active", "deliver"] and (caught["bag"], caught["gold"]) == ({"old_key": 1}, 5.0), caught
    assert caught["hud"]["objective"].startswith("Objective: Bring the key") and "Thief" not in caught["here"]
    assert any("Old Key x1" in line for line in facts["key_drawn"]), facts["key_drawn"]


def _finishes(facts: dict[str, Any]) -> None:
    """The key to the Keeper, back to Mira; paid once, however often one comes back."""
    given, paid, end = facts["key_given"], facts["paid"], facts["end"]
    assert facts["lighthouse"] == "lighthouse" and "Here is your key" in facts["keeper"]["answers"], facts["keeper"]
    assert given["quest"] == ["active", "report"] and given["bag"] == {}, given
    assert given["hud"]["objective"] == "Objective: Tell Mira\nGo back to Mira."
    assert facts["way_back"] == ["harbour", True, "start"], "the thief stays gone"
    assert facts["reward"]["said"] == [LIT] and facts["reward"]["answers"] == ["The lamp is lit"]
    assert paid["quest"] == ["completed", None] and (paid["gold"], paid["xp"]) == (30.0, 10), "5 from the thief, 25 from Mira"
    assert paid["log"][:2] == ["The Lamp Key", "Status: Complete"] and "objective" not in paid["hud"], paid
    assert [talk["said"] for talk in (facts["after"][0], facts["after"][4])] == [[AFTER]] * 2
    assert facts["after"][1:4] == ["harbour", True, "start"]
    _same({k: v for k, v in paid.items() if k != "hud"}, {k: v for k, v in end.items() if k != "hud"})


def test_a_quest_over_three_rooms_is_taken_done_and_paid_once(desk: Path) -> None:
    facts = _child("play:quest", _adventure(desk, "lamp"), desk)
    _begins(facts)
    _catches_the_thief(facts)
    _finishes(facts)


# ------------------------------------------------------------ 3. saved half done, another project, and back to it
@contextlib.contextmanager
def _nothing_saved_in_mesh() -> Iterator[None]:
    """Mesh's own window makes a ``saves`` folder in Mesh's as it starts: nothing gets into it, and one that wasn't there
    goes again (``rmdir`` takes an empty one only)."""
    folder = REPO / "saves"
    before = _files(folder) if folder.is_dir() else None
    try:
        yield
    finally:
        if before is None and folder.is_dir():
            folder.rmdir()
        assert before is None or _files(folder) == before, "the checkout's own saves changed"  # (said too if a sitting failed)


def test_a_half_done_quest_goes_on_after_another_project_was_played(desk: Path) -> None:
    """Three times Mesh's own window: its game with thirty running quests of its own is there first, then the project
    chosen in the project browser. Both projects have the same rooms, people, quest id and items."""
    lamp, bell = _adventure(desk, "lamp"), _adventure(desk, "bell", "The Bell Key", 40)
    with _nothing_saved_in_mesh():
        first = _child("mesh:first", REPO, desk, cwd=str(REPO))
        _begins(first)
        _catches_the_thief(first)
        second = _child("mesh:second", REPO, desk, cwd=str(REPO))
        _begins(second, "The Bell Key")
        kept = (bell / "saves" / "quicksave.json").read_bytes()
        back = _child("mesh:back", REPO, desk, cwd=str(REPO))
    assert "Game saved" in first["saved_says"] and first["quit"]["closed"]
    assert first["saved"]["room"] == "harbour" and first["slots"] == [path.stem for path in (lamp / "saves").glob("*.json")]

    assert second["saved"]["quest"] == ["active", "thief"] and "Thief" in second["saved"]["here"], "alive in this project"
    assert second["slots"] == ["quicksave"] == [path.stem for path in (bell / "saves").glob("*.json")]

    assert back["listed"] and "Continue" in back["title"], "the project browser lists it, its title screen has its save"
    _same(first["saved"], back["continued"])
    drawn = back["drawn"]
    assert drawn["player"] > 200 and drawn["hud"]["hp"] == f"{first['saved']['hp']:.0f} / 30", drawn
    assert drawn["hud"]["objective"].startswith("Objective: Bring the key") and drawn["log"][0] == "The Lamp Key", drawn
    assert any("Old Key x1" in line for line in drawn["bag"]), drawn["bag"]
    _finishes(back)
    assert (bell / "saves" / "quicksave.json").read_bytes() == kept


# --------------------------------------------------- 4. a chase over a bridge, down stairs and up again (HD-2D)
@_GL
def test_an_enemy_chases_over_the_bridge_and_the_stairs_and_the_fight_works_on_every_level(desk: Path) -> None:
    """The starter village: the goblin stands at the far end of the east hill, 2 m up. Eight hits end it, two a level."""
    root, changes = _village(desk), list(PLAYER_FIGHTS)
    _enemy(changes, "start", "Goblin", 32 * 32, 24 * 32 + 18, 64.0, Health={"max_hp": 40},
           Combat={"damage": 3, "target_tag": "player"}, EnemyAI={"detect_radius": 440, "lose_radius": 900})
    _apply(root, changes)
    facts = _child("play:bridge", root, desk)
    assert facts["hd2d"] and facts["start"]["player"]["floor"] == "ground" and facts["start"]["goblin"]["up"] == 2.0
    assert facts["start"]["seen"] > 200
    (hero, goblin, hp), (hero_back, goblin_back, hp_back) = facts["saved"], facts["loaded"]
    f5_f9 = f"F5 and F9 in the middle of the fight on the bridge: {facts['saved']} / {facts['loaded']}"
    for one, away in ((hero, facts["away"][0]), (goblin, facts["away"][1])):
        assert abs(one["at"][0] - away["at"][0]) > 1, f"both were elsewhere when F9 was pressed: {facts['saved']} / {facts['away']}"
    assert hp == hp_back == 30.0, f5_f9
    for one, back in ((hero, hero_back), (goblin, goblin_back)):  # (a few frames apart: the goblin may have taken a step)
        assert one["up"] == back["up"] == 2.0 and one["floor"] == back["floor"], f5_f9
        assert all(abs(x - y) <= 0.3 for x, y in zip(one["at"], back["at"], strict=True)), f5_f9
    parts = {name: facts[name] for name in ("bridge", "stairs", "grass", "hill")}
    for name, part in parts.items():
        lured, fight = part["lured"], part["fight"]
        assert set(lured["walked"]) == {"arrived"} and lured["gap"] <= 0.2, f"{name}: its feet stay on the floors: {lured}"
        assert [amount for who, amount in fight["blows"] if who == "Goblin"] == [5.0, 5.0], f"{name}: {fight}"
        assert "Player" in [who for who, _amount in fight["blows"]], f"{name}: it hits back: {fight}"
        assert fight["seen"][0] > 200 and (fight["seen"][1] > 200 or name == "hill"), f"{name}: both are drawn: {fight}"
    floors = [[str(floor).split("/")[0].rstrip("_123") for floor in part["lured"]["floors"] if floor] for part in parts.values()]
    assert (floors[0][0], floors[0][-1]) == ("plateau_east", "bridge"), "from the east hill over the bridge"
    assert floors[1] == ["bridge", "plateau_west", "stairs_west", "stairs_west"][:len(floors[1])] and floors[1][-1] == "stairs_west"
    assert floors[2] == ["stairs_west", "ground"], "down the stairs"
    assert floors[3][:2] == ["ground", "stairs_west"], "and up them again"
    where = {name: (part["fight"]["player"]["up"], (part["fight"]["goblin"] or {}).get("up")) for name, part in parts.items()}
    assert where["bridge"] == (2.0, 2.0) and where["grass"] == (0.0, 0.0) and where["hill"] == (2.0, None), where
    assert 0.3 < where["stairs"][0] < 1.8, where
    end = facts["end"]
    assert end["goblin"] is None and end["player"]["up"] == 2.0
    assert end["hud"]["hp"] == f"{facts['hill']['fight']['hp']:.0f} / 30" and facts["hill"]["fight"]["hp"] < 30, end


# ----------------------------------------------------------------- 5. a room edited after a play-test (HD-2D)
def _rooms(root: Path) -> dict[str, Any]:
    folder = root / "packs" / "core_regions" / "scenes"
    return {path.stem: json.loads(path.read_text(encoding="utf-8")) for path in folder.glob("*.json")}


@_GL
def test_a_filled_room_edited_after_a_play_test_keeps_the_edits_and_nothing_of_the_play(desk: Path) -> None:
    """The starter village (45 structures and its people) with a goblin and a potion. In the play-test the goblin dies, the
    potion is taken and the player goes in and out of the cottage; then the edits, all undone and done again, and saved."""
    root, changes = _village(desk), list(PLAYER_FIGHTS)
    _enemy(changes, "start", "Goblin", 26 * 32, 3.5 * 32 + 18, Health={"max_hp": 10},
           Combat={"damage": 3, "target_tag": "player"}, EnemyAI={"detect_radius": 130})
    potion = {"room": "start", "entity_id": f"@{len(changes)}"}
    changes.extend([{"op": "place_blank", "room": "start", "name": "Potion", "x": 15 * 32, "y": 4 * 32},
                    {"op": "set_picture", "sprite": SIGN, **potion},
                    {"op": "add_behaviour", "behaviour": "PickupCollectible", **potion},
                    {"op": "set_behaviour_param", "behaviour": "PickupCollectible", "param": "item_id",
                     "value": "healing_potion", **potion}])
    _apply(root, changes)
    original, files = _rooms(root), _files(root)
    facts = _child("edit:village", root, desk)
    played = facts["played"]
    assert played["fight"]["gone"] and played["bag"] == {"healing_potion": 1} and played["doors"] == ["cottage", "start"], played
    _same_rooms(facts["opened"], facts["after_play"], "in Studio, before and after the play-test")
    assert not facts["dirty_after_play"] and facts["opened"] != facts["edited"]
    _same_rooms(facts["opened"], facts["undone"], "as opened, and with every edit undone")
    _same_rooms(facts["edited"], facts["redone"], "as edited, and undone and redone")
    assert facts["saved"], "Ctrl+S saves"
    saved, after = _rooms(root), _files(root)
    assert sorted(k for k in {*files, *after} if files.get(k) != after.get(k) and not k.startswith(".mesh/")) == [
        "packs/core_regions/scenes/cottage.json", "packs/core_regions/scenes/start.json"]

    was, now = ({e["id"]: e for e in rooms["start"]["entities"]} for rooms in (original, saved))
    assert [was[i]["name"] for i in was if i not in now] == ["Sign"], "deleted"
    assert [now[i]["name"] for i in now if i not in was] == ["New Sign", "Goblin 2", "Door to Cottage", "Arrival from Cottage"]
    changed = {now[i]["name"]: {k: now[i].get(k) for k in {*was[i], *now[i]} if was[i].get(k) != now[i].get(k)}
               for i in now if i in was and now[i] != was[i]}
    assert list(changed) == ["Potion"] and set(changed["Potion"]) <= {"x", "y"}, changed
    by_name = {e["name"]: e for e in now.values() if "name" in e}  # (the player's is its template's)
    for name, x, y in (("New Sign", 17, 3.4), ("Goblin 2", 30, 4.1), ("Potion", 13, 5.5)):  # (m; its centre, over its feet)
        assert abs(by_name[name]["x"] / 32 - x) < 0.5 and abs(by_name[name]["y"] / 32 - y) < 0.5, (name, by_name[name])
    twins = [{k: v for k, v in by_name[name].items() if k not in ("id", "name", "x", "y")} for name in ("Goblin", "Goblin 2")]
    assert twins[0] == twins[1], "the copy is the goblin as it was made, not as the play-test left it"
    for room in ("start", "cottage"):
        assert {k: v for k, v in saved[room].items() if k != "entities"} == {
            k: v for k, v in original[room].items() if k != "entities"}
    inside = saved["cottage"]["entities"]
    assert inside[:-2] == original["cottage"]["entities"] and [e["name"] for e in inside[-2:]] == [
        "Door to Village", "Arrival from Village"]

    again = _child("edit:again", root, desk)
    _same_rooms(facts["edited"], again["reopened"], "as edited, and saved and opened again")
    _same_rooms(facts["edited"], again["after_play"], "as edited, and after the second play-test")
    assert not again["dirty_after_play"]
    assert again["here"] == sorted([e.get("name", "Player") for e in saved["start"]["entities"]])
    assert (again["start"]["hud"]["hp"], again["start"]["bag"]) == ("30 / 30", {})
    for name, fight in again["fights"].items():
        assert fight["seen"] > 200 and fight["gone"] and {who for who, _amount in fight["blows"]} == {"Player", name}, fight
    assert again["sign"]["said"] == ["Read me! Change what I say in Talk."] and again["sign"]["seen"] > 200
    assert again["potion_seen"] > 200 and again["bag"] == {"healing_potion": 1}
    assert again["door"] == "cottage" and again["cottage"]["seen"] > 200 and again["cottage"]["bag"] == {"healing_potion": 1}
    # Where the new door sets the player down: on the spot made for it inside the Cottage (a floor, beside the new door inside,
    # not the spot of the Cottage's first door to the village), and the way back through the new door inside: to the village,
    # beside the new door there (not at the village's front).
    arrived = [e for e in now.values() if e.get("name") == "Arrival from Cottage"][-1]  # (the newest: not the template's own)
    spot = inside[-1]
    for got, want, what in ((again["cottage"]["at"], spot, "in the Cottage"), (again["way_back"]["at"], arrived, "back in the village")):
        assert abs(got[0] - want["x"]) < 48 and abs(got[1] - want["y"]) < 48, (what, got, (want["x"], want["y"]))
    assert again["cottage"]["floor"] is not None, "a floor of the Cottage under the player, not the void"
    assert again["way_back"]["room"] == "start" and again["way_back"]["seen"] > 200, again["way_back"]


# ------------------------------------------------------------------------- 6. the finished adventure, exported
def test_the_exported_adventure_is_played_to_its_end_without_its_project(desk: Path) -> None:
    root = _adventure(desk, "lamp")
    with _in_folder(root):
        code, said = _mesh("export", "build")
    assert code == 0, said
    shipped = _files(root / "dist" / "bundle")
    other = [f for f, content in _files(root).items() if f.startswith(("assets/", "packs/")) and shipped.get(f) != content]
    assert not other, f"pictures, sounds, rooms or data missing from the export, or not as in the project: {other}"
    game = desk / "Mes jeux \u00e9" / "The Lamp Key"
    game.parent.mkdir()
    shutil.move(str(root / "dist" / "bundle"), str(game))
    shutil.rmtree(root)  # (made by _adventure above)
    before = _files(game)
    first, second = (_child(f"export:{part}", game, desk, exported=True) for part in ("start", "finish"))
    for sitting in (first, second):
        assert Path(sitting["engine"]).resolve().is_relative_to(game.resolve()) and sitting["elsewhere"] == [], sitting["elsewhere"]
        assert Path(sitting["save_dir"]).resolve().is_relative_to((desk / "home").resolve()), sitting["save_dir"]
        assert sitting["quit"]["closed"] and "Quit" in sitting["quit"]["menu"]
        assert not [line for line in sitting["title"] if "Web Demo" in line], sitting["title"]
    _begins(first)
    _catches_the_thief(first)
    assert "Game saved" in first["saved_says"]
    assert "Continue" in second["title"]
    _same(first["saved"], second["continued"])
    assert second["drawn"]["player"] > 200 and second["drawn"]["hud"]["objective"].startswith("Objective: Bring the key")
    _finishes(second)
    assert _files(game) == before, "it wrote nothing into its own folder"
