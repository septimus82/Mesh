import unittest
from unittest.mock import MagicMock, patch

import pytest

from engine.encounter_report import generate_encounter_report

pytestmark = pytest.mark.builtin_behaviours

class TestEncounterReportDeterminism(unittest.TestCase):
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

    def test_determinism(self):
        # Setup identical inputs
        scene_data = {
            "settings": {
                "region_theme": "forest",
                "use_theme_spawns": True,
                "encounter_budget": 1000,
                "encounter_seed": 12345
            },
            "entities": [
                {"prefab_id": "theme_enemy_placeholder", "encounter_group": "default"} for _ in range(12)
            ]
        }
        self.mock_loader.load_scene.return_value = scene_data

        mock_theme = MagicMock()
        mock_theme.default_variant_id = None
        self.mock_tm.get_theme.return_value = mock_theme

        mock_set = MagicMock()
        # Twelve spots and six enemies, each at its own cost: an unseeded draw would give another total.
        costs = {f"enemy_{n}": 2 ** n for n in range(6)}
        mock_set.enemy_prefab_ids = list(costs)
        mock_set.variant_id = None
        self.mock_tm.resolve_encounter_set_for_theme.return_value = mock_set

        self.mock_pm.get_prefab.side_effect = lambda pid: {"encounter_cost": costs[pid], "tags": ["enemy"]}
        self.mock_tm.get_encounter_preset.return_value = None

        with patch("os.path.exists", return_value=True):

            report1 = generate_encounter_report(["scene1.json"], difficulties=["normal"])
            report2 = generate_encounter_report(["scene1.json"], difficulties=["normal"])

            self.assertEqual(len(report1.scenes), 1)
            self.assertEqual(len(report2.scenes), 1)

            # Check key fields match
            s1 = report1.scenes[0]
            s2 = report2.scenes[0]

            self.assertEqual(s1.encounter_seed, s2.encounter_seed)
            self.assertEqual(s1.spawn_count, s2.spawn_count)
            self.assertEqual(s1.total_spawn_cost, s2.total_spawn_cost)
            self.assertEqual(s1, s2)
            self.assertEqual(s1.spawn_count, 12)
            self.assertGreater(s1.total_spawn_cost, 12.0)  # (the mock prefabs' costs, not the 1.0 of an unknown one)
