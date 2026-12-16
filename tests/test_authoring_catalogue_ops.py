"""TD3-T2c (owner D4): ``set_start_room`` and ``share_player`` are authoring operations: reachable from the command
line (``mesh author``) and MCP (``apply_changes``), validated, one transaction, one undo step, reviewable."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from engine import authoring, authoring_session
from engine.mcp_server import tools
from tests.test_shared_player import _legacy

REPO = Path(__file__).resolve().parents[1]
START = [{"op": "set_start_room", "key": "house"}]
SHARE = [{"op": "share_player", "source": "start"}]


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """An older project, every room holding its own player (so sharing it changes something)."""
    return _legacy(tmp_path / "game").root


def _hashes(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file() and ".mesh" not in p.relative_to(root).parts}  # (.mesh: the ownership lock)


def _cli(root: Path, changes: list, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    file = tmp_path / "changes.json"
    file.write_text(json.dumps(changes), encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(REPO)}
    return subprocess.run([sys.executable, "-m", "mesh_cli", "author", "apply", str(file), "--project", str(root)],
                          cwd=REPO, capture_output=True, text=True, env=env)


@pytest.mark.fast
def test_both_ops_are_listed_with_their_settings() -> None:
    listed = {o["op"]: o for o in authoring.describe()}
    assert [p["name"] for p in listed["set_start_room"]["params"]] == ["key"]
    assert [p["name"] for p in listed["share_player"]["params"]] == ["source"]
    assert listed["set_start_room"]["scope"] == listed["share_player"]["scope"] == "project"


@pytest.mark.fast
def test_set_start_room_over_mcp_reviews_applies_and_undoes(root: Path) -> None:
    before = _hashes(root)
    preview = tools.apply_changes(START, root=str(root), dry_run=True)
    assert preview["ok"] and any(line.startswith("Start room:") and "house" in line for line in preview["summary"])
    assert _hashes(root) == before
    done = tools.apply_changes(START, root=str(root))
    assert done["ok"] and _hashes(root) != before
    assert authoring_session.open_project(root).start_key() == "house"


@pytest.mark.fast
def test_undo_is_one_step_and_restores_the_documents(root: Path) -> None:
    project = authoring_session.open_project(root)
    original = json.loads(json.dumps(project.all_documents()))
    authoring.apply(project, [*START, *SHARE])
    assert project.start_key() == "house" and project.player is not None
    assert project.undo()
    assert project.all_documents() == original
    before = _hashes(root)
    project.save()
    assert _hashes(root) == before  # undone: nothing differs from what is on disk


@pytest.mark.fast
def test_share_player_over_mcp_writes_the_shared_player_and_reviews(root: Path) -> None:
    preview = tools.apply_changes(SHARE, root=str(root), dry_run=True)
    assert preview["ok"] and any("shares one player" in line for line in preview["summary"])
    assert tools.apply_changes(SHARE, root=str(root))["ok"]
    assert authoring_session.open_project(root).player is not None


@pytest.mark.integration
def test_both_ops_from_the_command_line(root: Path, tmp_path: Path) -> None:
    run = _cli(root, [*START, *SHARE], tmp_path)
    assert run.returncode == 0, run.stdout + run.stderr
    project = authoring_session.open_project(root)
    assert project.start_key() == "house" and project.player is not None


@pytest.mark.integration
@pytest.mark.parametrize("bad", [[{"op": "set_start_room", "key": "attic"}], [{"op": "set_start_room"}],
                                 [{"op": "share_player", "source": "attic"}],
                                 [*START, {"op": "set_start_room", "key": "nowhere"}]])
def test_a_refused_change_leaves_every_file_byte_identical(root: Path, tmp_path: Path, bad: list) -> None:
    before = _hashes(root)
    run = _cli(root, bad, tmp_path)
    assert run.returncode == 1, run.stdout + run.stderr
    result = json.loads(run.stdout)
    assert not result["ok"] and result["reason"] == "invalid_change"
    assert _hashes(root) == before
    assert not tools.apply_changes(bad, root=str(root))["ok"]
    assert _hashes(root) == before


@pytest.mark.fast
def test_a_refusal_names_the_setting(root: Path) -> None:
    with pytest.raises(authoring.ChangeError, match="setting 'key'"):
        authoring.apply(authoring_session.open_project(root), [{"op": "set_start_room", "key": "attic"}])
    with pytest.raises(authoring.ChangeError, match="setting 'source'"):
        authoring.apply(authoring_session.open_project(root), [{"op": "share_player", "source": "attic"}])
