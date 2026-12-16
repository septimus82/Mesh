"""A folder in no project takes no lock, and still never writes the files of a project nested in it (TD3-T1c-2, #917 D-6).

MCP, ``mesh apply-plan`` and the console's ``ai_job`` used to lock the folder they start in even when it was in no
project; that lock refused a nested project's files (``Ownership.owns``). With no lock, that refusal has to come from the
folder itself: a file whose ``owner_of`` is a project is refused. (``apply-plan``: ``_check_records_here`` asks ``owner_of``,
T1c-1, so a path in a project other than the current folder's, a bare folder included, is refused with nothing written.)
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

from engine.console_runtime.handlers_ai import handle_ai_job
from engine.mcp_server import tools
from engine.project_scaffold import create_project
from tests.test_studio_project_ownership import REPO

pytestmark = pytest.mark.integration  # (real folders; a subprocess)
SCENE = "packs/core_regions/scenes/start.json"
LIGHT = {"x": 1, "y": 1, "radius": 9}


def _layout(tmp_path: Path) -> tuple[Path, Path]:
    bare, nested = tmp_path / "bare", tmp_path / "bare" / "game"
    bare.mkdir()
    create_project(nested, "game")
    return bare, nested


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_mcp_in_a_bare_folder_takes_no_lock_and_refuses_a_nested_projects_file(tmp_path: Path) -> None:
    bare, nested = _layout(tmp_path)
    before = _sha(nested / SCENE)
    result = tools.apply_ops([{"type": "add_light", "scene_path": f"game/{SCENE}", "light": LIGHT}], root=str(bare), validate=False)
    assert result["ok"] is False, result
    assert "is in a Mesh project, but" in json.dumps(result)
    assert _sha(nested / SCENE) == before
    assert not (bare / ".mesh" / "owner.lock").exists()  # (no project, no lock)


def test_ai_job_in_a_bare_folder_takes_no_lock_and_refuses_a_nested_projects_file(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bare, nested = _layout(tmp_path)
    before = _sha(nested / SCENE)
    job = bare / "job.json"
    job.write_text(json.dumps({"operations": [{"type": "add_light", "scene_path": f"game/{SCENE}", "light": LIGHT}]}),
                   encoding="utf-8")
    monkeypatch.chdir(bare)
    monkeypatch.setenv("MESH_REPO_ROOT", str(bare))
    said: list[str] = []
    controller = types.SimpleNamespace(log=said.append, window=types.SimpleNamespace(
        studio=None, project_ownership=None, editor_controller=None))
    handle_ai_job(controller, [str(job)])
    assert any("is in a Mesh project, but" in line for line in said), said
    assert _sha(nested / SCENE) == before
    assert not (bare / ".mesh" / "owner.lock").exists()


def test_apply_plan_in_a_bare_folder_takes_no_lock_and_refuses_a_nested_projects_file(tmp_path: Path) -> None:
    bare, nested = _layout(tmp_path)
    before = _sha(nested / SCENE)
    plan = {"wizard": "x", "version": 1, "inputs": {}, "actions": [
        {"type": "polish_scene", "args": {"path": str(nested / SCENE)}, "description": "d"}]}
    (bare / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    done = subprocess.run([sys.executable, "-m", "mesh_cli", "apply-plan", "plan.json"], cwd=bare, capture_output=True,
                          text=True, timeout=300, env={**os.environ, "PYTHONPATH": str(REPO)})
    assert _sha(nested / SCENE) == before, done.stdout
    assert done.returncode != 0 and "nothing of it is written" in done.stdout, done.stdout
    assert not (bare / ".mesh" / "owner.lock").exists()
