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
