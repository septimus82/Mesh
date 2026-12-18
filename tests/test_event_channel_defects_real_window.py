"""T3g-1 (D3 findings P-1..P-3): the shipped game's event flows, in a real (hidden) GameWindow.

P-1: a quest stage's ``emit_events_on_complete`` was emitted only by QuestRunner (the replay tools' engine), so no
quest-completion chain ran in the game. P-2: nothing started a scaffolded episode's intro/outro cutscene. P-3: the
combat vignette completed on ``cv_enemy_dead``, which only test harnesses emitted.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

import pytest

import engine.optional_arcade as optional_arcade

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens real hidden windows: the gpu lane runs this on MESH_GL_SMOKE=1")]


@pytest.fixture
def window() -> Iterator[Any]:
    from tests._b01_arena import close_window, make_window

    win = make_window()
    win.audio.set_master_volume(0.0)
    win._allow_dispatch_event = True
    try:
        yield win
    finally:
        close_window(win)


def _record(win: Any) -> list[str]:
    seen: list[str] = []
    win.event_bus.subscribe_all(lambda event: seen.append(event.type))
    return seen


def _tick(win: Any, frames: int = 1) -> None:
    for _ in range(frames):
        win.on_update(1 / 60)


def _until(win: Any, done: Any, limit: int = 600) -> bool:
    for _ in range(limit):
        if done():
            return True
        _tick(win)
    return bool(done())


def _behaviour(win: Any, entity_id: str, kind: str) -> Any:
    sprite = next(s for s in win.scene_controller.all_sprites if getattr(s, "mesh_id", "") == entity_id)
    return next(b for b in sprite.mesh_behaviours_runtime if type(b).__name__ == kind)


def test_p1_a_completed_stage_emits_its_events_and_the_chain_runs(window: Any) -> None:
    seen = _record(window)
    window.load_scene("scenes/episode_01_intro.json")
    _tick(window, 3)
    for name in ("ep01_choice_made", "ep01_clue_found", "ep01_complete"):
        window.emit_signal(name)
        _tick(window, 2)
    assert "quest_episode_01_complete" in seen, seen
    assert seen.index("quest_stage_completed", seen.index("ep01_complete")) < seen.index("quest_episode_01_complete")
    # the chain: the scene's controller listens to it and sends the player to episode 2
    assert _until(window, lambda: str(window.scene_controller.current_scene_path).endswith("episode_02_ep02.json"))


def test_p1_object_form_entries_carry_their_payload(window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.quest_runtime import progress

    got: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(window, "emit_signal", lambda name, **payload: got.append((name, payload)))
    progress.emit_stage_events(window.quest_manager, {"emit_events_on_complete": [
        "plain", {"type": "typed", "payload": {"n": 1}}, {"payload": {"x": 1}}, 5, ""]})
    assert got == [("plain", {}), ("typed", {"n": 1})]


def test_p2_the_intro_and_outro_cutscenes_start_from_the_scene(window: Any) -> None:
    seen = _record(window)
    window.load_scene("scenes/episode_01_intro.json")
    assert _until(window, lambda: "dialogue_started" in seen), seen  # intro cutscene -> its dialogue, nobody called play
    assert "ep01_intro_cutscene_done" in seen
    window.emit_signal("ep01_outro_start")
    assert _until(window, lambda: "ep01_complete" in seen), seen


def test_p3_killing_the_sentry_completes_the_stage_and_unlocks_the_reward(window: Any) -> None:
    window.load_scene("scenes/combat_vignette_01.json")
    _tick(window, 2)
    player = window.scene_controller._find_player_sprite()
    player.center_x, player.center_y = 128.0, 256.0
    _tick(window, 3)
    seen = _record(window)
    _behaviour(window, "sentry_archer", "Health").apply_damage(10.0)
    assert _until(window, lambda: window.get_flag("cv.reward_unlocked")), seen
    assert "cv_enemy_dead" in seen
    assert "step1" in window.quest_manager.get_state_snapshot("combat_vignette_01")["completed_stages"]
