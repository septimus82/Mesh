"""``mesh undo-last-plan`` in a folder in no project never touches a nested project's files (TD3-T1c-2 review r1, P1).

A bare folder takes no lock now (D-6), so the undo has no ``Ownership`` to refuse a manifest entry that lies in a project
nested in the folder (one that was a plain folder when the plan ran and is a project, held by Mesh Studio in another
process, now). ``project_ownership.Unowned`` is that check. Failed at 92199cbc: rc 0, the Studio-held file was deleted.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.test_studio_project_ownership import REPO

pytestmark = pytest.mark.integration  # (subprocesses)
ROOM = "scenes/sub/a.json"


def _mesh(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-m", "mesh_cli", *args], cwd=cwd, capture_output=True, text=True, timeout=300,
                          env={**os.environ, "PYTHONPATH": str(REPO)})


def test_undo_in_a_bare_folder_refuses_the_file_of_a_project_studio_holds(tmp_path: Path) -> None:
    bare = tmp_path / "bare"
    bare.mkdir()
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"wizard": "p1", "version": 1, "inputs": {}, "actions": [
        {"type": "create_scene", "description": "a room", "args": {"path": ROOM, "template": "empty"}}]}), encoding="utf-8")
    applied = _mesh(bare, "apply-plan", "--no-lint", str(plan))
    assert applied.returncode == 0 and (bare / ROOM).is_file(), applied.stdout + applied.stderr
    assert not (bare / ".mesh" / "owner.lock").exists()  # (no project here, no lock)

    nested = bare / "scenes" / "sub"
    (nested / "config.json").write_text("{}", encoding="utf-8")  # the folder becomes a project ...
    studio = subprocess.Popen([sys.executable, "-c", (
        "import sys, time; sys.path.insert(0, sys.argv[1]); from engine.editor import project_ownership as o; "
        "h = o.acquire(sys.argv[2], o.STUDIO); print('held', flush=True); time.sleep(120)"), str(REPO), str(nested)],
        stdout=subprocess.PIPE, text=True)  # ... that Mesh Studio holds, in another process
    try:
        assert studio.stdout is not None and studio.stdout.readline().strip() == "held"
        before = hashlib.sha256((bare / ROOM).read_bytes()).hexdigest()
        undone = _mesh(bare, "undo-last-plan")
        assert undone.returncode != 0, undone.stdout
        assert "nothing was changed" in undone.stdout and "isn't a file of this project" in undone.stdout, undone.stdout
        assert (bare / ROOM).is_file() and hashlib.sha256((bare / ROOM).read_bytes()).hexdigest() == before
    finally:
        studio.kill()
        studio.wait(timeout=30)
        if studio.stdout is not None:
            studio.stdout.close()


def test_undo_in_a_bare_folder_still_undoes_its_own_files(tmp_path: Path) -> None:
    bare = tmp_path / "bare"
    bare.mkdir()
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"wizard": "p1", "version": 1, "inputs": {}, "actions": [
        {"type": "create_scene", "description": "a room", "args": {"path": ROOM, "template": "empty"}}]}), encoding="utf-8")
    assert _mesh(bare, "apply-plan", "--no-lint", str(plan)).returncode == 0
    undone = _mesh(bare, "undo-last-plan")
    assert undone.returncode == 0 and not (bare / ROOM).exists(), undone.stdout
