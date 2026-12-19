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


def test_p31_a_bus_listener_hears_the_quest_complete_event_with_the_quest_finished(window: Any) -> None:
    """The completion event reaches direct bus subscribers after the stage state, reward and status are final."""
    heard: dict[str, Any] = {}

    def on_event(event: Any) -> None:
        if event.type == "quest_episode_01_complete":
            snap = window.quest_manager.get_state_snapshot("episode_01")
            heard.update(flag=window.get_flag("episode_01_complete"), status=snap["status"], stage=snap["current_stage"])

    window.load_scene("scenes/episode_01_intro.json")
    window.event_bus.subscribe_all(on_event)
    for name in ("ep01_choice_made", "ep01_clue_found", "ep01_complete"):
        window.emit_signal(name)
        _tick(window, 2)
    assert heard == {"flag": True, "status": "completed", "stage": None}


def test_p31_events_keep_their_order(window: Any) -> None:
    seen = _record(window)
    window.load_scene("scenes/episode_01_intro.json")
    for name in ("ep01_choice_made", "ep01_clue_found", "ep01_complete"):
        window.emit_signal(name)
        _tick(window, 2)
    tail = seen[seen.index("ep01_complete"):]
    wanted = ["quest_stage_completed", "quest_episode_01_complete", "quest_completed"]
    assert [t for t in tail if t in wanted][:3] == wanted


def test_p32_reloading_the_room_does_not_play_the_intro_again(window: Any) -> None:
    plays: list[str] = []
    original = window.cutscene_controller.play_cutscene
    window.cutscene_controller.play_cutscene = lambda cutscene_id, *a, **k: (plays.append(cutscene_id), original(cutscene_id, *a, **k))[1]
    window.load_scene("scenes/episode_01_intro.json")
    _tick(window, 5)
    window.load_scene("scenes/episode_01_intro.json")
    _tick(window, 5)
    assert plays == ["ep01_intro"], plays


def test_p33_pressing_the_exit_door_twice_plays_the_outro_once(window: Any) -> None:
    plays: list[str] = []
    original = window.cutscene_controller.play_cutscene
    window.cutscene_controller.play_cutscene = lambda cutscene_id, *a, **k: (plays.append(cutscene_id), original(cutscene_id, *a, **k))[1]
    window.load_scene("scenes/episode_01_intro.json")
    _tick(window, 3)
    window.set_flag("ep01.exit_unlocked", True)
    for _ in range(2):
        window.emit_signal("ep01_exit_door_interact")
        _tick(window, 2)
    assert plays.count("ep01_outro") == 1, plays


def test_the_event_record_carries_its_source_inside_the_payload(window: Any) -> None:
    from engine.event_emit import emit_gameplay_event

    got: list[Any] = []
    window.event_bus.subscribe("t3g_probe", got.append)
    emit_gameplay_event(window, "t3g_probe", {"a": 1}, source_entity_id="e1", source_behaviour="B")
    _tick(window, 1)
    assert [e.payload for e in got] == [{"a": 1, "source_entity": "e1", "source_behaviour": "B"}]


def _count_plays(window: Any) -> list[str]:
    plays: list[str] = []
    original = window.cutscene_controller.play_cutscene
    window.cutscene_controller.play_cutscene = lambda cutscene_id, *a, **k: (plays.append(cutscene_id), original(cutscene_id, *a, **k))[1]
    return plays


def test_p21_on_the_helped_mentor_branch_only_the_bonus_cache_plays_the_outro_once(window: Any) -> None:
    """ep04's plain cache is inert once the mentor was helped; taking both caches plays the outro once."""
    window.load_scene("scenes/episode_04_ep04.json")
    _tick(window, 3)
    plays = _count_plays(window)
    window.set_flag("ep04.exit_unlocked", True)
    window.set_flag("campaign03.helped_mentor", True)
    window.emit_signal("ep04_reward_collected")  # the plain cache
    _tick(window, 3)
    assert plays == [], plays
    window.emit_signal("ep04_reward_bonus_collected")
    _tick(window, 3)
    window.emit_signal("ep04_reward_bonus_collected")  # (and nothing restarts it)
    _tick(window, 3)
    assert plays == ["ep04_outro"], plays


def test_p21_without_the_helped_flag_the_plain_cache_plays_the_outro(window: Any) -> None:
    window.load_scene("scenes/episode_04_ep04.json")
    _tick(window, 3)
    plays = _count_plays(window)
    window.set_flag("ep04.exit_unlocked", True)
    window.emit_signal("ep04_reward_collected")
    _tick(window, 3)
    assert plays == ["ep04_outro"], plays


def test_p31_an_xp_reward_levels_up_before_the_quest_announces_it_is_done(window: Any) -> None:
    """The level-up is part of the paid reward, so it is on the bus before the quest's own events."""
    window.load_scene("scenes/episode_01_intro.json")
    window.quest_manager._definitions["episode_01"]["reward"]["xp"] = 1_000_000
    seen = _record(window)
    for name in ("ep01_choice_made", "ep01_clue_found", "ep01_complete"):
        window.emit_signal(name)
        _tick(window, 2)
    tail = seen[seen.index("ep01_complete"):]
    wanted = ["level_up", "quest_stage_completed", "quest_episode_01_complete", "quest_completed"]
    assert [t for t in tail if t in wanted][:4] == wanted, tail


def test_p5_the_episode_6_mentor_speaks_when_its_intro_cutscene_starts_the_dialogue(window: Any) -> None:
    """ep06's mentor prefab named its dialogue and carried no script (the replay harness had supplied one): in the
    game its intro dialogue never started, so the route choice and everything after it was out of reach."""
    seen = _record(window)
    window.load_scene("scenes/episode_06_ep06.json")
    assert _until(window, lambda: "dialogue_started" in seen), seen
    assert _behaviour(window, "episode_06_ep06_mentor", "DialogueRunnerBehaviour").is_running
