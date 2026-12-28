"""Conditions work while playing (#951, #653; owner decisions of 2026-12-26): an object whose ``require_flags`` /
``forbid_flags``, or its template's, aren't met is not in the room, and is there in the next frame once they are.

Real hidden GameWindow, its own tick, real saves (tests/_b01_arena.py).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Iterator

import pytest

from engine import optional_arcade
from engine.prefabs import get_prefab_manager
from engine.scene_runtime import room_memory
from tests._b01_arena import PIC, Arena, close_window, hero, hp_of, make_window, set_hp

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens real hidden windows: the gpu lane runs this on MESH_GL_SMOKE=1")]


class Play(Arena):
    def frame(self, n: int = 1) -> None:
        for _ in range(n):
            self.window.on_update(0.05)

    def flag(self, name: str, value: bool = True, frames: int = 1) -> None:
        self.window.set_flag(name, value)
        self.frame(frames)

    def ids(self) -> list[str]:
        return sorted(str(s.mesh_id) for s in self.sprites() if s.mesh_id != "hero")

    def heard(self, event_type: str) -> list[Any]:
        got: list[Any] = []
        self.window.event_bus.subscribe(event_type, got.append)
        return got

    def start(self, *entities: dict[str, Any]) -> None:
        self.write_room(hero(), *entities)
        self.enter()
        self.frame()


@pytest.fixture()
def play(tmp_path: Path) -> Iterator[Play]:
    window = make_window()
    window.paused = False
    try:
        yield Play(window, tmp_path)
    finally:
        close_window(window)
        get_prefab_manager().load(force=True)


def thing(eid: str, *behaviours: str, config: dict[str, Any] | None = None, **fields: Any) -> dict[str, Any]:
    return {"id": eid, "name": eid, "x": 200, "y": 50, "sprite": PIC, "layer": "entities", "behaviours": list(behaviours),
            "behaviour_config": config or {}, **fields}


def foe(eid: str = "wolf", **fields: Any) -> dict[str, Any]:
    return thing(eid, "Health", config={"Health": {"max_hp": 20, "hp": 20}}, tag="enemy", **fields)


def template(name: str, entity: dict[str, Any] | None = None, **beside: Any) -> None:
    get_prefab_manager().put({"id": name, "display_name": name, "tags": [], "entity": {"sprite": PIC, **(entity or {})}, **beside})


def placed(eid: str, prefab: str, **own: Any) -> dict[str, Any]:
    return {"id": eid, "x": 200, "y": 50, "prefab_id": prefab, **own}


# --- whose condition, and there or gone -------------------------------------------------------------------------------

def test_an_objects_own_condition_and_its_templates_bring_it_in_and_take_it_away(play: Play) -> None:
    template("beside", require_flags=["on"])
    template("inside", {"require_flags": ["on"]})
    template("both_places", {"require_flags": ["on"]}, require_flags=["never"])  # (the one inside counts)
    template("child", base="beside")
    play.start(placed("a_beside", "beside"), placed("b_inside", "inside"), placed("c_both", "both_places"),
               placed("d_child", "child"), thing("e_own", require_flags=["on"]), thing("f_until", forbid_flags=["on"]))
    assert play.ids() == ["f_until"]
    play.flag("on")
    assert play.ids() == ["a_beside", "b_inside", "c_both", "d_child", "e_own"]
    play.flag("on", False)
    assert play.ids() == ["f_until"]


def test_an_objects_own_value_counts_over_its_templates_each_flag_list_by_itself(play: Play) -> None:
    template("gate", require_flags=["on"], forbid_flags=["shut"])
    play.start(placed("lifted", "gate", require_flags=[]), placed("own", "gate", require_flags=["other"]))
    assert play.ids() == ["lifted"]
    play.flag("other")
    assert play.ids() == ["lifted", "own"]
    play.flag("shut")  # (still the template's)
    assert play.ids() == []


def test_the_player_is_never_taken_away_or_held_back(play: Play) -> None:
    play.write_room({**hero(), "require_flags": ["never"], "forbid_flags": ["on"]}, thing("door", require_flags=["on"]))
    play.enter()
    play.frame()
    player = play.by_id("hero")
    play.flag("on")
    assert play.by_id("hero") is player and play.ids() == ["door"]


def test_gone_is_gone_for_everything_that_asks_the_room(play: Play) -> None:
    from engine.interaction import resolve_interaction_candidate

    lamp = thing("lamp", "LightSource", "Dialogue", "ListenForEvent", solid=True, x=108, scale=0.5, forbid_flags=["off"], config={
        "LightSource": {"radius": 60}, "Dialogue": {"dialogue_lines": ["Hm."]},
        "ListenForEvent": {"event_type": "ping", "forward_as": "pong"}})
    play.start(lamp)
    window, controller = play.window, play.controller
    sprite, player, pongs = play.by_id("lamp"), play.by_id("hero"), play.heard("pong")
    ran: list[float] = []
    sprite.mesh_behaviours_runtime[1].update = ran.append

    def prompt() -> Any:
        found = resolve_interaction_candidate(window, actor=player)
        return found and found.entity

    assert prompt() is sprite and sprite in controller.solid_sprites and controller.find_entity("lamp") is sprite
    play.flag("off")
    ran.clear()
    window.emit_signal("ping")
    play.frame(3)
    assert play.ids() == [] and prompt() is None and controller.find_entity("lamp") is None
    assert sprite not in controller.solid_sprites and not window.lighting._dynamic_handles and ran == [] and pongs == []
    play.flag("off", False)
    window.emit_signal("ping")
    play.frame(2)
    assert prompt() is sprite and sprite in controller.solid_sprites and controller.find_entity("lamp") is sprite
    assert len(window.lighting._dynamic_handles) == 1 and len(pongs) == 1


def test_a_wall_that_goes_takes_its_shadow_with_it(play: Play) -> None:
    square = [[-16, -16], [16, -16], [16, 16], [-16, 16]]
    play.start(thing("wall", solid=True, occluder_poly=square, forbid_flags=["open"]),
               thing("other", x=300, occluder_poly=square), thing("gate", x=400, occluder_poly=square, require_flags=["open"]))
    lighting = play.window.lighting

    def shadows() -> list[str]:
        assert lighting._shadow_occluders is None or len(lighting._shadow_occluders[1]) == len(lighting._static_occluders)
        return sorted(o["id"].removesuffix("_occluder_poly") for o in lighting._static_occluders)

    assert shadows() == ["other", "wall"]
    play.flag("open")
    assert shadows() == ["gate", "other"]
    assert play.controller.debug_apply_authored_scene_payload(play.controller.get_authored_scene_payload())
    assert shadows() == ["gate", "other"]
    play.flag("open", False)
    assert shadows() == ["other", "wall"]
    play.enter()
    assert shadows() == ["other", "wall"]


# --- going is not dying; coming back ------------------------------------------------------------------------------------

def test_going_is_no_death_no_drop_no_cleared_fight_and_not_removed_for_good(play: Play) -> None:
    wolf = foe(forbid_flags=["peace"])
    wolf["behaviours"].append("DropTable")
    wolf["behaviour_config"]["DropTable"] = {"drops": [{"gold": 5}]}
    play.start(wolf, thing("watch", "EncounterCleared"))
    died, cleared = play.heard("died"), play.heard("encounter_cleared")
    play.flag("peace", frames=3)
    room_memory.remember_removed(play.controller)
    assert died == [] and cleared == [] and play.window.get_counter("gold") == 0
    assert room_memory.removed_ids(play.window, play.controller.room_path) == set()
    play.flag("peace", False, frames=2)
    behaviour = next(b for b in play.by_id("wolf").mesh_behaviours_runtime if type(b).__name__ == "Health")
    behaviour.apply_damage(99)
    play.frame(3)
    assert len(died) == 1 and len(cleared) == 1 and play.window.get_counter("gold") == 5


def test_it_comes_back_as_it_went_and_as_authored_after_the_room_was_left(play: Play) -> None:
    play.start(foe(forbid_flags=["hide"]))
    wolf = play.by_id("wolf")
    play.place(wolf, 260, 70, hp=7)
    play.flag("hide")
    play.flag("hide", False)
    assert play.by_id("wolf") is wolf  # (what pointed at it still does)
    assert (wolf.center_x, wolf.center_y, hp_of(wolf)) == (260, 70, 7)
    play.flag("hide")
    play.enter()
    play.flag("hide", False)
    assert (play.by_id("wolf").center_x, hp_of(play.by_id("wolf"))) == (200, 20)


# --- whose look and wall it is ------------------------------------------------------------------------------------------

def _shown_by(flag: str) -> dict[str, Any]:
    return {"ConditionalActivator": {"require_flags": [flag]}}


def test_a_solid_one_that_show_when_keeps_out_is_not_there_and_no_wall(play: Play) -> None:
    """(2026-12-28: "Show when" keeps an object out of the room, it doesn't hide one that stays.)"""
    play.start(thing("gate", "ConditionalActivator", config=_shown_by("shown"), solid=True, forbid_flags=["gone"]))
    solids = play.controller.solid_sprites
    play.frame(2)
    assert play.ids() == [] and len(solids) == 0
    play.flag("gone")
    for frames in (1, 2):
        play.flag("gone", False, frames)
        assert play.ids() == [] and len(solids) == 0
    play.flag("shown")
    gate = play.by_id("gate")
    assert (gate.visible, gate in solids) == (True, True)
    for value in (True, False):
        play.flag("gone", value)
    assert play.by_id("gate") is gate and (gate.visible, gate in solids) == (True, True)


def test_one_that_show_when_and_its_own_condition_both_allow_is_there_as_a_wall(play: Play) -> None:
    play.start(thing("gate", "ConditionalActivator", config=_shown_by("shown"), solid=True, forbid_flags=["gone"]))
    assert play.ids() == []
    play.flag("gone")
    play.window.set_flag("shown", True)
    play.flag("gone", False, frames=2)
    gate = play.by_id("gate")
    assert (gate.visible, gate.alpha) == (True, 255) and gate in play.controller.solid_sprites


def test_one_the_game_itself_hid_comes_back_hidden(play: Play) -> None:
    play.start(thing("gate", "ConditionalActivator", config={"ConditionalActivator": {"forbid_flags": ["never"]}}, forbid_flags=["gone"]))
    gate = play.by_id("gate")
    gate.visible = False
    for value in (True, False):
        play.flag("gone", value)
    assert play.by_id("gate") is gate and not gate.visible


def test_the_shipped_barrier_whose_show_when_reads_its_own_condition_comes_back_whole(play: Play) -> None:
    play.controller.load_scene("scenes/side_room_01.json")
    play.frame(2)
    barrier = play.by_id("side_room_01_barrier_184_184_0_0")
    look = (barrier.visible, barrier.alpha, barrier in play.controller.solid_sprites)
    assert look[:2] == (True, 255)
    play.flag("demo.side_key_used", frames=2)
    assert not barrier.sprite_lists
    play.flag("demo.side_key_used", False, frames=2)
    assert play.by_id("side_room_01_barrier_184_184_0_0") is barrier
    assert (barrier.visible, barrier.alpha, barrier in play.controller.solid_sprites) == look


def test_show_when_does_not_make_a_wall_of_one_the_player_stands_in(play: Play) -> None:
    play.start(thing("gate", "ConditionalActivator", config=_shown_by("shown"), x=52, solid=True, require_flags=["shut"]))
    solids = play.controller.solid_sprites
    play.window.set_flag("shown", True)
    play.flag("shut", frames=3)
    gate = play.by_id("gate")
    assert gate.visible and gate not in solids
    gate.mesh_behaviours_runtime[0]._active = None  # (its first step, also not a wall until the next look at the player)
    gate.mesh_behaviours_runtime[0].update(0.05)
    assert gate not in solids
    play.flag("shown", False)
    play.by_id("hero").center_x = 400
    play.frame(2)
    assert gate not in solids  # (hidden while it waited: not given back)
    play.flag("shown")
    assert gate in solids


def test_an_opened_door_stays_open(play: Play) -> None:
    play.start(thing("door", "DoorLock", config={"DoorLock": {"unlock_event": "lever"}}, solid=True, forbid_flags=["gone"]))
    door, solids = play.by_id("door"), play.controller.solid_sprites
    assert door in solids
    play.window.event_bus.emit("lever")
    for value in (True, False):
        play.flag("gone", value)
        assert door not in solids
    play.start(thing("door", "DoorLock", config={"DoorLock": {"unlock_event": "lever"}}, solid=True, forbid_flags=["gone"]))
    assert play.by_id("door") not in play.controller.solid_sprites


def test_a_door_opened_while_the_player_stands_in_it_is_no_wall_once_they_step_off(play: Play) -> None:
    play.start(thing("door", "DoorLock", config={"DoorLock": {"unlock_event": "lever"}}, x=52, solid=True, require_flags=["shut"]))
    play.flag("shut")
    play.window.event_bus.emit("lever")
    play.by_id("hero").center_x = 400
    play.window.scene_controller.live_conditions.refresh()  # (before its own next step takes it out again)
    assert play.by_id("door") not in play.controller.solid_sprites


def test_its_own_picture_is_still_its_own_after_another_was_shown(play: Play) -> None:
    other = "assets/sprites/starter_sign.png"
    play.start(thing("grave", "PictureByFlags", forbid_flags=["gone"],
                     config={"PictureByFlags": {"pictures": [{"sprite": other, "require_flags": ["dug"]}]}}))
    grave = play.by_id("grave")
    own = grave.texture
    play.flag("dug")
    dug = grave.texture
    assert dug is not own
    for value in (True, False):
        play.flag("gone", value)
    assert play.by_id("grave") is grave and grave.texture is dug
    play.flag("dug", False)
    assert grave.texture is own


def test_one_that_went_at_night_is_seen_by_day(play: Play) -> None:
    clock = play.window.day_night
    play.start()
    clock.set_hour(12.0)
    play.start(thing("stall", "ConditionalActivator", "TimeOfDayGate", forbid_flags=["gone"],
                     config={"ConditionalActivator": {"forbid_flags": ["never"]}}))
    stall = play.by_id("stall")
    clock.set_hour(23.0)
    play.frame()
    assert not stall.visible
    play.flag("gone")
    clock.set_hour(12.0)
    play.flag("gone", False, frames=2)
    assert (stall.visible, stall.alpha) == (True, 255)


def test_a_defeated_one_does_not_come_back(play: Play) -> None:
    play.start(foe(forbid_flags=["hide"]))
    play.by_id("wolf").mesh_behaviours_runtime[0].apply_damage(99)
    for hidden in (True, False, True, False):
        play.flag("hide", hidden)
    assert play.ids() == []
    play.enter()
    play.frame(2)
    assert play.ids() == []


def test_nor_does_one_defeated_that_had_only_appeared_later(play: Play) -> None:
    play.start(foe(require_flags=["night"]))
    play.flag("night")
    play.by_id("wolf").mesh_behaviours_runtime[0].apply_damage(99)
    play.frame()
    play.enter()
    play.frame(2)
    assert play.ids() == [] and play.window.get_flag("night")


def test_one_that_talks_goes_when_its_talk_is_over(play: Play) -> None:
    play.start(thing("chest", "Dialogue", config={"Dialogue": {"dialogue": {"start": "a", "nodes": {
        "a": {"text": "Take it?", "choices": [{"text": "Yes", "set_flags": {"taken": True}, "next": "b"}]},
        "b": {"text": "It is empty now."}}}}}, forbid_flags=["taken"]))
    talk = play.by_id("chest").mesh_behaviours_runtime[0]
    talk.on_interact(play.window, play.by_id("hero"))
    talk._handle_submitted_choice(play.window.ui_controller.dialogue_box.submit_choice())
    play.frame(3)
    box = play.window.ui_controller.dialogue_box
    assert play.ids() == ["chest"] and box.get_current_entry()["text"] == "It is empty now."
    box.close()
    play.frame(2)
    assert play.ids() == []


def test_a_wall_that_appears_on_the_player_waits_until_they_step_off(play: Play) -> None:
    play.start(thing("gate", x=52, solid=True, require_flags=["shut"]))
    play.flag("shut")
    gate, solids = play.by_id("gate"), play.controller.solid_sprites
    assert gate not in solids
    play.by_id("hero").center_x = 400
    play.frame()
    assert gate in solids
    play.flag("shut", False)
    play.flag("shut")
    assert gate in solids and len(solids) == 1


@pytest.mark.parametrize("mover, config", [("EnemyAI", {"speed": 80, "detect_radius": 900, "attack_radius": 20}),
                                           ("FollowTarget", {"follow_target": "Hero", "follow_speed": 80})])
def test_a_wall_that_appears_on_an_enemy_or_a_companion_does_not_hold_them(play: Play, mover: str, config: dict[str, Any]) -> None:
    play.start(thing("mover", mover, x=300, config={mover: config}), thing("gate", x=300, solid=True, require_flags=["shut"]))
    walker = play.by_id("mover")
    walker.center_x = 300
    play.flag("shut")
    assert play.by_id("gate") in play.controller.solid_sprites and walker.center_x > 280
    play.frame(40)
    assert walker.center_x < 200


def test_a_save_made_while_the_player_stands_in_it(play: Play) -> None:
    gate = thing("gate", x=52, solid=True, require_flags=["shut"])
    play.start(gate)
    play.flag("shut")
    play.save()
    play.start(gate)
    assert play.load()
    play.frame()
    wall, player = play.by_id("gate"), play.by_id("hero")
    assert (player.center_x, player.center_y) == (50, 50) and wall not in play.controller.solid_sprites
    player.center_x = 400
    play.frame()
    assert wall in play.controller.solid_sprites


# --- one thing sets off the next ----------------------------------------------------------------------------------------

def _sets(flag: str, value: bool, event: str = "scene_loaded") -> dict[str, Any]:
    return {"SetGameStateOnEvent": {"event_type": event, "set_flags": {flag: value}}}


def test_a_change_that_sets_off_another_is_seen_the_next_frame(play: Play) -> None:
    play.start(thing("first", "SetGameStateOnEvent", config=_sets("two", True), require_flags=["one"]),
               thing("second", require_flags=["two"]))
    play.flag("one")
    assert play.ids() == ["first"] and play.window.get_flag("two")
    play.frame()
    assert play.ids() == ["first", "second"]


def test_two_that_switch_each_other_take_one_turn_a_frame_and_never_hang_one(play: Play) -> None:
    play.start(thing("day", forbid_flags=["night"]), thing("moon", require_flags=["night"]))
    conditions, turns = play.controller.live_conditions, []
    come = conditions._come

    def and_switch(gated: Any) -> None:
        come(gated)
        turns.append(gated.entity["id"])
        play.window.set_flag("night", gated.entity["id"] == "day")

    conditions._come = and_switch
    play.window.set_flag("night", True)
    seen = []
    for _ in range(6):
        play.frame()
        seen.append(play.ids())
    assert seen == [["moon"], ["day"]] * 3 and turns == ["moon", "day"] * 3


# --- what an object does as the room starts ---------------------------------------------------------------------------

def test_one_that_appears_later_has_its_own_start_once(play: Play) -> None:
    config = {"SetGameStateOnEvent": {"event_type": "scene_loaded", "inc_counters": {"by_bus": 1}},
              "ListenForEvent": {"event_type": "scene_loaded", "forward_as": "by_queue", "once": False},
              "Dialogue": {"dialogue_lines": ["I am here."], "auto_start": True}}
    play.start(thing("late", *config, config=config, require_flags=["on"]),
               thing("early", "SetGameStateOnEvent", config={"SetGameStateOnEvent": {"event_type": "scene_loaded",
                                                                                    "inc_counters": {"early": 1}}}))
    queued, box = play.heard("by_queue"), play.window.ui_controller.dialogue_box
    assert play.window.get_counter("early") == 1 and not box.is_active()
    play.flag("on", frames=3)
    assert play.window.get_counter("by_bus") == 1 and len(queued) == 1 and play.window.get_counter("early") == 1
    assert box.get_current_entry()["text"] == "I am here."
    play.window.input.press(optional_arcade.arcade.key.E)
    play.frame()
    play.window.input.release(optional_arcade.arcade.key.E)
    for value in (False, True):
        play.flag("on", value, frames=3)
    assert play.ids() == ["early", "late"]
    assert play.window.get_counter("by_bus") == 1 and len(queued) == 1 and not box.is_active()


def test_one_that_comes_as_the_room_starts_has_its_start_once(play: Play) -> None:
    config = {"SetGameStateOnEvent": {"event_type": "scene_loaded", "inc_counters": {"by_bus": 1}},
              "ListenForEvent": {"event_type": "scene_loaded", "forward_as": "by_queue", "once": False}}
    queued = play.heard("by_queue")
    play.start(thing("early", "SetGameStateOnEvent", config=_sets("on", True)), thing("late", *config, config=config, require_flags=["on"]))
    play.frame(3)
    assert play.ids() == ["early", "late"] and play.window.get_counter("by_bus") == 1 and len(queued) == 1


def test_one_that_goes_before_the_start_reached_it_has_it_when_it_is_back(play: Play) -> None:
    config = {"SetGameStateOnEvent": {"event_type": "scene_loaded", "inc_counters": {"by_bus": 1}},
              "ListenForEvent": {"event_type": "scene_loaded", "forward_as": "by_queue", "once": False}}
    queued = play.heard("by_queue")
    play.start(thing("late", *config, config=config, forbid_flags=["on"]), thing("early", "SetGameStateOnEvent", config=_sets("on", True)))
    assert play.ids() == ["early"] and queued == []
    for value in (False, True, False):
        play.flag("on", value, frames=2)
    assert play.ids() == ["early", "late"] and play.window.get_counter("by_bus") == 1 and len(queued) == 1


def _scene(**config: Any) -> dict[str, Any]:
    return {"SequencePlayer": {"steps": [{"type": "signal", "event": "began"}], "auto_start": True, **config}}


@pytest.mark.parametrize("config, began", [
    (_scene(), "began"), (_scene(once=False), "began"),
    ({"Dialogue": {"dialogue_lines": ["I am here."], "auto_start": True}}, "dialogue_line"),
    ({"Dialogue": {"dialogue_lines": ["I am here."], "auto_start": True, "once": True}}, "dialogue_line"),
    ({"Timer": {"duration": 0.05, "timer_event": "began"}}, "began")])
@pytest.mark.parametrize("later", [False, True])
def test_what_starts_by_itself_starts_once_a_visit(play: Play, config: dict[str, Any], began: str, later: bool) -> None:
    heard = play.heard(began)
    play.window.set_flag("gone", later)
    play.start(thing("one", *config, config=config, forbid_flags=["gone"]))
    play.flag("gone", False, frames=3)
    for _ in range(3):
        if (box := play.window.ui_controller.dialogue_box) is not None:
            box.close()
        play.frame(2)
        for value in (True, False):
            play.flag("gone", value, frames=3)
            assert play.ids() == ([] if value else ["one"])
    assert len(heard) == 1
    play.enter()
    play.frame(3)
    assert len(heard) == 2  # (another visit)


def test_what_still_waits_to_start_by_itself_goes_on_waiting(play: Play) -> None:
    play.start(thing("one", "Dialogue", forbid_flags=["gone"], config={"Dialogue": {
        "dialogue_lines": ["I am here."], "auto_start": True, "require_flags": ["met"]}}))
    box = play.window.ui_controller.dialogue_box
    for value in (True, False):
        play.flag("gone", value, frames=2)
    assert not box.is_active()
    play.flag("met", frames=2)
    assert box.is_active() and box.get_current_entry()["text"] == "I am here."


def _once(event: str) -> dict[str, dict[str, Any]]:
    return {"ListenForEvent": {"event_type": event, "once": True, "forward_as": "done"},
            "SetGameStateOnEvent": {"event_type": event, "once": True, "inc_counters": {"done": 1}},
            "SequencePlayer": {"start_event": event, "steps": [{"type": "signal", "event": "done"}]},
            "QuestProgressOnEvent": {"event_type": event, "once": True, "quest_id": "q"},
            "DamageOnTouch": {"target_name": "Hero", "once": True, "damage": 1},
            "TriggerZone": {"trigger_radius": 90, "trigger_target": "Hero", "on_trigger": "done"},
            "SceneTransition": {"event_type": event, "once": True, "target_scene": "next.json"},
            "EncounterCleared": {"enemy_tag": "enemy", "clear_event": "done"},
            "PickupCollectible": {"remove_on_collect": False}}


@pytest.mark.parametrize("name", sorted(_once("ping")))
def test_a_once_stays_used_up_when_it_is_back(play: Play, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    done: list[Any] = play.heard("done")
    play.window.event_bus.subscribe("collected", done.append)
    monkeypatch.setattr(play.window, "request_scene_change", lambda *_a, **_k: done.append("door"))
    monkeypatch.setattr(play.window, "quest_manager", type("Quests", (), {"request_progress": lambda *_: done.append("quest") or True})())
    monkeypatch.setattr(play.window, "on_damage", lambda *_a, **_k: done.append("hurt"))
    play.start(thing("one", name, x=60, config={name: _once("ping")[name]}, forbid_flags=["gone"]))

    def happens() -> int:
        wolf = play.spawn(foe("pack"))
        play.frame(2)
        wolf.remove_from_sprite_lists()
        play.window.emit_signal("ping")
        if name == "PickupCollectible":
            play.by_id("one").mesh_behaviours_runtime[0].on_interact(play.window, play.by_id("hero"))
        play.frame(3)
        return len(done) + int(play.window.get_counter("done"))

    assert happens() == 1
    for value in (True, False):
        play.flag("gone", value, frames=2)
    assert play.ids() == ["one"] and happens() == 1


def test_a_looted_chest_without_an_id_stays_looted(play: Play) -> None:
    chest = thing("chest", "RewardChest", config={"RewardChest": {"gold": 5}}, forbid_flags=["gone"])
    del chest["id"]
    play.start(chest)
    for _ in range(3):
        play.named("chest")[0].mesh_behaviours_runtime[0].on_interact(play.by_id("hero"))
        for value in (True, False):
            play.flag("gone", value)
    assert play.window.get_counter("gold") == 5


def test_an_error_in_ones_start_is_logged_and_the_others_come(play: Play, monkeypatch: pytest.MonkeyPatch,
                                                              capsys: pytest.CaptureFixture[str]) -> None:
    from engine.behaviours.listen_for_event import ListenForEvent
    from engine.behaviours.set_game_state_on_event import SetGameStateOnEvent

    def broken(*_: Any) -> None:
        raise ValueError("a behaviour's mistake")

    config = {"ListenForEvent": {"event_type": "scene_loaded", "forward_as": "by_queue"}, **_sets("two", True)}
    play.start(thing("a_broken", *config, config=config, require_flags=["on"]), thing("b_fine", require_flags=["on"]))
    monkeypatch.setattr(ListenForEvent, "on_event", broken)
    monkeypatch.setattr(SetGameStateOnEvent, "on_event", broken)
    monkeypatch.setattr(play.window, "strict_mode", False)
    play.flag("on")
    assert play.ids() == ["a_broken", "b_fine"]
    assert "a behaviour's mistake" in capsys.readouterr().out


# --- another room is on its way -----------------------------------------------------------------------------------------

def _new_game(play: Play) -> None:
    from engine.game_state_controller import reset_session
    from engine.scene_runtime.transitions import mark_new_game_fade

    reset_session(play.window)
    play.window.request_scene_change(str(play.room))
    mark_new_game_fade(play.controller)


def _load(play: Play) -> None:
    assert play.manager.load_game("slot1")


def _respawn(play: Play) -> None:
    play.window.engine_config.defeat_mode, play.window.engine_config.respawn_room = "respawn", str(play.room)
    play.by_id("hero").mesh_behaviours_runtime[0].apply_damage(99)
    play.window.set_flag("intro_done", False)


@pytest.mark.parametrize("fade", [True, False])
@pytest.mark.parametrize("leave", [_new_game, _load, _respawn])
def test_the_old_room_does_nothing_once_another_is_asked_for(play: Play, leave: Any, fade: bool) -> None:
    intro = thing("intro", "SetGameStateOnEvent", forbid_flags=["intro_done"],
                  config={"SetGameStateOnEvent": {"event_type": "scene_loaded", "inc_counters": {"intros": 1}}})
    leaver = thing("leaver", forbid_flags=["gone"])
    play.start(intro, leaver)
    play.save()
    play.flag("intro_done")
    play.enter()
    play.frame()
    assert play.ids() == ["leaver"] and play.window.get_counter("intros") == 1
    play.window.engine_config.scene_fade_enabled = fade
    old = play.controller.live_conditions
    leave(play)
    frames = 0
    while play.controller.live_conditions is old:
        assert play.ids() == ["leaver"] and frames < 60
        play.window.set_flag("gone", frames % 2 == 0)
        play.frame()
        frames += 1
    assert (frames > 3) is fade
    play.window.set_flag("gone", False)
    play.frame(3)
    assert play.ids() == ["intro", "leaver"]
    assert play.window.get_counter("intros") == {_new_game: 1, _load: 2, _respawn: 2}[leave]


def test_going_and_coming_leaves_nothing_behind(play: Play) -> None:
    play.start(thing("lamp", "ListenForEvent", "SetGameStateOnEvent", config=_sets("two", True, "ping"), forbid_flags=["off"]))
    bus, tracked = play.window.event_bus, len(play.controller._scene_event_unsubscribes)
    listeners = len(bus.listeners("ping"))
    for value in (True, False) * 5:
        play.flag("off", value)
    assert (len(play.controller._scene_event_unsubscribes), len(bus.listeners("ping"))) == (tracked, listeners)


# --- what points at one that has gone -----------------------------------------------------------------------------------

def test_what_points_at_one_that_has_gone_goes_on(play: Play) -> None:
    villager = thing("villager", "Vendor", "Health", tag="friend", x=120, forbid_flags=["hide"],
                     config={"Vendor": {"items": [{"item_id": "healing_potion", "price": 1}]}, "Health": {"max_hp": 9, "hp": 9}})
    play.start(villager,
               thing("bandit", "EnemyAI", "Combat", x=160, tag="enemy", config={"EnemyAI": {"target_tag": "friend"}}),
               thing("archer", "RangedEnemyAI", "Shooter", x=260, tag="enemy", config={"RangedEnemyAI": {"target_tag": "friend"},
                                                                                      "Shooter": {"target_tag": "friend"}}),
               thing("dog", "FollowTarget", x=140, config={"FollowTarget": {"follow_target": "villager"}}))
    window = play.window
    window.engine_config.strict_mode = window.strict_mode = True  # (a behaviour's failure would end the frame)
    play.frame(5)
    friend = play.by_id("villager")
    friend.mesh_behaviours_runtime[0].on_interact(window, play.by_id("hero"))
    from engine.cutscene_controller import Cutscene, CutsceneStep

    window.cutscene_controller.cutscenes["walk"] = Cutscene("walk", [
        CutsceneStep("move_entity", {"entity": "villager", "x": 300, "duration": 5.0}), CutsceneStep("camera_focus", {"entity": "villager"}),
        CutsceneStep("set_flag", {"flag": "scene_done"})])
    assert window.cutscene_controller.play_cutscene("walk")
    play.frame(2)
    play.flag("hide", frames=10)
    assert "villager" not in play.ids() and window.get_flag("scene_done") and window.cutscene_controller.active is None
    window.on_draw()
    play.flag("hide", False, frames=5)
    assert play.by_id("villager") is friend


# --- saves --------------------------------------------------------------------------------------------------------------

def _reported() -> list[str]:
    """What the last load had to say about objects."""
    from engine.save_runtime import io as save_io

    found = save_io.get_save_runtime_diagnostics_snapshot()["last_load_attempt"]["diagnostics"]["diagnostics"]
    return [d["code"] for d in found if ".entit" in d["code"]]


def _flags_in(save: dict[str, Any]) -> dict[str, Any]:
    return save["state"]["flags"]


def test_a_save_made_while_it_is_gone_brings_it_back_as_it_went(play: Play) -> None:
    play.start(foe(forbid_flags=["hide"]), thing("rock"))
    play.place(play.by_id("wolf"), 260, 70, hp=7)
    play.flag("hide")
    save = play.save()
    assert [(e["reason"], e["record"]["mesh_id"]) for e in save["saved_entities"]["unresolved"]] == [("condition", "wolf")]
    play.start(foe(forbid_flags=["hide"]), thing("rock"))
    assert play.load()
    play.frame()
    assert play.ids() == ["rock"] and play.toasts() == ["Game loaded"] and play.held() == [] and _reported() == []
    again = play.save("slot2")  # (and once more, still gone)
    assert again["saved_entities"]["unresolved"] == save["saved_entities"]["unresolved"]
    play.flag("hide", False)
    assert (play.by_id("wolf").center_x, hp_of(play.by_id("wolf"))) == (260, 7)
    assert play.save("slot3")["saved_entities"]["unresolved"] == []


def test_an_older_save_with_one_there_whose_condition_is_not_met(play: Play) -> None:
    """As a save made when a template's condition was ignored: the object is in it, its flag isn't set."""
    template("sentry", {"tag": "enemy", "behaviours": ["Health"], "behaviour_config": {"Health": {"max_hp": 20, "hp": 20}}},
             require_flags=["hard"])
    play.start(placed("guard", "sentry"))
    play.flag("hard")
    set_hp(play.by_id("guard"), 5)
    save = play.save()
    _flags_in(save)["hard"] = False
    play.slot().write_text(json.dumps(save), encoding="utf-8")
    assert play.load()
    play.frame(2)
    assert play.ids() == [] and play.toasts() == ["Game loaded"] and _reported() == []
    play.flag("hard")
    assert hp_of(play.by_id("guard")) == 5


def test_one_without_an_id_is_told_by_its_name_when_no_other_has_it(play: Play) -> None:
    def nameless(name: str, x: float) -> dict[str, Any]:
        return {k: v for k, v in foe(forbid_flags=["hide"], x=x, name=name).items() if k != "id"}

    play.start(nameless("Wolf", 200), nameless("Twin", 260), nameless("Twin", 300))
    for sprite in play.sprites():
        if sprite.mesh_name != "Hero":
            set_hp(sprite, 7)
    play.flag("hide")
    play.save()
    assert [e["record"]["entity_id"] for e in play.unresolved()] == ["Wolf"]
    assert play.load()
    play.flag("hide", False)
    assert [hp_of(s) for s in play.named("Wolf") + play.named("Twin")] == [7, 20, 20]
    assert play.toasts() == ["Game loaded"]


def test_one_a_game_made_under_its_name_does_not_give_it_its_state(play: Play) -> None:
    wolf = {k: v for k, v in foe(forbid_flags=["hide"], name="Wolf").items() if k != "id"}
    for x in (240, 270, 300, 330):
        play.window.set_flag("hide", False)
        play.start(wolf)
        set_hp(play.named("Wolf")[0], 7)
        play.flag("hide")
        play.spawn({k: v for k, v in wolf.items() if k != "forbid_flags"} | {"x": x}, hp=3)
        play.save()
        assert play.load()
        play.flag("hide", False)
        assert [(s.center_x, hp_of(s)) for s in play.named("Wolf")] == [(200, 7)]


def test_the_newer_of_two_records_counts(play: Play) -> None:
    play.start(foe(forbid_flags=["hide"]))
    set_hp(play.by_id("wolf"), 7)
    play.flag("hide")
    play.save()
    old = play.unresolved()
    play.flag("hide", False)
    set_hp(play.by_id("wolf"), 2)
    play.window.game_state.flags["hide"] = True
    data = play.save()  # (as a version without conditions wrote it: there, and the older record carried on)
    data["saved_entities"]["unresolved"] = old
    play.slot().write_text(json.dumps(data), encoding="utf-8")
    assert play.load()
    play.flag("hide", False)
    assert hp_of(play.by_id("wolf")) == 2
    assert play.held() == []


def test_a_load_says_nothing_of_one_that_is_gone_in_the_room_it_is_made_in(play: Play, monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.save_runtime import payloads

    play.start(foe(forbid_flags=["hide"]))
    play.save()
    play.flag("hide")
    said: list[Any] = []
    monkeypatch.setattr(payloads, "_finalize_apply_diagnostics", lambda found, _out: said.extend(d for d in found if ".entit" in d.code))
    assert play.load()
    assert said == [] and play.ids() == ["wolf"]


def test_a_defeated_one_stays_away_after_a_load_whatever_its_condition_does(play: Play) -> None:
    play.start(foe(forbid_flags=["hide"]))
    play.by_id("wolf").mesh_behaviours_runtime[0].apply_damage(99)
    play.frame()
    play.save()
    play.start(foe(forbid_flags=["hide"]))
    assert play.load()
    for hidden in (True, False):
        play.flag("hide", hidden)
    assert play.ids() == []


# --- the shipped rooms ------------------------------------------------------------------------------------------------

def test_episode_4_has_only_the_sentries_of_the_chosen_way_and_a_door_once_it_is_unlocked(play: Play) -> None:
    """#951's acceptance: with no way chosen all three sentries, the reward and the exit were there."""
    play.controller.load_scene("scenes/episode_04_ep04.json")

    def there() -> list[str]:
        short = (str(s.mesh_id).removeprefix("episode_04_ep04_") for s in play.sprites())
        return sorted(i for i in short if i.startswith(("sentry", "exit", "reward")) and not i.endswith("ctrl"))

    play.frame()
    assert there() == []
    play.flag("ep04.hard_mode")
    assert there() == ["sentry_hard_a", "sentry_hard_b"]
    play.window.set_flag("ep04.hard_mode", False)
    play.flag("ep04.easy_mode")
    assert there() == ["sentry_easy"]
    play.flag("ep04.exit_unlocked")
    assert there() == ["exit_door", "reward_cache", "sentry_easy"]


def test_the_ambush_exit_is_there_in_the_same_visit(play: Play) -> None:
    """#653: "Ambush cleared. Gate unlocked.", and no exit until the player had left and come back."""
    play.controller.load_scene("packs/core_regions/scenes/Act1_Chapter2_Ambush.json")
    play.frame()

    def exits() -> list[str]:
        return [s.mesh_name for s in play.sprites() if s.mesh_name == "ToRuinedGateFromAmbush"]

    assert exits() == []
    play.flag("act1_ch2_ambush_cleared")
    assert exits() == ["ToRuinedGateFromAmbush"]


# --- elsewhere ------------------------------------------------------------------------------------------------------------

def test_a_room_built_anew_by_an_edit_while_playing_goes_on_watching(play: Play) -> None:
    play.start(thing("door", require_flags=["on"]))
    assert play.controller.debug_apply_authored_scene_payload(play.controller.get_authored_scene_payload())
    play.flag("on")
    assert play.ids() == ["door"]
    assert play.controller.debug_apply_authored_scene_payload(play.controller.get_authored_scene_payload())
    play.flag("on", False)
    assert play.ids() == []


def test_a_room_without_conditions_asks_for_no_flag(play: Play) -> None:
    play.start(thing("rock"))
    asked: list[str] = []
    play.controller.live_conditions._get_flag = lambda name, _default: bool(asked.append(name))
    play.frame(3)
    assert asked == []


def test_nothing_is_weighed_again_while_the_flags_stay_as_they_are(play: Play, monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.scene_runtime import live_conditions

    play.start(thing("door", require_flags=["on"]), thing("rock", forbid_flags=["off"]))
    asked: list[Any] = []
    real = live_conditions.entity_passes_flag_gates
    monkeypatch.setattr(live_conditions, "entity_passes_flag_gates", lambda e, **k: (asked.append(e["id"]), real(e, **k))[1])
    play.frame(3)
    play.flag("another")
    assert asked == []
    play.flag("on")
    assert asked == ["door", "rock"]
    play.frame(3)
    assert len(asked) == 2


def test_the_online_server_sees_a_templates_condition(play: Play, tmp_path: Path) -> None:
    from mesh_net.scene_room import flag_gates

    template("sentry", require_flags=["hard"])
    room = play.write_room(hero(), placed("guard", "sentry"))
    scene = play.window.scene_loader.load_scene(str(room))
    assert flag_gates(scene) == ([], ["guard"], [])


def test_studio_shows_them_see_through_while_editing_and_by_their_flags_in_a_play_test(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "tooling"))
    from hd2d_studio_demo import StudioDriver

    from engine.project_scaffold import create_project

    project = tmp_path / "game"
    create_project(project, "Gates", template_id="topdown_adventure")
    room = project / "packs/core_regions/scenes/start.json"
    doc = json.loads(room.read_text(encoding="utf-8"))
    doc["entities"] += [thing("gate", x=300, y=200, require_flags=["on"], sprite="assets/sprites/starter_sign.png"),
                        thing("sign", x=360, y=200, forbid_flags=["on"], sprite="assets/sprites/starter_sign.png")]
    room.write_text(json.dumps(doc), encoding="utf-8")
    d = StudioDriver(project)
    try:
        d.window.audio.set_muted(True)

        def alphas() -> dict[str, int]:
            return {s.mesh_id: s.alpha for s in d.window.scene_controller.all_sprites if s.mesh_id in ("gate", "sign")}

        assert alphas() == {"gate": 110, "sign": 255}
        d.studio.play()
        d.advance(5)
        assert alphas() == {"sign": 255}
        d.window.set_flag("on", True)
        d.advance(2)
        assert alphas() == {"gate": 255}
        d.studio.stop()
        d.advance(2)
        assert alphas() == {"gate": 110, "sign": 255}
    finally:
        d.close()


@pytest.mark.parametrize("this_visit", [True, False], ids=["looted this visit", "looted an earlier visit"])
def test_what_a_game_makes_under_its_id_meanwhile_does_not_empty_its_memory(play: Play, this_visit: bool) -> None:
    """Room memory forgets one that is gone for good when another is made under its id; one its condition keeps out isn't."""
    chest = thing("chest", "RewardChest", config={"RewardChest": {"gold": 5}}, forbid_flags=["away"])
    play.start(chest)
    play.by_id("chest").mesh_behaviours_runtime[0].on_interact(play.by_id("hero"))
    play.flag("away")
    if not this_visit:
        play.enter()
        play.frame()
    assert play.ids() == []
    other = play.spawn(thing("chest", "RewardChest", config={"RewardChest": {"gold": 7}}))
    other.remove_from_sprite_lists()

    def looted() -> bool:
        return play.by_id("chest").mesh_behaviours_runtime[0].looted

    play.save()
    play.flag("away", False)
    assert looted()
    assert play.load() and play.window.get_flag("away")
    play.frame()
    play.flag("away", False)
    assert looted()


@pytest.mark.parametrize("slip", ["a field it doesn't have", "a failing hand-over", "one added by hand"])
def test_an_error_as_one_comes_back_is_its_own(play: Play, monkeypatch: pytest.MonkeyPatch, slip: str) -> None:
    from engine.behaviours.listen_for_event import ListenForEvent
    from engine.scene_runtime import live_conditions

    def broken(*_: Any) -> None:
        raise ValueError("a behaviour's mistake")

    config = {"ListenForEvent": {"event_type": "ping", "forward_as": "pong"}}
    play.start(thing("a_broken", *config, config=config, forbid_flags=["away"]), foe("b_fine", forbid_flags=["away"]))
    monkeypatch.setattr(play.window, "strict_mode", False)
    said: list[str] = []
    monkeypatch.setattr(live_conditions.logger, "error", lambda text, *args: said.append(text % args))
    if slip == "a field it doesn't have":
        monkeypatch.setattr(ListenForEvent, "VISIT_FIELDS", ("_no_such_field",))
    elif slip == "a failing hand-over":
        monkeypatch.setattr(ListenForEvent, "take_over", broken)
    else:
        play.by_id("a_broken").mesh_behaviours_runtime.append(type("Own", (), {"update": lambda self, dt: None})())
    for _ in range(3):
        play.flag("away")
        assert play.ids() == []
        play.flag("away", False)
        assert play.ids() == ["a_broken", "b_fine"]
    assert len(said) == (0 if slip == "one added by hand" else 3) and all("ListenForEvent on a_broken" in s for s in said), said
