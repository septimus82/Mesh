"""Integration tests for the Mini Campaign 01 stitched flow, played on the real runtime (T3g-2C, #946).

Covers:
- Happy path: town -> puzzle -> combat -> campaign_complete, the three rooms loaded by a hidden ``GameWindow``
- The quest chain (mini_campaign_01) advancing across the rooms, in the game's own ``QuestManager``
- Save/restore across room boundaries (the game's own SaveManager, mid-room and at a boundary)
- Determinism: identical script -> identical events, digests and flags
- Scene transition wiring via SceneExit + campaign_portal prefab
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from engine.behaviours.health import Health
from tooling.campaign_replay import CampaignReplayResult, load_campaign_script_from_path, run_campaign_replay

SCRIPT_PATH = Path("tests/fixtures/campaign_scripts/mini_campaign_01.json")
TOWN_SCENE = Path("scenes/town_schedule_01.json")
PUZZLE_SCENE = Path("scenes/puzzle_room_03.json")
EVENTS_PATH = Path("assets/data/events.json")
QUESTS_PATH = Path("assets/data/quests.json")


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _scene_entities(path: Path) -> list[dict[str, Any]]:
    return list(_load_json(path).get("entities", []))


def _run(script: dict[str, Any] | None = None) -> CampaignReplayResult:
    return run_campaign_replay(script if script is not None else load_campaign_script_from_path(SCRIPT_PATH))


def _with_boundary_after(script: dict[str, Any], scene_id: str, step_index: int,
                         clear: tuple[str, ...] = ()) -> dict[str, Any]:
    """The script with a save + load of the game's own slot inserted after step ``step_index`` of one room."""
    out = copy.deepcopy(script)
    for scene in out["scenes"]:
        if scene["scene_id"] == scene_id:
            scene["steps"].insert(step_index + 1, {"action": "save_restore_boundary", "clear_flags_after_save": list(clear)})
            scene["steps"].insert(step_index + 2, {"action": "checkpoint", "label": "boundary"})  # (what the load kept)
    return out


def _quest(result: CampaignReplayResult, label: str, quest_id: str = "mini_campaign_01") -> dict[str, Any]:
    return result.checkpoints[label]["quest_state"]["quests"][quest_id]


class TestMiniCampaign01Integration:
    def test_happy_path(self) -> None:
        """Full campaign flow across three rooms with the quest chain."""
        result = _run()
        assert {"after_town", "after_puzzle", "after_combat"} <= set(result.checkpoints)
        flags = result.final_flags
        for flag in ("campaign.started", "campaign.town_complete", "secret.found", "campaign.puzzle_complete",
                     "puzzle3.solved", "campaign.combat_complete", "cv.completed"):
            assert flags.get(flag) is True, flag
        assert _quest(result, "after_combat")["status"] == "completed"
        # the rooms asked for their successors
        assert any(c["scene"] == "scenes/puzzle_room_03.json" for c in result.checkpoints["after_town"]["scene_changes"])
        assert any(c["scene"] == "scenes/combat_vignette_01.json"
                   for c in result.checkpoints["after_puzzle"]["scene_changes"])

    def test_global_flags_persist(self) -> None:
        """Campaign flags set in one room are still there in the next."""
        result = _run()
        town_flags = ("campaign.started", "campaign.town_complete", "secret.found", "vendor.met", "town.entered")
        for label in ("after_town", "after_puzzle", "after_combat"):
            for flag in town_flags:
                assert result.checkpoints[label]["flags"].get(flag) is True, (label, flag)

    def test_quest_chain_stages(self) -> None:
        """The campaign quest advances town -> puzzle -> combat -> completed."""
        result = _run()
        assert _quest(result, "after_town")["current_stage"] == "puzzle"
        assert _quest(result, "after_puzzle")["current_stage"] == "combat"
        assert _quest(result, "after_combat")["status"] == "completed"

    def test_save_restore_after_town(self) -> None:
        script = load_campaign_script_from_path(SCRIPT_PATH)
        town = next(s for s in script["scenes"] if s["scene_id"] == "town")
        last = max(i for i, step in enumerate(town["steps"]) if step["action"] == "drain")
        result = _run(_with_boundary_after(script, "town", last))
        assert result.final_flags.get("campaign.combat_complete") is True
        assert _quest(result, "after_combat")["status"] == "completed"

    def test_save_restore_mid_puzzle(self) -> None:
        script = load_campaign_script_from_path(SCRIPT_PATH)
        puzzle = next(s for s in script["scenes"] if s["scene_id"] == "puzzle")
        after_left_lever = next(i for i, step in enumerate(puzzle["steps"])
                                if step.get("event_type") == "lever_left_pulled") + 1  # (its drain)
        result = _run(_with_boundary_after(script, "puzzle", after_left_lever,
                                                  clear=("puzzle3.left_pulled", "campaign.town_complete")))
        kept = result.checkpoints["boundary"]["flags"]  # (after the game's own save and load)
        assert kept.get("campaign.town_complete") is True and kept.get("puzzle3.left_pulled") is True and kept.get("puzzle3.solved") is not True
        assert result.final_flags.get("puzzle3.solved") is True
        assert _quest(result, "after_combat")["status"] == "completed"

    def test_save_restore_mid_combat(self) -> None:
        script = load_campaign_script_from_path(SCRIPT_PATH)
        combat = next(s for s in script["scenes"] if s["scene_id"] == "combat")
        after_first_hit = next(i for i, step in enumerate(combat["steps"]) if step["action"] == "damage_enemy") + 1
        result = _run(_with_boundary_after(script, "combat", after_first_hit,
                                                  clear=("cv.started", "campaign.puzzle_complete")))
        kept = result.checkpoints["boundary"]["flags"]  # (the sentry took a hit and is still alive)
        assert kept.get("campaign.puzzle_complete") is True and kept.get("cv.started") is True and kept.get("cv.enemy_dead") is not True
        assert result.final_flags.get("cv.enemy_dead") is True
        assert result.final_flags.get("cv.completed") is True
        assert _quest(result, "after_combat")["status"] == "completed"

    def test_deterministic_campaign(self) -> None:
        first = _run().to_trace_dict()
        second = _run().to_trace_dict()
        assert first["digests"] == second["digests"]
        assert first["event_types"] == second["event_types"]
        assert first["final_flags"] == second["final_flags"]

    def test_scene_exit_wiring(self) -> None:
        """SceneExit behaviours are properly wired in each scene."""
        portal = next((e for e in _scene_entities(TOWN_SCENE) if e.get("id") == "town_exit_to_puzzle"), None)
        assert portal is not None
        config = portal.get("behaviour_config", {}).get("SceneExit", {})
        assert config["target_scene"] == "scenes/puzzle_room_03.json"
        assert config["listen_event"] == "go_to_puzzle_room_03"

        portal = next((e for e in _scene_entities(PUZZLE_SCENE) if e.get("id") == "puzzle_exit_to_combat"), None)
        assert portal is not None
        config = portal.get("behaviour_config", {}).get("SceneExit", {})
        assert config["target_scene"] == "scenes/combat_vignette_01.json"
        assert config["listen_event"] == "go_to_combat_vignette_01"

    def test_player_hp_persists(self) -> None:
        """Player HP saved in one scene is restored in the next."""
        from unittest.mock import MagicMock

        from tests._event_log import EventLog

        def make() -> Health:
            window = MagicMock()
            window.event_bus = EventLog()
            window.engine_config.player_stats_enabled = False
            entity = MagicMock()
            entity.mesh_id, entity.mesh_name, entity.mesh_tag = "player", "Player", "player"
            entity.mesh_tags, entity.mesh_entity_data = ["player"], {}
            return Health(entity, window, max_hp=20.0, hp=20.0)

        health = make()
        health.apply_damage(8.0)
        assert health.hp == 12.0
        restored = make()
        restored.restore_state(health.saveable_state())
        assert restored.hp == 12.0

    def test_campaign_events_registered(self) -> None:
        """All campaign events exist in events.json."""
        names = {e["name"] for e in _load_json(EVENTS_PATH).get("events", [])}
        required = {"campaign_started", "go_to_puzzle_room_03", "go_to_combat_vignette_01", "campaign_complete"}
        assert required.issubset(names), f"Missing events: {required - names}"

    def test_campaign_quest_registered(self) -> None:
        """mini_campaign_01 is in the quest catalogue with its three stages."""
        entry = next(q for q in _load_json(QUESTS_PATH).get("quests", []) if q.get("id") == "mini_campaign_01")
        assert [stage.get("id") for stage in entry.get("stages", [])] == ["town", "puzzle", "combat"]
