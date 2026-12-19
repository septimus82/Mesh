"""``plan test-ai`` / ``plan test --sandbox`` run a plan in a temp copy, and cannot write a project through an absolute
path (TD3-T1c, #917; audit C_ownership_writers.md section 1.D).

Before, an absolute action path into a packs/-only project (no ``config.json``) passed the check that keeps a plan's undo
records in the folder it runs in (it looked only for ``config.json`` projects), so the "sandbox" run wrote that project's
files with no lock. Now the nearest project of either kind decides, and the plan is refused with nothing written.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.test_studio_project_ownership import REPO

pytestmark = pytest.mark.integration  # (a subprocess)


def _plan(target: Path) -> str:
    return json.dumps({"wizard": "x", "version": 1, "inputs": {}, "actions": [
        {"type": "create_scene", "args": {"path": str(target), "template": "empty"}, "description": "d"}]})


@pytest.mark.parametrize("kind", ["packs_only", "config_json"])
def test_an_absolute_path_into_a_project_is_refused_in_the_sandbox(tmp_path: Path, kind: str) -> None:
    """Failed at the base for ``packs_only``: the scene was written into the other project."""
    project, elsewhere = tmp_path / "project", tmp_path / "run_here"
    (project / "packs").mkdir(parents=True)
    elsewhere.mkdir()
    if kind == "config_json":
        (project / "config.json").write_bytes(b"{}\n")
    target = project / "scenes" / "escaped.json"
    (tmp_path / "plan.json").write_text(_plan(target), encoding="utf-8")
    done = subprocess.run([sys.executable, "-m", "mesh_cli", "plan", "test-ai", str(tmp_path / "plan.json")], cwd=elsewhere,
                          capture_output=True, text=True, timeout=300, env={**os.environ, "PYTHONPATH": str(REPO)})
    assert not target.exists(), done.stdout
    assert "nothing of it is written" in done.stdout
    assert done.returncode != 0
