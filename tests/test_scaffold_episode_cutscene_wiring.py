"""T3g-1 (P-2): a scaffolded episode starts its own intro/outro cutscenes (the game routes nothing else)."""

from __future__ import annotations

from pathlib import Path

import pytest

from mesh_cli.content_scaffold import _build_scene_payload, build_episode_scaffold_plan

pytestmark = pytest.mark.fast


def test_the_scaffolded_scene_plays_its_cutscenes_on_the_start_events(tmp_path: Path) -> None:
    plan = build_episode_scaffold_plan(episode_id="ep02", title="Signal", out_dir=tmp_path, seed=1)
    wired = {e["behaviour_config"]["CutsceneTrigger"]["listen_event"]: e["behaviour_config"]["CutsceneTrigger"]["cutscene_id"]
             for e in _build_scene_payload(plan)["entities"] if "CutsceneTrigger" in e.get("behaviour_config", {})}
    assert wired == {plan.event_intro_start: plan.cutscene_intro_id, plan.event_outro_start: plan.cutscene_outro_id}


def test_only_the_cutscene_controllers_carry_a_trigger(tmp_path: Path) -> None:
    from mesh_cli.content_scaffold import _build_prefab_entries

    plan = build_episode_scaffold_plan(episode_id="ep02", title="Signal", out_dir=tmp_path, seed=1)
    scene = _build_scene_payload(plan)["entities"]
    with_trigger = {e["prefab_id"] for e in scene if "CutsceneTrigger" in e.get("behaviour_config", {})}
    assert with_trigger == {plan.prefab_cutscene_controller_id}
    by_id = {p["id"]: p["entity"]["behaviours"] for p in _build_prefab_entries(plan)}
    assert "CutsceneTrigger" not in by_id[plan.prefab_controller_id]
    for e in scene:  # the intro never replays on a reload; the outro runs once
        alr = e.get("behaviour_config", {}).get("ActionListRunner", {})
        if "CutsceneTrigger" in e.get("behaviour_config", {}) and e["id"].endswith("_intro_start_ctrl"):
            assert alr["forbid_flags"] == [plan.flag_entered]
        if "CutsceneTrigger" in e.get("behaviour_config", {}) and e["id"].endswith("_outro_ctrl"):
            assert alr["run_once"] is True
