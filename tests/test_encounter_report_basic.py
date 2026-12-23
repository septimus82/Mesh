import unittest
from unittest.mock import MagicMock, patch

import pytest

from engine.encounter_report import generate_encounter_report

pytestmark = pytest.mark.builtin_behaviours

class TestEncounterReportBasic(unittest.TestCase):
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

    def test_basic_report_generation(self):
        # Setup mock scene
        scene_data = {
            "settings": {
                "region_theme": "forest",
                "use_theme_spawns": True,
                "encounter_budget": 10,
                "encounter_budget_profile": "normal"
            },
            "entities": [
                {"prefab_id": "theme_enemy_placeholder", "encounter_group": "default"}
            ]
        }
        self.mock_loader.load_scene.return_value = scene_data

        # Setup mock theme
        mock_theme = MagicMock()
        mock_theme.default_variant_id = None  # (a variant would be asked of the prefab mock, which has none to give)
        self.mock_tm.get_theme.return_value = mock_theme

        # Setup mock encounter set
        mock_set = MagicMock()
        mock_set.enemy_prefab_ids = ["goblin"]
        mock_set.variant_id = None
        self.mock_tm.resolve_encounter_set_for_theme.return_value = mock_set

        # Setup mock prefab
        mock_prefab = {"encounter_cost": 2, "tags": ["enemy"]}
        self.mock_pm.get_prefab.return_value = mock_prefab
        self.mock_tm.get_encounter_preset.return_value = None  # (no preset: a mock one would set caps of its own)

        with patch("os.path.exists", return_value=True):
            report = generate_encounter_report(["test_scene.json"], difficulties=["normal"])

            self.assertEqual(len(report.scenes), 1)
            scene_report = report.scenes[0]
            self.assertEqual(scene_report.scene_path, "test_scene.json")
            self.assertEqual(scene_report.difficulty, "normal")
            self.assertIsNotNone(scene_report)

            # The placeholder became the encounter set's goblin, at the cost its prefab gives.
            self.assertEqual((scene_report.spawn_count, scene_report.total_spawn_cost), (1, 2.0))
            self.mock_tm.resolve_encounter_set_for_theme.assert_called_once_with("forest")
            self.mock_pm.get_prefab.assert_called_with("goblin")

    def test_report_skips_invalid_scenes(self):
        self.mock_loader.load_scene.side_effect = Exception("Load failed")
        with patch("os.path.exists", return_value=True):
            report = generate_encounter_report(["bad_scene.json"])
            self.assertEqual(len(report.scenes), 0)
