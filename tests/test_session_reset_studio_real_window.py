"""Mesh Studio's Play and Stop start a new game session (TD0 C-06, C-07 / #790): ``reset_session``, once each.

Before it, Stop and Play reset the game state only: a cutscene running at Stop was still running in the next
play-test, a fade cut off by Stop blocked its input for 25-41 frames, and keys held at Stop were still held.
A real hidden GameWindow and Studio (as tests/test_room_entry_transactional.py); GL-gated (MESH_GL_SMOKE=1, the gpu
lane). New Game and a project switch are in test_session_reset.py.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Iterator

import pytest

import engine.game_state_controller as gsc
from engine import optional_arcade

pytestmark = [pytest.mark.integration,  # (real hidden windows: the gpu lane runs this, TD0 D-05)
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens real hidden windows: the gpu lane runs this on MESH_GL_SMOKE=1"),
              pytest.mark.filterwarnings("ignore:UIInputText is now a UIStyledWidget:DeprecationWarning")]


@pytest.fixture
def studio(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    from engine.config import load_config
    from engine.game import GameWindow
    from engine.project_scaffold import create_project
    from engine.repo_root import clear_launched_project_root
    from engine.studio import open_studio

    root = tmp_path / "game"
    create_project(root, "Game", template_id="blank")
    monkeypatch.chdir(root)
    monkeypatch.setenv("MESH_SAVE_DIR", str(tmp_path / "saves"))
    monkeypatch.setenv("MESH_STUDIO_NO_AI_BRIDGE", "1")
    config = load_config(str(root / "config.json"))
    config.tour_completed = True
    window = GameWindow(width=800, height=600, title=config.title, vsync=False, config=config)
    window._allow_dispatch_event = True  # (pyglet queues a hidden window's events outside its own loop otherwise)
    opened = None
    try:
        window.audio.set_muted(True)
        start = "packs/core_regions/scenes/start.json"
        window.scene_controller.load_scene(start, strict=False)
        world = json.loads((root / "config.json").read_text(encoding="utf-8"))["world_file"]
        opened = open_studio(window, root, world, start)
        assert opened is not None
        window.cutscene_controller.register_cutscenes([{"id": "intro", "steps": [{"type": "wait", "duration": 30}]}])
        yield opened
    finally:
        if opened is not None:
            opened.release_project()
        from tests._game_window_live import dispose_game_window

        dispose_game_window(window)
        clear_launched_project_root()


def _frame(studio: Any) -> None:
    studio.window.dispatch_event("on_update", 1 / 60)


def test_a_cutscene_running_at_stop_is_not_running_in_the_next_play_test(studio: Any) -> None:
    studio.play()
    assert studio.window.cutscene_controller.play_cutscene("intro")
    _frame(studio)
    studio.stop()
    assert not studio.window.cutscene_controller.is_running
    studio.play()
    assert not studio.window.cutscene_controller.is_running
    studio.stop()


def test_a_fade_cut_off_by_stop_doesnt_block_the_next_play_tests_input(studio: Any) -> None:
    """#790: a door's fade (0.4 s out, 0.4 s in) with Stop pressed during the fade-out."""
    loads: list[str] = []
    studio.play()
    overlay = studio.window.transition_fade_overlay
    overlay.start_fade_out(0.4, on_complete=lambda: loads.append("the door's room"))
    for _ in range(6):
        _frame(studio)
    assert overlay.blocks_input and studio.window.ui_controller.input_blocked
    studio.stop()
    studio.play()
    assert not studio.window.ui_controller.input_blocked  # (input on frame 1)
    _frame(studio)
    assert not studio.window.ui_controller.input_blocked and loads == []
    studio.stop()


def test_keys_held_at_stop_are_not_held_in_the_next_play_test(studio: Any) -> None:
    space = optional_arcade.arcade.key.SPACE
    studio.play()
    studio.window.input.press(space)
    assert studio.window.input.is_key_down(space)
    studio.stop()
    studio.play()
    assert not studio.window.input.is_key_down(space)
    studio.stop()


def test_play_and_stop_each_reset_the_session_once(studio: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Any] = []
    real = gsc.reset_session
    monkeypatch.setattr(gsc, "reset_session", lambda window: (seen.append(window), real(window)))
    studio.play()
    assert seen == [studio.window]
    studio.stop()
    assert seen == [studio.window, studio.window]


def test_the_last_play_tests_events_dont_reach_the_next_but_its_quests_start_events_do(studio: Any) -> None:
    """S4-D2: the seam drops the events the last session queued before the new game's quests start (and queue theirs);
    Play no longer clears the queue after the reset, which dropped those too."""
    from engine.events import MeshEvent

    quests = studio.window.quest_manager
    quest = quests._normalize_quest({"id": "q", "title": "Q", "auto_start": True, "stages": [{"id": "s", "title": "S"}]})
    assert quest is not None
    quests._definitions = {**quests._definitions, "q": quest}
    quests._rebuild_stage_lookup()
    studio.play()
    studio.window._mesh_event_queue.append(MeshEvent(type="from_the_last_play_test", payload={}))
    studio.stop()
    studio.play()
    queued = [event.type for event in studio.window._mesh_event_queue]
    assert "from_the_last_play_test" not in queued and "quest_stage_started" in queued, queued
    studio.stop()
