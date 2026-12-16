"""``mesh new --force`` keeps the project owned until the new one is made (TD3-T1c, #917 D-9).

Before, the lock was released after the old files were deleted and before the final ``rmtree`` and ``create_project``, so
another writer could own the folder in between. Now the ``.mesh`` folder with the lock file is kept, the lock is held while
the old files go and while ``create_project`` writes the new ones, and it is released only then. A second process (a real
``acquire``, not a mock) asks for the project at the moment ``create_project`` runs.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from engine import project_ownership as po
from engine import project_scaffold
from engine.project_scaffold import create_project
from mesh_cli.blank_project import create_blank_project
from tests.test_studio_project_ownership import REPO

pytestmark = pytest.mark.integration  # (a second process, OS locks)

ASK = ("import sys; sys.path.insert(0, sys.argv[1]); from engine import project_ownership as o\n"
       "try:\n    o.acquire(sys.argv[2], o.AUTHORING).release(); print('free')\n"
       "except o.OwnedElsewhere:\n    print('owned')")


def test_the_project_stays_owned_until_the_new_one_is_made(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                           capsys: pytest.CaptureFixture[str]) -> None:
    """Failed at the base: at ``create_project`` the lock was already released (the second process got it)."""
    project = tmp_path / "game"
    create_project(project, "game")
    (project / "old.txt").write_bytes(b"old\n")
    seen: list[str] = []

    def observe(root: Path, name: str, template_id: str = "blank") -> None:
        assert not (root / "old.txt").exists()  # (the old files are gone, and the new ones not yet written)
        asked = subprocess.run([sys.executable, "-c", ASK, str(REPO), str(root)], capture_output=True, text=True,
                               timeout=120)
        seen.append(asked.stdout.strip() or asked.stderr[-500:])
        create_project(root, name, template_id=template_id)

    monkeypatch.setattr(project_scaffold, "create_project", observe)
    assert create_blank_project("game", tmp_path, force=True) == 0, capsys.readouterr().err
    assert seen == ["owned"]
    assert (project / "config.json").is_file() and not (project / "old.txt").exists()
    assert po.owned(project) is None  # (let go once the new project is made)
    asked = subprocess.run([sys.executable, "-c", ASK, str(REPO), str(project)], capture_output=True, text=True,
                           timeout=120)
    assert asked.stdout.strip() == "free"
