"""Show when keeps an object OUT of the room (owner decision of 2026-12-28): a hidden enemy no longer thinks or can be
hit, a hidden door is no door, and what points at it by name finds nothing, quietly, until it shows.

Real hidden GameWindow, its own tick, real saves (tests/_b01_arena.py), as tests/test_live_conditions.py.
"""
from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from engine import optional_arcade
from engine.behaviours.emit_event_on_event import EmitEventOnEvent
from engine.behaviours.health import Health
from engine.events import MeshEvent
from engine.prefabs import get_prefab_manager
from engine.scene_runtime.live_conditions import HOLD_FRAMES
from tests._b01_arena import close_window, hp_of, make_window
from tests._b01_arena import hero as player
from tests.test_live_conditions import Play, foe, thing

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens real hidden windows: the gpu lane runs this on MESH_GL_SMOKE=1")]

@pytest.fixture()
def play(tmp_path: Path) -> Iterator[Play]:
    window = make_window()
    window.paused = False
    try:
        yield Play(window, tmp_path)
    finally:
        close_window(window)
        get_prefab_manager().load(force=True)


SHOWN_BY_ON = {"ConditionalActivator": {"require_flags": ["on"]}}


def count_thinking(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Every object whose Health thinks (updates), in order: the test's probe, with no behaviour of its own to register."""
    thought: list[Any] = []
    real = Health.update

    def update(self: Any, dt: float) -> None:
        thought.append(self.entity)
        real(self, dt)

    monkeypatch.setattr(Health, "update", update)
    return thought


def enemy(eid: str = "wolf", **fields: Any) -> dict[str, Any]:
    """An enemy whose only gate is its Show when, with the probe that says whether it thinks."""
    out = foe(eid, **fields)
    out["behaviours"] = ["ConditionalActivator", "Health"]
    out["behaviour_config"] = {**out["behaviour_config"], **SHOWN_BY_ON}
    return out


def health(sprite: Any) -> Any:
    return next(b for b in sprite.mesh_behaviours_runtime if type(b).__name__ == "Health")


def test_a_hidden_enemy_is_not_in_the_room_and_cannot_think_or_be_hit(play: Play, monkeypatch: pytest.MonkeyPatch) -> None:
    thought = count_thinking(monkeypatch)
    play.start(enemy())
    assert play.ids() == [] and play.controller.find_entity("wolf") is None
    play.frame(3)
    play.flag("on")
    wolf = play.by_id("wolf")
    play.frame(2)
    assert thought.count(wolf) >= 2 and wolf.visible
    health(wolf).apply_damage(7)
    play.flag("on", False)
    assert play.ids() == [] and play.window.get_flag("on") is False
    before = thought.count(wolf)
    play.frame(3)
    assert thought.count(wolf) == before and not wolf.sprite_lists  # (it doesn't think; nothing holds it in the room)


def test_it_comes_back_hurt_and_where_it_was(play: Play) -> None:
    play.start(enemy())
    play.flag("on")
    wolf = play.by_id("wolf")
    play.place(wolf, 300, 120)
    health(wolf).apply_damage(7)
    play.flag("on", False)
    assert play.ids() == []
    play.flag("on", True, frames=2)
    back = play.by_id("wolf")
    assert back is wolf and (back.center_x, back.center_y, hp_of(back)) == (300, 120, 13)


def test_a_hidden_wall_is_no_wall_and_a_shown_one_is(play: Play) -> None:
    play.start(thing("gate", "ConditionalActivator", config=SHOWN_BY_ON, solid=True))
    solids = play.controller.solid_sprites
    assert play.ids() == [] and len(solids) == 0
    play.flag("on")
    gate = play.by_id("gate")
    assert gate in solids and gate.visible
    play.flag("on", False)
    assert len(solids) == 0 and play.ids() == []


def test_the_texts_alias_and_params_forms_gate_too(play: Play) -> None:
    play.start(thing("a", "ConditionalActivator", config={"ConditionalActivator": {"flags": "x, y"}}),
               thing("b", "ConditionalActivator", config={"ConditionalActivator": {"forbidden_flags": ["x"]}}),
               {**thing("c"), "behaviours": [{"type": "ConditionalActivator", "params": {"require_flags": ["y"]}}]})
    assert play.ids() == ["b"]
    play.flag("y")
    assert play.ids() == ["b", "c"]
    play.flag("x")
    assert play.ids() == ["a", "c"]


def test_its_own_flags_and_its_show_when_must_both_allow(play: Play) -> None:
    play.start(thing("g", "ConditionalActivator", config=SHOWN_BY_ON, require_flags=["own"]))
    play.flag("own")
    assert play.ids() == []  # (its own flag allows, its Show when doesn't)
    play.flag("on")
    assert play.ids() == ["g"]
    play.flag("own", False)
    assert play.ids() == []


def test_the_player_with_a_show_when_is_never_taken_out_of_the_room(play: Play) -> None:
    """Guards the player's exemption (entity_passes_flag_gates), not the Show when reader: taking the exemption out fails it."""
    hero = {**player(), "behaviours": ["Health", "ConditionalActivator"],
            "behaviour_config": {"Health": {"max_hp": 10, "hp": 10}, **SHOWN_BY_ON}}
    play.write_room(hero)
    play.enter()
    play.frame(2)
    assert play.by_id("hero")  # (in the room, whatever its flags say)


def test_flipping_every_frame_ends_right_and_a_hidden_one_loads_hidden_and_shown_from_a_save(play: Play) -> None:
    play.start(enemy())
    for i in range(7):
        play.flag("on", i % 2 == 0)
    assert play.ids() == ["wolf"]
    play.flag("on", False)
    play.save("hidden")  # (while it is gone)
    play.enter()
    play.frame(2)
    assert play.ids() == [] or play.window.get_flag("on") is False
    assert play.load("hidden")
    play.frame(2)
    assert play.ids() == []
    play.flag("on")
    assert play.ids() == ["wolf"]


def test_an_older_save_that_holds_the_object_while_its_flags_keep_it_out_loads_and_gives_it_back(play: Play) -> None:
    """Saves made when Show when only hid it hold its record, hurt, with the flag unmet."""
    play.start(enemy())
    play.flag("on")
    health(play.by_id("wolf")).apply_damage(9)
    saved = play.save("older")
    records = [r for r in saved["saved_entities"]["entities"] if r.get("mesh_id") == "wolf"]
    assert records, "the save has its record"
    path = play.slot("older")
    for holder in (saved["game_state"]["flags"], saved["state"]["flags"]):
        holder["on"] = False  # (as an older game saved it hidden)
    path.write_text(json.dumps(saved), encoding="utf-8")
    assert play.load("older")
    play.frame(2)
    assert play.ids() == []
    play.flag("on")
    assert hp_of(play.by_id("wolf")) == 11


def test_what_points_at_it_by_name_finds_nothing_quietly_and_a_cutscene_goes_on(play: Play) -> None:
    ghost = thing("ghost", "ConditionalActivator", config=SHOWN_BY_ON, x=150)
    watcher = thing("watcher", "FollowTarget", x=100, config={"FollowTarget": {"follow_target": "ghost", "follow_speed": 600}})
    zone = thing("zone", "TriggerZone", config={"TriggerZone": {"trigger_target": "ghost", "trigger_radius": 400.0,
                                                                "on_trigger": "ghost_near"}})
    play.start(ghost, watcher, zone)
    heard = play.heard("ghost_near")
    cutscenes = play.window.cutscene_controller
    cutscenes.register_cutscenes([{"id": "look", "steps": [
        {"type": "move_entity", "entity": "ghost", "x": 400, "y": 50, "duration": 1.0},
        {"type": "camera_focus", "entity": "ghost"},
        {"type": "start_dialogue", "target": "ghost"},
        {"type": "emit_event", "event": "cutscene_done"}]}])
    done = play.heard("cutscene_done")
    assert cutscenes.play_cutscene("look")
    play.frame(8)
    assert cutscenes.active is None and len(done) == 1  # (every step passed over it; the last one ran)
    assert heard == [] and play.by_id("watcher").center_x == 100
    play.flag("on")
    play.frame(6)
    assert play.by_id("watcher").center_x > 100  # (it kept looking: it follows the one that came)
    assert len(heard) >= 1


# --- review r1, r2: what an object that goes leaves unfinished -------------------------------------------------------

def poke(play: Play) -> None:
    """An event queued for the next frame (as a game's own code or a behaviour's sends one)."""
    play.window._mesh_event_queue.append(MeshEvent("poke", {}))


def away_and_back(play: Play) -> None:
    """Out to another room and back: a pristine copy of this one, its memory kept."""
    mine, other = play.room, play.room.with_name("other.json")
    other.write_text(json.dumps({"name": "Other", "schema_version": 1, "version": 1, "layers": [],
                                 "entities": [player()]}), encoding="utf-8")
    play.room = other
    play.enter()
    play.frame()
    play.room = mine
    play.enter()
    play.frame()


def giver(own: bool, *behaviours: str, config: dict[str, Any], **fields: Any) -> dict[str, Any]:
    """An object kept in the room by its own flags (``own``) or by its Show when, with ``behaviours``."""
    names = [*behaviours, *([] if own else ["ConditionalActivator"])]
    settings = {**config, **({} if own else {"ConditionalActivator": {"require_flags": ["open"]}})}
    return thing("chest", *names, config=settings, **({"require_flags": ["open"]} if own else {}), **fields)


ANSWER = [{"type": "clear_flag", "flag": "open"}, {"type": "emit_event", "event_type": "answer"}]
BOTH = pytest.mark.parametrize("own", [True, False], ids=["own flags", "Show when"])


def run_until(play: Play, done: Callable[[], bool], frames: int = 40) -> int:
    for n in range(frames):
        if done():
            return n
        play.frame()
    return frames


@BOTH
def test_an_answer_that_sends_its_giver_away_still_gives_the_gift(play: Play, own: bool) -> None:
    play.start(giver(own, "ActionListRunner", "EmitEventOnEvent", config={
        "ActionListRunner": {"listen_events": ["poke"], "actions": ANSWER},
        "EmitEventOnEvent": {"listen_event": "answer", "emit_event": "gift"}}))
    play.flag("open")
    gift = play.heard("gift")
    poke(play)
    run_until(play, lambda: "chest" not in play.ids())
    assert "chest" not in play.ids() and len(gift) == 1  # (it went, once its answer was passed on; the gift came once)
    play.frame(3)
    assert len(gift) == 1


@BOTH
def test_the_scene_its_last_answer_started_is_played_before_it_goes(play: Play, own: bool) -> None:
    play.start(giver(own, "ActionListRunner", "SequencePlayer", config={
        "ActionListRunner": {"listen_events": ["poke"], "actions": ANSWER},
        "SequencePlayer": {"start_event": "answer", "lock_player_input": False, "steps": [
            {"type": "wait", "duration": 0.2}, {"type": "signal", "event": "scene_done"}]}}))
    play.flag("open")
    done = play.heard("scene_done")
    poke(play)
    gone = run_until(play, lambda: "chest" not in play.ids())
    assert len(done) == 1 and gone > 3  # (the scene ran to its end first; the object was there, whole, meanwhile)
    play.frame(4)
    play.flag("open")
    assert "chest" in play.ids() and len(done) == 1  # (back: used up, it doesn't play again)


def test_an_action_list_its_last_answer_started_runs_before_it_goes(play: Play) -> None:
    """(Show when only: a list on an object with flags of its own refuses to start once they are gone, as on trunk.)"""
    talker = thing("talker", "ActionListRunner", config={"ActionListRunner": {"listen_events": ["poke"], "actions": ANSWER}})
    play.start(talker, giver(False, "ActionListRunner", config={"ActionListRunner": {"listen_events": ["answer"], "actions": [
        {"type": "delay", "duration": 0.2}, {"type": "emit_event", "event_type": "done"}]}}))
    play.flag("open")
    done = play.heard("done")
    poke(play)
    run_until(play, lambda: "chest" not in play.ids())
    assert len(done) == 1 and "chest" not in play.ids()


@BOTH
def test_it_stays_there_whole_while_it_waits_to_go(play: Play, own: bool) -> None:
    play.start(giver(own, "ActionListRunner", "Health", "EmitEventOnEvent", config={
        "ActionListRunner": {"listen_events": ["poke"], "actions": ANSWER}, "Health": {"max_hp": 20, "hp": 20},
        "EmitEventOnEvent": {"listen_event": "answer", "emit_event": "gift"}}))
    play.flag("open")
    poke(play)
    seen = False
    for _ in range(12):
        play.frame()
        if "chest" in play.ids() and not play.window.get_flag("open"):  # (its flag is gone, it is not yet)
            seen = True
            assert hp_of(play.by_id("chest")) == 20  # (the same object, in the room: it can be hit)
            break
    assert seen


@BOTH
def test_an_object_that_its_event_removes_stays_removed(play: Play, own: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    def remove(self: Any, event: Any) -> None:
        if event.type == "answer":
            self.entity.remove_from_sprite_lists()

    monkeypatch.setattr(EmitEventOnEvent, "on_event", remove)
    play.start(giver(own, "ActionListRunner", "EmitEventOnEvent", config={
        "ActionListRunner": {"listen_events": ["poke"], "actions": ANSWER},
        "EmitEventOnEvent": {"listen_event": "answer", "emit_event": "gift"}}))
    play.flag("open")
    poke(play)
    play.frame(5)
    assert "chest" not in play.ids()
    play.flag("open")
    play.frame(3)
    assert "chest" not in play.ids()  # (removed, not gone: the flag doesn't bring it back)
    away_and_back(play)
    play.flag("open")
    assert "chest" not in play.ids()  # (nor after leaving the room)


@BOTH
def test_the_gift_comes_once_even_when_the_object_comes_back_and_goes_again(play: Play, own: bool) -> None:
    play.start(giver(own, "ActionListRunner", "EmitEventOnEvent", config={
        "ActionListRunner": {"listen_events": ["poke"], "actions": ANSWER},
        "EmitEventOnEvent": {"listen_event": "answer", "emit_event": "gift"}}))
    play.flag("open")
    gift = play.heard("gift")
    poke(play)
    run_until(play, lambda: "chest" not in play.ids())
    play.flag("open")
    play.frame(2)
    assert "chest" in play.ids() and len(gift) == 1  # (back: nothing is sent again)


@BOTH
def test_two_that_answer_each_other_on_the_way_out_end(play: Play, own: bool) -> None:
    def twin(eid: str, listen: str, send: str) -> dict[str, Any]:
        return thing(eid, "EmitEventOnEvent", **{"require_flags": ["open"]}, config={
            "EmitEventOnEvent": {"listen_event": listen, "emit_event": send}})
    play.start(twin("a", "ping", "pong"), twin("b", "pong", "ping"), giver(own, "ActionListRunner", config={
        "ActionListRunner": {"listen_events": ["poke"], "actions": [
            {"type": "clear_flag", "flag": "open"}, {"type": "emit_event", "event_type": "ping"}]}}))
    play.flag("open")
    poke(play)
    play.frame(HOLD_FRAMES + 6)
    assert not {"a", "b", "chest"} & set(play.ids())  # (no endless wait: a plain bound, HOLD_FRAMES frames)


@BOTH
def test_one_that_keeps_sending_itself_events_goes_after_the_bound(play: Play, own: bool) -> None:
    play.start(giver(own, "ActionListRunner", "EmitEventOnEvent", config={
        "ActionListRunner": {"listen_events": ["poke"], "actions": ANSWER},
        "EmitEventOnEvent": {"listen_event": "answer", "emit_event": "answer"}}))  # (answers itself, for ever)
    play.flag("open")
    heard = play.heard("answer")
    poke(play)
    gone = run_until(play, lambda: "chest" not in play.ids(), frames=HOLD_FRAMES + 8)
    assert "chest" not in play.ids() and gone <= HOLD_FRAMES + 4
    assert len(heard) <= HOLD_FRAMES + 3


@BOTH
def test_a_save_and_a_room_change_in_the_frames_it_waits(play: Play, own: bool) -> None:
    def build() -> dict[str, Any]:
        return giver(own, "ActionListRunner", "EmitEventOnEvent", config={
            "ActionListRunner": {"listen_events": ["poke"], "actions": ANSWER},
            "EmitEventOnEvent": {"listen_event": "answer", "emit_event": "gift"}})
    play.start(build())
    play.flag("open")
    poke(play)
    for _ in range(12):  # (the frame its flag is gone and it is still there)
        play.frame()
        if not play.window.get_flag("open"):
            break
    play.save("a")
    assert play.load("a")
    play.frame(4)
    assert "chest" not in play.ids()  # (the save keeps what was the case: its flag is gone, and so is it)
    play.flag("open")
    assert "chest" in play.ids()
    poke(play)
    for _ in range(12):
        play.frame()
        if not play.window.get_flag("open"):
            break
    away_and_back(play)  # (a room change in those frames)
    assert "chest" not in play.ids()


def test_an_action_list_that_hides_its_object_and_waits_finishes(play: Play) -> None:
    waiting = thing("chest", "ActionListRunner", require_flags=["open"], config={"ActionListRunner": {
        "listen_events": ["poke"], "actions": [{"type": "clear_flag", "flag": "open"}, {"type": "delay", "duration": 0.3},
                                               {"type": "emit_event", "event_type": "done"}]}})
    play.start(waiting)
    play.flag("open")
    done = play.heard("done")
    poke(play)
    play.frame(2)
    assert "chest" in play.ids() and done == []  # (it waits for its list: not gone yet)
    play.frame(12)
    assert len(done) == 1 and "chest" not in play.ids()  # (done: then it goes)


def test_a_door_to_an_arrival_spot_that_waits_for_its_flag_lands_on_its_authored_place(play: Play) -> None:
    """The spot as Studio's door makes it: a spawn_id that is neither its id nor its name, asked for in other letters."""
    spot = thing("arrival_door_1_333_77", tag="spawn_point", x=333, y=77, require_flags=["open"], facing="left",
                 spawn_id="From_The_Door")
    spot["name"] = "Arrival from the cottage"
    play.start(spot)
    assert "arrival_door_1_333_77" not in play.ids()
    play.window.set_next_spawn_point("from_the_door")
    play.enter()
    play.frame()
    hero_ = play.by_id("hero")
    assert (hero_.center_x, hero_.center_y) == (333, 77)
    assert hero_.mesh_entity_data.get("facing") == "left"  # (it arrived the way arrivals do: facing, and on its floor in HD-2D)
    play.window.set_flag("open", True)
    play.frame(2)
    assert "arrival_door_1_333_77" in play.ids()


def test_a_spot_found_by_its_name_still_lands_on_its_authored_place(play: Play) -> None:
    play.start(thing("landing", tag="spawn_point", x=333, y=77, require_flags=["open"]))
    play.window.set_next_spawn_point("landing")
    play.enter()
    play.frame()
    assert (play.by_id("hero").center_x, play.by_id("hero").center_y) == (333, 77)
