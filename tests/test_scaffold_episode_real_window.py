"""T3g-2 (P3-5): a freshly scaffolded episode plays end to end in a real (hidden) GameWindow:
generate -> load -> intro cutscene -> dialogue -> quest stages -> outro -> the quest-complete event (the chain)."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

import pytest

import engine.optional_arcade as optional_arcade
import mesh_cli
from mesh_cli.content_scaffold import build_episode_scaffold_plan
from tests._game_window_live import dispose_game_window

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens real hidden windows: the gpu lane runs this on MESH_GL_SMOKE=1")]


def _project(root: Path) -> Path:
    """The registries ``mesh content episode new`` appends to, and a player the entry trigger can find."""
    files: dict[str, Any] = {
        "assets/data/events.json": {"events": []},
        "assets/data/quests.json": {"quests": []},
        "cutscenes.json": {"cutscenes": []},
        "assets/prefabs.json": [{"id": "player", "display_name": "Player", "tags": ["player"],
                                 "entity": {"sprite": "assets/placeholder.png", "tag": "player",
                                            "behaviours": [], "behaviour_config": {}}}],
    }
    for rel, payload in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(json.dumps(payload, indent=2), encoding="utf-8")
    shutil.copy(Path("assets/placeholder.png"), root / "assets" / "placeholder.png")
    return root


def _until(window: Any, done: Any, limit: int = 600) -> bool:
    for _ in range(limit):
        if done():
            return True
        window.on_update(1 / 60)
    return bool(done())


def test_a_scaffolded_episode_plays_from_intro_to_the_quest_complete_event(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tests._b01_arena import make_window

    root = _project(tmp_path / "game")
    args = ["content", "episode", "new", "--id", "ep02", "--title", "Signal in the Dust", "--out-dir", str(root)]
    assert mesh_cli.main(args) == 0
    plan = build_episode_scaffold_plan(episode_id="ep02", title="Signal in the Dust", out_dir=root, seed=123)
    prefix = plan.runtime_prefix

    monkeypatch.chdir(root)
    window = make_window()
    try:
        window.audio.set_master_volume(0.0)
        window._allow_dispatch_event = True
        seen: list[str] = []
        window.event_bus.subscribe_all(lambda event: seen.append(event.type))
        window.load_scene(plan.scene_rel_path.as_posix())

        def entity(suffix: str) -> Any:
            return next(s for s in window.scene_controller.all_sprites if getattr(s, "mesh_id", "") == f"{prefix}_{suffix}")

        def behaviour(suffix: str, kind: str) -> Any:
            return next(b for b in entity(suffix).mesh_behaviours_runtime if type(b).__name__ == kind)

        def use(suffix: str) -> None:
            target, player = entity(suffix), window.scene_controller._find_player_sprite()
            player.center_x, player.center_y = target.center_x, target.center_y
            assert behaviour(suffix, "InteractableBehaviour").try_interact()

        entry = entity("entry_trigger")
        player = window.scene_controller._find_player_sprite()
        player.center_x, player.center_y = entry.center_x, entry.center_y  # (walks into the entry volume)
        assert _until(window, lambda: "dialogue_started" in seen), seen  # entered -> intro start -> cutscene -> dialogue
        assert plan.event_intro_done in seen
        assert behaviour("mentor", "DialogueRunnerBehaviour").choose(0)
        assert _until(window, lambda: plan.event_choice_made in seen), seen
        use("clue")
        assert _until(window, lambda: window.get_flag(plan.flag_exit_unlocked)), seen
        use("exit_door")
        assert _until(window, lambda: plan.event_quest_complete in seen), seen
        assert window.quest_manager.get_state_snapshot(plan.quest_id)["status"] == "completed"
        assert seen.count(plan.event_intro_start) == 1 and seen.count(plan.event_outro_start) == 1
    finally:
        dispose_game_window(window)


def test_a_scaffolded_episode_replays_the_same_twice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Two independent ``mesh episode replay-check`` runs of the scaffolded episode send the same events and digests
    (the scaffolded project's own test no longer claims determinism: this is where it is checked)."""
    root = _project(tmp_path / "game")
    args = ["content", "episode", "new", "--id", "ep02", "--title", "Signal in the Dust", "--out-dir", str(root)]
    assert mesh_cli.main(args) == 0
    plan = build_episode_scaffold_plan(episode_id="ep02", title="Signal in the Dust", out_dir=root, seed=123)
    prefix = plan.runtime_prefix
    monkeypatch.chdir(root)
    actions = [
        {"t": 0, "type": "emit", "event": plan.event_entered},
        {"t": 4, "type": "dialogue_choose", "choice": 0},
        {"t": 5, "type": "interact", "entity": f"{prefix}_clue"},
        {"t": 6, "type": "interact", "entity": f"{prefix}_exit_door"},
        {"t": 9, "type": "assert_flag", "flag": plan.flag_complete},
    ]
    outs: list[Path] = []
    for name in ("first", "second"):
        out = tmp_path / name
        out.mkdir()
        script = out / "script.json"
        script.write_text(json.dumps({"dt_schedule": [0.2] * 12, "actions": actions, "steps": [{"dump_state": True}]}),
                          encoding="utf-8")
        rc = mesh_cli.main(["episode", "replay-check", "--scene", plan.scene_rel_path.name, "--script", str(script),
                            "--out-dir", str(out), "--seed", "123", "--quiet"])
        assert rc == 0
        report = json.loads((out / "replay_report.json").read_text(encoding="utf-8"))
        assert report["ok"] is True and report["determinism"]["events_match"] is True
        outs.append(out)
    for artefact in ("events.ndjson", "digests.json"):
        assert (outs[0] / artefact).read_bytes() == (outs[1] / artefact).read_bytes()
