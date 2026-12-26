import shlex
import unittest

import pytest

import mesh_cli
from engine.paths import reset_path_caches
from engine.tooling import recipes_command
from tests.utils.args_factory import make_recipes_args


class TestRecipesCommand(unittest.TestCase):
    def test_recipes_output(self):
        args = make_recipes_args()

        # Capture stdout
        import sys
        from io import StringIO
        captured_output = StringIO()
        sys.stdout = captured_output

        try:
            recipes_command.recipes_command(args)
        finally:
            sys.stdout = sys.__stdout__

        output = captured_output.getvalue()
        self.assertIn("Mesh Workflow Recipes", output)
        self.assertIn("Create New Scene", output)


def _commands(text):
    """The mesh commands ``text``'s steps name, each as its arguments."""
    steps = [line.partition(":")[2].strip() for line in text.splitlines()]
    return [shlex.split(step)[1:] for step in steps if step.startswith("mesh ")]


@pytest.fixture
def printed(tmp_path, monkeypatch, capsys):
    """What ``mesh recipes`` prints in a new project, from inside it."""
    from engine.project_scaffold import create_project

    create_project(tmp_path / "game", "game")
    monkeypatch.chdir(tmp_path / "game")
    monkeypatch.delenv("MESH_REPO_ROOT", raising=False)
    reset_path_caches()
    assert mesh_cli.main(["recipes"]) == 0
    yield capsys.readouterr().out
    reset_path_caches()


@pytest.mark.integration
def test_every_recipe_runs_in_a_new_project_as_it_is_printed(printed, tmp_path):
    """Many were refused (`mesh wizard region`, `build-demo --out`, presets only Mesh's own config.json has)."""
    game = tmp_path / "game"
    commands = _commands(printed)
    assert len(commands) == sum(len(_commands("\n".join(r["steps"]))) for r in recipes_command.RECIPES.values()) > 20
    assert "packs/core_regions/worlds/main.json" in printed and recipes_command.WORLD not in printed
    region = next(command for command in commands if command[0] == "wizard")
    assert mesh_cli.main([*region[:-1], "plan.json", "--name-prefix", "ai"]) == 0  # (the plan an outside AI writes)
    for command in commands:
        if command[:2] == ["export", "build"]:  # (copies the whole engine; tests/test_export_*.py run it)
            assert mesh_cli.create_parser().parse_args(command).out.startswith("dist/")
            continue
        assert mesh_cli.main(command) == 0, command
    for made in ("scenes/my_scene.json", "scenes/demo_region_hub.json", "my_mod/manifest.json", "content.lock.json",
                 "docs/plan_ai_schema.json", ".mesh/reports/encounters_after.json"):
        assert (game / made).is_file(), made


@pytest.mark.integration
def test_commands_mesh_suggests_after_a_failure_are_commands_it_takes(printed, tmp_path, capsys):
    """doctor and explain print `mesh validate-all PATH`, which was refused; `new-scene` with a template that isn't there
    said it had made the room."""
    world = "packs/core_regions/worlds/main.json"
    assert mesh_cli.main(["validate-all", world]) == mesh_cli.main(["validate-all", "--path", world]) == 0
    assert mesh_cli.main(["validate-all", "nowhere.json"]) == 1
    capsys.readouterr()
    assert mesh_cli.main(["new-scene", "attic", "--template", "basic"]) == 1
    out = capsys.readouterr().out
    assert "Unknown template 'basic'" in out and "Created" not in out
    assert not (tmp_path / "game/scenes/attic.json").exists()


if __name__ == '__main__':
    unittest.main()
