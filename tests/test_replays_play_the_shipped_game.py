"""T3g-2: the replay tools play the shipped game (a hidden GameWindow), not a second runtime of their own.

The episode and campaign replays used to run a mock window with a gameplay event bus and a quest engine the game
never uses: a replay could pass while the game did something else, and a content gap the mock filled in (a dialogue
script, an enemy-dead event only the harness sent) never showed. Here the replays' events are the ones on the game's
own bus, in the order it sent them.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import engine.optional_arcade as optional_arcade

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens real hidden windows: the gpu lane runs this on MESH_GL_SMOKE=1")]

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _in_repo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(REPO)


def test_a_campaign_replay_gets_its_enemy_dead_event_from_the_game_not_from_the_harness() -> None:
    from tooling.campaign_replay import load_campaign_script_from_path, run_campaign_replay

    script = load_campaign_script_from_path(REPO / "tests/fixtures/campaign_scripts/mini_campaign_01.json")
    assert not any(step.get("event_type") == "cv_enemy_dead" for scene in script["scenes"] for step in scene["steps"])
    result = run_campaign_replay(script)
    kinds = result.event_types
    assert kinds.count("scene_loaded") == 3, kinds  # (the game loaded its three rooms)
    died = kinds.index("died")
    assert kinds.index("cv_enemy_dead", died) > died  # (the sentry's death, then the room's own controller's event)
    assert kinds.count("cv_enemy_dead") == 1
    assert result.checkpoints["after_combat"]["flags"]["cv.enemy_dead"] is True
    assert result.final_flags["campaign.combat_complete"] is True


def test_an_episode_replays_events_are_the_games_bus_in_the_order_it_sent_them(tmp_path: Path) -> None:
    from mesh_cli.episode import RuntimeSpec, _run_replay_once

    spec = RuntimeSpec(
        repo_root=REPO, scene_path=REPO / "scenes/episode_06_ep06.json", scene_rel="scenes/episode_06_ep06.json",
        script_path=REPO / "replays/ep06.json", script_rel="replays/ep06.json", out_dir=tmp_path, out_dir_rel=".",
        seed=123, episode_prefix="ep06", quest_id="episode_06_ep06", intro_cutscene_id="ep06_intro",
        outro_cutscene_id="ep06_outro",
    )
    import json

    run = _run_replay_once(spec, json.loads((REPO / "replays/ep06.json").read_text(encoding="utf-8")))
    assert run.ok, run.error
    kinds = [e["event_type"] for e in run.events]
    assert [e["sequence"] for e in run.events] == list(range(len(kinds)))
    # the intro cutscene ran in the game's CutsceneController and handed over to the mentor's dialogue
    assert kinds.index("ep06_intro_done") < kinds.index("dialogue_started")
    # a record names its emitter inside the payload
    started = next(e for e in run.events if e["event_type"] == "dialogue_started")
    assert started["payload"]["source_behaviour"] == "DialogueRunner"
    # nothing machine-specific is recorded
    assert str(REPO).replace("\\", "/") not in json.dumps(run.events)


def test_a_replay_window_leaves_the_process_environment_as_it_found_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """CI run 50452853636: a replay's hidden window marked the whole process as automated (MESH_AUTOMATION) and the
    release bundle's next step, the debug export, then refused to write the checkout's settings. Each replay window
    hands back the marker and the per-user folders it set."""
    from tooling.replay_window import close_replay_window, open_replay_window

    names = ("MESH_AUTOMATION", "MESH_RUNTIME_SETTINGS_PATH", "MESH_USER_DIR", "MESH_PROJECTS_DIR", "MESH_PROJECTS_PATH",
             "MESH_USER_DATA_HOME", "MESH_SAVE_DIR")
    for name in names:
        monkeypatch.delenv(name, raising=False)
    window = open_replay_window()
    try:
        assert os.environ.get("MESH_AUTOMATION") == "1" and os.environ.get("MESH_USER_DIR")  # (while it is open)
    finally:
        close_replay_window(window)
    assert [name for name in names if name in os.environ] == []


def _intro_window():  # noqa: ANN202
    from tooling.replay_window import EventTap, SaveSlots, open_replay_window

    window = open_replay_window()
    tap = EventTap(window, root=REPO)
    slots = SaveSlots(window)
    window.load_scene("scenes/episode_06_ep06.json")
    window.on_update(0.0)
    return window, tap, slots


def test_a_save_taken_during_the_intro_cutscene_does_not_lose_the_intro_when_it_is_loaded() -> None:
    """P1-1 (review of #944): F5 while the ep06 intro cutscene plays, F9 after it ended. The cutscene was not part of
    the save but the play-once flag was, so the mentor's dialogue never started and the quest stuck at step 0."""
    from tooling.replay_window import close_replay_window

    window, tap, slots = _intro_window()
    try:
        window.on_update(0.2)
        assert window.cutscene_controller.active is not None  # (mid-cutscene: the wait step has 0.1 s to go)
        assert slots.save("mid_cutscene")
        for _ in range(6):
            window.on_update(0.2)  # (the intro ends, the dialogue opens)
        assert window.cutscene_controller.active is None
        taken = len(tap.events)
        assert slots.load("mid_cutscene")
        for _ in range(6):
            window.on_update(0.2)
        after_load = [event["event_type"] for event in tap.events[taken:]]
        assert "ep06_intro_done" in after_load and "dialogue_started" in after_load, after_load
    finally:
        slots.close()
        close_replay_window(window)


def test_a_save_carries_the_cutscene_only_while_one_plays_and_older_saves_still_load() -> None:
    import json

    from tooling.replay_window import close_replay_window

    window, _tap, slots = _intro_window()
    try:
        window.on_update(0.2)
        assert slots.save("playing")
        for _ in range(4):
            window.on_update(0.2)
        assert slots.save("idle")
        playing = json.loads((slots.dir / "playing.json").read_text(encoding="utf-8"))
        idle = json.loads((slots.dir / "idle.json").read_text(encoding="utf-8"))
        assert playing["saved_cutscene"]["id"] == "ep06_intro" and "saved_cutscene" not in idle
        assert slots.load("idle")  # (a save without the key, as every save made before this was)
        assert window.cutscene_controller.active is None
    finally:
        slots.close()
        close_replay_window(window)


def test_loading_a_slot_takes_the_recorded_events_back_to_where_it_was_saved() -> None:
    """P2-1 (review of #944): the golden is the timeline the player keeps, not the abandoned one plus the retaken one."""
    from engine.event_emit import emit_gameplay_event
    from tooling.replay_window import EventTap, SaveSlots, close_replay_window, open_replay_window

    window = open_replay_window()
    tap = EventTap(window, root=REPO)
    slots = SaveSlots(window, tap)
    try:
        window.load_scene("scenes/episode_06_ep06.json")
        window.on_update(0.0)
        assert slots.save("a")
        kept = [event["event_type"] for event in tap.events]
        emit_gameplay_event(window, "abandoned_timeline", {})
        assert slots.load("a")
        types = [event["event_type"] for event in tap.events]
        assert "abandoned_timeline" not in types and types[: len(kept)] == kept
        assert [event["sequence"] for event in tap.events] == list(range(len(tap.events)))
    finally:
        slots.close()
        close_replay_window(window)


def test_a_save_and_load_keeps_the_state_the_world_clock_gives() -> None:
    """P2-2 (review of #944): ep05's vendor.open flag was true in the old golden and false in the new one. The script's
    hand-sent ep05_vendor_opened contradicts the clock (the vendor is closed at night), and a load makes the schedule
    say what the restored hour says. Saved and loaded at an hour the vendor is open, the flag is what it was."""
    from tooling.replay_window import EventTap, SaveSlots, close_replay_window, open_replay_window

    window = open_replay_window()
    slots = SaveSlots(window, EventTap(window, root=REPO))
    try:
        for hour, expected in ((8.0, True), (14.0, False)):
            window.load_scene("scenes/episode_05_ep05.json")
            window.on_update(0.0)
            window.day_night.set_hour(hour)
            for _ in range(5):
                window.on_update(0.1)
            assert window.get_flag("ep05.vendor.open") is expected
            assert slots.save("hour") and slots.load("hour")
            window.on_update(0.0)
            assert window.get_flag("ep05.vendor.open") is expected, hour
    finally:
        slots.close()
        close_replay_window(window)


def test_a_save_whose_cutscene_values_are_not_numbers_loads_and_plays_the_intro_from_its_start() -> None:
    """r2 P3-A: a hand-edited or corrupt `saved_cutscene` must not fail the load after the save is half-applied."""
    import json

    from tooling.replay_window import close_replay_window

    window, tap, slots = _intro_window()
    try:
        window.on_update(0.2)
        assert slots.save("playing")
        path = slots.dir / "playing.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["saved_cutscene"].update({"step_index": "abc", "step_elapsed": "x"})
        path.write_text(json.dumps(data), encoding="utf-8")
        for _ in range(6):
            window.on_update(0.2)
        taken = len(tap.events)
        assert slots.load("playing") is True  # (the load is reported as it happened: a success, not a half-applied failure)
        assert window.cutscene_controller.active is not None and window.cutscene_controller.step_index == 0
        for _ in range(6):
            window.on_update(0.2)
        assert "dialogue_started" in [event["event_type"] for event in tap.events[taken:]]
    finally:
        slots.close()
        close_replay_window(window)
