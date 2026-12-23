import json
import os
import unittest
from dataclasses import asdict
from unittest.mock import MagicMock, patch

import pytest

from engine.encounter_report import generate_encounter_report

pytestmark = pytest.mark.builtin_behaviours

class TestEncounterReportGolden(unittest.TestCase):
    def setUp(self):
        self.mock_loader_patch = patch("engine.encounter_report.SceneLoader")
        self.mock_loader_cls = self.mock_loader_patch.start()
        self.mock_loader = self.mock_loader_cls.return_value

        self.mock_tm_patch = patch("engine.encounter_report.get_theme_manager")
        self.mock_get_tm = self.mock_tm_patch.start()
        self.mock_tm = MagicMock()
        self.mock_get_tm.return_value = self.mock_tm

        self.mock_pm_patch = patch("engine.encounter_report.get_prefab_manager")
        self.mock_get_pm = self.mock_pm_patch.start()
        self.mock_pm = MagicMock()
        self.mock_get_pm.return_value = self.mock_pm

    def tearDown(self):
        self.mock_loader_patch.stop()
        self.mock_tm_patch.stop()
        self.mock_pm_patch.stop()

    def test_golden_schema(self):
        # Load fixture
        fixture_path = os.path.join(os.path.dirname(__file__), "fixtures", "encounter_report_scene.json")
        with open(fixture_path, "r") as f:
            scene_data = json.load(f)

        self.mock_loader.load_scene.return_value = scene_data

        # Setup mocks
        mock_theme = MagicMock()
        mock_theme.default_variant_id = "default"
        self.mock_tm.get_theme.return_value = mock_theme

        mock_set = MagicMock()
        mock_set.enemy_prefab_ids = ["goblin"]
        self.mock_tm.resolve_encounter_set_for_theme.return_value = mock_set

        mock_prefab = {"encounter_cost": 1, "tags": ["enemy", "mini_boss"]}
        self.mock_pm.get_prefab.return_value = mock_prefab
        self.mock_tm.get_encounter_preset.return_value = {"id": "normal", "elite_cap": 3, "mini_boss_cap": 2}

        with patch("os.path.exists", return_value=True):

            report = generate_encounter_report([fixture_path], difficulties=["normal"])
            output = asdict(report)

            # Verify schema structure
            self.assertEqual(output.get("schema_version"), 1)
            self.assertIn("scenes", output)
            self.assertEqual(len(output["scenes"]), 1)
            scene = output["scenes"][0]

            expected_keys = {
                "scene_path", "difficulty", "encounter_budget", "boss_budget_reserve",
                "elite_cap", "allow_elites", "encounter_layout", "encounter_seed",
                "total_spawn_cost", "spawn_count", "elite_count", "boss_guard_heuristic",
                "mini_boss_cap", "allow_mini_bosses",
                "mini_boss_count", "mini_boss_cost", "mini_boss_cost_share",
                "groups"
            }
            self.assertTrue(expected_keys.issubset(scene.keys()))

            # The fixture's two goblins are placed already (no placeholder to fill); each costs its mini-boss price (3),
            # from the mock prefab, and the room's caps come from the mock theme manager's preset.
            self.assertEqual((scene["spawn_count"], scene["total_spawn_cost"]), (2, 6.0))
            self.assertEqual((scene["elite_cap"], scene["mini_boss_cap"]), (3, 2))
            self.assertEqual(scene["difficulty"], "normal")
            self.assertEqual(scene["encounter_seed"], 12345)
            self.assertEqual(scene["elite_count"], 0)
            self.assertEqual(scene["mini_boss_count"], 2)
            self.assertGreater(scene["mini_boss_cost"], 0.0)

            group_keys = {"group_id", "budget", "spawn_count", "elite_count", "cost", "mini_boss_count", "mini_boss_cost", "mini_boss_cost_share"}
            self.assertEqual(len(scene["groups"]), 2)
            for g in scene["groups"]:
                self.assertTrue(group_keys.issubset(g.keys()))
                self.assertEqual(g["elite_count"], 0)
                self.assertEqual(g["mini_boss_count"], 1)
