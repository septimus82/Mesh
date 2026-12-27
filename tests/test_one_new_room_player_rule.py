"""Studio's New Room and the command line's scene templates give a new room the same player (one rule, in
``engine.project_ops_base``), and that rule loads no arcade (a plan's look-ahead may not start a subprocess)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from engine.project_scaffold import create_project

pytestmark = pytest.mark.integration  # (a subprocess, projects in tmp_path)

REPO = Path(__file__).resolve().parents[1]


def _world(root: Path) -> str:
    return str(json.loads((root / "config.json").read_text(encoding="utf-8"))["world_file"])


def test_studio_and_the_scaffold_give_a_new_room_the_same_player(tmp_path: Path) -> None:
    from engine.studio_project import Project
    from engine.tooling.scaffold import project_player

    create_project(tmp_path / "game", "game")
    project = Project.open(tmp_path / "game", _world(tmp_path / "game"))
    assert project is not None
    player = project.player_template()
    assert player is not None and project_player(tmp_path / "game") == player


@pytest.mark.parametrize("damage", ["world", "room"])
def test_a_damaged_world_or_room_falls_back_to_none(tmp_path: Path, damage: str) -> None:
    from engine.tooling.scaffold import project_player

    root = tmp_path / "game"
    create_project(root, "game")
    world = root / _world(root)
    target = world if damage == "world" else root / next(iter(json.loads(world.read_text(encoding="utf-8"))["scenes"].values()))["path"]
    target.write_bytes(b"{ not json")
    assert project_player(root) is None


def test_the_rule_loads_no_arcade(tmp_path: Path) -> None:
    create_project(tmp_path / "game", "game")
    code = ("import sys\nfrom pathlib import Path\nfrom engine.tooling.scaffold import project_player\n"
            "assert project_player(Path(sys.argv[1])) is not None\nassert 'arcade' not in sys.modules\n")
    env = {k: v for k, v in os.environ.items() if k != "MESH_REPO_ROOT"}
    done = subprocess.run([sys.executable, "-c", code, str(tmp_path / "game")], cwd=REPO, capture_output=True, text=True,
                          timeout=120, env={**env, "PYTHONPATH": str(REPO)})
    assert done.returncode == 0, done.stderr
