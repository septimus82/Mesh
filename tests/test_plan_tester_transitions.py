import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

import mesh_cli
from engine.tooling.plan_tester import PlanTester
from engine.tooling.plan_types import Action, Plan


class TestPlanTesterTransitions(unittest.TestCase):
    def setUp(self) -> None:
        self.test_dir = Path(tempfile.mkdtemp())
        self.tester = PlanTester(self.test_dir)

        # Create dummy source scene
        self.source_scene_path = self.test_dir / "source.json"
        with open(self.source_scene_path, "w") as f:
            json.dump({"entities": []}, f)

    def tearDown(self) -> None:
        shutil.rmtree(self.test_dir)

    def test_infer_transition_test(self) -> None:
        """Test that PlanTester infers a transition test from add_transition action."""
        plan = Plan(
            wizard="edit-scene",
            version=1,
            inputs={"path": "source.json"},
            actions=[
                Action(
                    type="add_transition",
                    args={
                        "scene_path": "source.json",
                        "target_scene": "target.json"
                    },
                    description="Add transition"
                )
            ]
        )

        tests = self.tester.infer_tests(plan)
        self.assertEqual(len(tests), 1)
        self.assertEqual(tests[0].type, "transition")
        self.assertEqual(tests[0].name, "Transition: source.json -> target.json")

        assertions = tests[0].assertions
        self.assertEqual(len(assertions), 2)
        self.assertEqual(assertions[0]["type"], "scene_loadable")
        self.assertEqual(assertions[0]["path"], "source.json")
        self.assertEqual(assertions[1]["type"], "transition_valid")
        self.assertEqual(assertions[1]["target"], "target.json")

    def test_run_transition_test_path_success(self) -> None:
        """Test that transition test passes when target is a valid file path."""
        # Create target scene
        target_path = self.test_dir / "target.json"
        with open(target_path, "w") as f:
            json.dump({"entities": []}, f)

        test_spec = self.tester.infer_tests(Plan(
            wizard="edit-scene",
            version=1,
            inputs={},
            actions=[Action(type="add_transition", args={"scene_path": "source.json", "target_scene": "target.json"}, description="")]
        ))[0]

        with patch("engine.paths.resolve_path", side_effect=lambda p: self.test_dir / p):
            report = self.tester.run_tests([test_spec])
            self.assertTrue(report.passed)
            self.assertTrue(report.tests[0]["passed"])

    def test_run_transition_test_id_success(self) -> None:
        """Test that transition test passes when target is a valid scene ID."""
        # Create target scene
        target_path = self.test_dir / "target.json"
        with open(target_path, "w") as f:
            json.dump({"entities": []}, f)

        # Create world definition
        worlds_dir = self.test_dir / "worlds"
        worlds_dir.mkdir()
        with open(worlds_dir / "main.json", "w") as f:
            json.dump({
                "scenes": {
                    "target_id": {"path": "target.json"}
                }
            }, f)

        test_spec = self.tester.infer_tests(Plan(
            wizard="edit-scene",
            version=1,
            inputs={},
            actions=[Action(type="add_transition", args={"scene_path": "source.json", "target_scene": "target_id"}, description="")]
        ))[0]

        with patch("engine.paths.resolve_path", side_effect=lambda p: self.test_dir / p):
            report = self.tester.run_tests([test_spec])
            self.assertTrue(report.passed)

    def test_run_transition_test_fail(self) -> None:
        """Test that transition test fails when target is missing."""
        test_spec = self.tester.infer_tests(Plan(
            wizard="edit-scene",
            version=1,
            inputs={},
            actions=[Action(type="add_transition", args={"scene_path": "source.json", "target_scene": "missing.json"}, description="")]
        ))[0]

        with patch("engine.paths.resolve_path", side_effect=lambda p: self.test_dir / p):
            report = self.tester.run_tests([test_spec])
            self.assertFalse(report.passed)
            self.assertIn("Transition target 'missing.json' could not be resolved", report.tests[0]["error"])


@pytest.mark.integration
def test_a_plan_may_make_a_door_to_a_room_that_is_there_already(tmp_path, monkeypatch, capsys) -> None:
    """`mesh plan test-ai` and `apply-plan --ai-safe` refused it: the sandbox they try the plan in had no such room."""
    from engine.paths import reset_path_caches
    from engine.project_scaffold import create_project

    game = tmp_path / "game"
    create_project(game, "game")
    monkeypatch.chdir(game)
    monkeypatch.delenv("MESH_REPO_ROOT", raising=False)
    reset_path_caches()
    start, outside = "packs/core_regions/scenes/start.json", tmp_path / "elsewhere.json"
    outside.write_text('{"entities": []}', encoding="utf-8")

    def plan(target: str) -> str:
        actions = [{"type": "create_scene", "args": {"path": "scenes/cellar.json", "template": "topdown"}, "description": ""},
                   {"type": "add_transition", "description": "",
                    "args": {"scene_path": "scenes/cellar.json", "target_scene": target, "x": 1, "y": 2}}]
        (game / "plan.json").write_text(json.dumps({"wizard": "ai", "version": 1, "actions": actions,
                                                    "inputs": {"meta": {"touches": ["scenes/cellar.json"]}}}), encoding="utf-8")
        return "plan.json"

    try:
        assert mesh_cli.main(["plan", "test-ai", plan("packs/core_regions/scenes/nowhere.json")]) == 1
        assert "'packs/core_regions/scenes/nowhere.json' could not be resolved" in capsys.readouterr().out
        for target in (start, str(game / start), str(outside)):  # (a room outside the project is left where it is)
            assert mesh_cli.main(["plan", "test-ai", plan(target)]) == 0, capsys.readouterr().out
        assert mesh_cli.main(["apply-plan", "--ai-safe", plan(start)]) == 0, capsys.readouterr().out
    finally:
        reset_path_caches()
    assert start in (game / "scenes/cellar.json").read_text(encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
