"""G3 items 21 and 22: `mesh check` in a project made by `mesh new`, as a creator runs it (real subprocesses)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from engine.project_scaffold import create_project

pytestmark = pytest.mark.integration  # (subprocesses)

REPO = Path(__file__).resolve().parents[1]


def _mesh(cwd: Path, *argv: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "MESH_REPO_ROOT"}
    return subprocess.run([sys.executable, "-m", "mesh_cli", *argv], cwd=cwd, capture_output=True, text=True,
                          timeout=300, env={**env, "PYTHONPATH": str(REPO)})


@pytest.fixture
def game(tmp_path: Path) -> Path:
    create_project(tmp_path / "game", "game")
    return tmp_path / "game"


def test_check_passes_in_a_new_project(game: Path) -> None:  # item 21 (it wanted worlds/main_world.json)
    done = _mesh(game, "check")
    assert done.returncode == 0 and "World file not found" not in done.stdout, done.stdout
    assert "packs/core_regions/worlds/main.json" in done.stdout


def test_check_full_starts_its_own_commands_outside_mesh_folder(game: Path) -> None:  # item 22 (a file `mesh_cli.py`)
    done = _mesh(game, "cli-smoke")
    assert "PASSED: doctor --json" in done.stdout and "can't open file" not in done.stdout + done.stderr, done.stdout
    full = _mesh(game, "check", "--full")
    assert "can't open file" not in full.stdout + full.stderr, full.stdout
