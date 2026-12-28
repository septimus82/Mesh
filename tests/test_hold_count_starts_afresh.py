"""The count of frames an object waits to go (HOLD_FRAMES at most; live conditions hold it while an event it listens to is
on its way) starts afresh when its flags hold again.

Real hidden GameWindow, its own tick (tests/_b01_arena.py). GL-gated: MESH_GL_SMOKE=1.
"""
from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from engine import optional_arcade
from engine.prefabs import get_prefab_manager
from engine.scene_runtime.live_conditions import HOLD_FRAMES
from tests._b01_arena import close_window, make_window
from tests.test_live_conditions import Play
from tests.test_show_when_gone import ANSWER, giver, poke, run_until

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
