"""An object kept in the room by flags of its own (``require_flags`` / ``forbid_flags`` in its file) whose last answer takes
those flags away still acts on that answer: its action list and its SetGameStateOnEvent are not held to the object's flags
again (live conditions decide whether the object is there; a behaviour of an object that is, answers an event that was
already on its way). Objects a game makes itself, and a behaviour's own separate flags, work as they did.

Real hidden GameWindow, its own tick (tests/_b01_arena.py). GL-gated: MESH_GL_SMOKE=1.
"""
from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from engine import optional_arcade
from engine.events import MeshEvent
from engine.prefabs import get_prefab_manager
from engine.scene_runtime.live_conditions import HOLD_FRAMES
from tests._b01_arena import close_window, make_window
from tests.test_live_conditions import Play, thing
from tests.test_show_when_gone import ANSWER, giver, poke, run_until

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens real hidden windows: the gpu lane runs this on MESH_GL_SMOKE=1")]

PAY = {"event_type": "answer", "inc_counters": {"gold": 5}}
BOTH = pytest.mark.parametrize("own", [True, False], ids=["own flags", "Show when"])


@pytest.fixture()
def play(tmp_path: Path) -> Iterator[Play]:
    window = make_window()
    window.paused = False
    try:
        yield Play(window, tmp_path)
    finally:
        close_window(window)
        get_prefab_manager().load(force=True)


def gold(play: Play) -> float:
    return float(play.window.game_state_controller.get_counter("gold", 0.0))


@BOTH
def test_the_gold_its_last_answer_gives_comes(play: Play, own: bool) -> None:
    play.start(giver(own, "ActionListRunner", "SetGameStateOnEvent", config={
        "ActionListRunner": {"listen_events": ["poke"], "actions": ANSWER}, "SetGameStateOnEvent": PAY}))
    play.flag("open")
    poke(play)
    run_until(play, lambda: "chest" not in play.ids())
    assert "chest" not in play.ids() and gold(play) == 5


@BOTH
def test_the_list_its_last_answer_starts_runs(play: Play, own: bool) -> None:
    talker = thing("talker", "ActionListRunner", config={"ActionListRunner": {"listen_events": ["poke"], "actions": ANSWER}})
    play.start(talker, giver(own, "ActionListRunner", config={"ActionListRunner": {"listen_events": ["answer"], "actions": [
        {"type": "delay", "duration": 0.2}, {"type": "emit_event", "event_type": "done"}]}}))
    play.flag("open")
    done = play.heard("done")
    poke(play)
    run_until(play, lambda: "chest" not in play.ids())
    assert len(done) == 1 and "chest" not in play.ids()


def test_an_object_a_game_made_itself_keeps_its_flags_as_its_own_condition(play: Play) -> None:
    play.start()
    made = play.controller._create_sprite(giver(True, "SetGameStateOnEvent", config={"SetGameStateOnEvent": PAY}))
    play.controller.add_sprite_to_layer(made, "entities")
    play.window.emit_event(MeshEvent("answer", {}))
    play.frame(2)
    assert gold(play) == 0  # (its flag "open" is not set: it does not act)
    play.window.set_flag("open", True)
    play.window.emit_event(MeshEvent("answer", {}))
    play.frame(2)
    assert gold(play) == 5


def test_a_behaviours_own_separate_flags_still_hold(play: Play) -> None:
    own = {"SetGameStateOnEvent": {**PAY, "require_flags": ["merchant_met"]}}
    play.start(giver(True, "SetGameStateOnEvent", config=own))
    play.flag("open")
    play.window.emit_event(MeshEvent("answer", {}))
    play.frame(2)
    assert gold(play) == 0  # (the behaviour's own condition is unmet)
    play.flag("merchant_met")
    play.window.emit_event(MeshEvent("answer", {}))
    play.frame(2)
    assert gold(play) == 5


def test_the_wait_for_events_starts_afresh_when_the_flag_is_back(play: Play) -> None:
    """The count of frames an object has waited to go (HOLD_FRAMES at most) is reset when its flags hold again."""
    play.start(giver(True, "ActionListRunner", "EmitEventOnEvent", config={
        "ActionListRunner": {"listen_events": ["poke"], "actions": ANSWER},
        "EmitEventOnEvent": {"listen_event": "answer", "emit_event": "answer"}}))  # (answers itself, for ever)
    play.flag("open")
    poke(play)
    play.frame(5)  # (it waits: part of its allowance is spent)
    assert "chest" in play.ids() and not play.window.get_flag("open")
    play.flag("open")  # (its flags hold again: the count starts over)
    poke(play)
    frames = run_until(play, lambda: "chest" not in play.ids(), frames=HOLD_FRAMES + 8)
    assert "chest" not in play.ids()
    assert frames >= HOLD_FRAMES  # (a whole allowance again, not what was left of the first)
