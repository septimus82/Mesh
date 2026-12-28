"""Show when keeps an object OUT of the room (owner decision of 2026-12-28): a hidden enemy no longer thinks or can be
hit, a hidden door is no door, and what points at it by name finds nothing, quietly, until it shows.

Real hidden GameWindow, its own tick, real saves (tests/_b01_arena.py), as tests/test_live_conditions.py.
"""
from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from engine import optional_arcade
from engine.behaviours.health import Health
from engine.events import MeshEvent
from engine.prefabs import get_prefab_manager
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


# --- review r1: what an object that goes leaves unfinished -----------------------------------------------------------

def poke(play: Play) -> None:
    """An event queued for the next frame (as a game's own code or a behaviour's sends one)."""
    play.window._mesh_event_queue.append(MeshEvent("poke", {}))


def chest(*, own: bool, actions: list[dict[str, Any]]) -> dict[str, Any]:
    """A giver: its last answer clears the flag that keeps it in the room (its own flags, or its Show when) and sends
    "answer"; another behaviour of the same object turns "answer" into the "gift"."""
    gate = {"require_flags": ["open"]} if own else {}
    out = thing("chest", "ActionListRunner", "EmitEventOnEvent", **gate, config={
        "ActionListRunner": {"listen_events": ["poke"], "actions": actions},
        "EmitEventOnEvent": {"listen_event": "answer", "emit_event": "gift"},
        **({} if own else {"ConditionalActivator": {"require_flags": ["open"]}})})
    if not own:
        out["behaviours"].append("ConditionalActivator")
    return out


ANSWER = [{"type": "clear_flag", "flag": "open"}, {"type": "emit_event", "event_type": "answer"}]


@pytest.mark.parametrize("own", [True, False], ids=["own flags", "Show when"])
def test_an_answer_that_sends_its_giver_away_still_gives_the_gift(play: Play, own: bool) -> None:
    play.start(chest(own=own, actions=ANSWER))
    play.flag("open")
    gift = play.heard("gift")
    poke(play)
    play.frame(3)
    assert "chest" not in play.ids()  # (it went)
    assert len(gift) == 1  # (and the gift came: once)


def test_the_gift_comes_once_even_when_the_object_comes_back_and_goes_again(play: Play) -> None:
    play.start(chest(own=True, actions=ANSWER))
    play.flag("open")
    gift = play.heard("gift")
    poke(play)
    play.frame(3)
    play.flag("open")
    play.frame(2)
    assert "chest" in play.ids() and len(gift) == 1  # (back: nothing is sent again)


def test_two_that_answer_each_other_on_the_way_out_end(play: Play) -> None:
    def twin(eid: str, listen: str, send: str) -> dict[str, Any]:
        return thing(eid, "EmitEventOnEvent", require_flags=["open"],
                     config={"EmitEventOnEvent": {"listen_event": listen, "emit_event": send}})
    play.start(twin("a", "ping", "pong"), twin("b", "pong", "ping"), chest(own=True, actions=[
        {"type": "clear_flag", "flag": "open"}, {"type": "emit_event", "event_type": "ping"}]))
    play.flag("open")
    poke(play)
    play.frame(6)  # (no endless loop: each is handed what is queued once, as it goes)
    assert not {"a", "b"} & set(play.ids())


def test_a_save_made_in_the_frame_it_went_keeps_what_it_did(play: Play) -> None:
    play.start(chest(own=True, actions=ANSWER))
    play.flag("open")
    gift = play.heard("gift")
    poke(play)
    for _ in range(6):  # (up to the frame it goes: the gift is sent then)
        play.frame()
        if "chest" not in play.ids():
            break
    assert "chest" not in play.ids() and len(gift) == 1
    play.save("a")
    assert play.load("a")
    play.frame(3)
    assert "chest" not in play.ids() and len(gift) == 1  # (still gone, and nothing is sent twice)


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
    spot = thing("landing", tag="spawn_point", x=333, y=77, require_flags=["open"])
    play.start(spot)
    assert "landing" not in play.ids()
    play.window.set_next_spawn_point("landing")
    play.enter()
    play.frame()
    hero_ = play.by_id("hero")
    assert (hero_.center_x, hero_.center_y) == (333, 77)
    play.window.set_flag("open", True)
    play.frame(2)
    assert "landing" in play.ids()
