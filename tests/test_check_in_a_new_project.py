"""G3 items 21, 22, 23, 28: `mesh check` in a project made by `mesh new`, as a creator runs it (real subprocesses)."""

from __future__ import annotations

import json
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


def test_frozen_check_sees_a_changed_items_file_as_doctor_does(game: Path) -> None:  # item 23
    assert _mesh(game, "lock-packs").returncode == 0
    right = _mesh(game, "check", "--frozen")
    assert right.returncode == 0 and "Content lock verified" in right.stdout, right.stdout
    lock = game / "content.lock.json"  # (another Mesh version wrote it: no change to the content)
    saved = json.loads(lock.read_text(encoding="utf-8"))
    saved["engine_version"] = "0.0.0-other"
    lock.write_text(json.dumps(saved), encoding="utf-8")
    assert _mesh(game, "check", "--frozen").returncode == 0
    items = game / "assets" / "data" / "items.json"
    items.write_text(items.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    doctor = _mesh(game, "doctor")
    frozen = _mesh(game, "check", "--frozen")
    assert "content.lock.json is out of date" in doctor.stdout, doctor.stdout
    assert frozen.returncode == 1 and "Frozen check FAILED" in frozen.stdout, frozen.stdout


def test_the_ci_check_preset_runs_the_full_check(game: Path) -> None:  # item 28
    config = json.loads((game / "config.json").read_text(encoding="utf-8"))
    config.setdefault("presets", {})["ci-check"] = {"action": "check", "args": {"full": True}, "description": "full check"}
    (game / "config.json").write_text(json.dumps(config), encoding="utf-8")
    done = _mesh(game, "run-preset", "ci-check")
    assert "Running CLI smoke tests" in done.stdout, done.stdout  # (only the full check starts them)


def test_frozen_check_without_a_lock_says_so(game: Path) -> None:  # (it ended in a traceback)
    done = _mesh(game, "check", "--frozen")
    assert done.returncode == 1 and "no content.lock.json found" in done.stdout and "Traceback" not in done.stderr, done.stdout


def test_check_help_says_full_is_for_meshs_own_repository(game: Path) -> None:
    assert "for Mesh's own repository" in " ".join(_mesh(game, "check", "--help").stdout.split())
