from unittest.mock import ANY, patch

import pytest

from engine.tooling import wizard_command


class TestWizardCommand:
    @patch("engine.tooling.wizard_command.run_pipeline_result")
    @patch("engine.tooling.wizard_command.json_io.write_json_atomic")
    def test_new_questline_flow(self, mock_write_json, mock_run_pipeline, capsys):
        mock_run_pipeline.side_effect = AssertionError("wizard should not run pipeline unless --run/--apply is set")

        argv = [
            "new-questline",
            "--name-prefix",
            "TestQuest",
            "--scene",
            "scenes/test.json",
            "--plan",
            "plan.json",
            "--world",
            "worlds/main_world.json",
        ]
        ret = wizard_command.main(argv)
        assert ret == 0

        out = capsys.readouterr().out
        assert "Next step:" in out
        mock_write_json.assert_called_with("plan.json", ANY)

    def test_unknown_subcommand(self):
        with pytest.raises(SystemExit):
            wizard_command.main(["unknown"])

    @pytest.mark.fast
    @pytest.mark.parametrize("wizard", ["new-region", "new-questline", "shrine"])
    def test_name_and_name_prefix_both_name_what_it_makes(self, wizard, tmp_path, monkeypatch, capsys):
        """`new-region --name X` crashed, `new-questline --name X` planned "None_scene.json" (and perks without a
        world a door into a world called "None")."""
        import json

        monkeypatch.chdir(tmp_path)
        plans = []
        for option in ("--name-prefix", "--name"):
            assert wizard_command.main([wizard, option, "cove", "--perks", "a", "--plan", "plan.json"]) == 0
            plans.append(json.loads((tmp_path / "plan.json").read_text(encoding="utf-8"))["actions"])
            (tmp_path / "plan.json").unlink()
        assert plans[0] == plans[1] and "None" not in json.dumps(plans[1])
        capsys.readouterr()
        assert wizard_command.main([wizard, "--perks", "a", "--plan", "plan.json"]) == 1
        assert capsys.readouterr().out == f"[Mesh][Wizard] Error: {wizard} needs a name: --name-prefix NAME\n"
        assert not (tmp_path / "plan.json").exists()
