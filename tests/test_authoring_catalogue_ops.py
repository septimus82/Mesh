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

from engine import authoring, authoring_session, project_ownership
from engine.mcp_server import tools
from engine.project_scaffold import create_project
from tests.test_shared_player import _legacy

REPO = Path(__file__).resolve().parents[1]
START = [{"op": "set_start_room", "key": "house"}]
SHARE = [{"op": "share_player", "source": "start"}]
HD2D = [{"op": "add_hd2d_room", "label": "Glade", "width_m": 16, "depth_m": 12}]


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
                          cwd=REPO, capture_output=True, text=True, env=env, timeout=120)


@pytest.mark.fast
def test_both_ops_are_listed_with_their_settings() -> None:
    listed = {o["op"]: o for o in authoring.describe()}
    assert [p["name"] for p in listed["set_start_room"]["params"]] == ["key"]
    assert [p["name"] for p in listed["share_player"]["params"]] == ["source"]
    assert listed["set_start_room"]["scope"] == listed["share_player"]["scope"] == "project"


@pytest.mark.fast
def test_set_start_room_over_mcp_reviews_and_applies(root: Path) -> None:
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
def test_share_player_refuses_a_source_room_with_no_player_of_its_own(root: Path) -> None:
    project = authoring_session.open_project(root)
    house = next(e for e in project.scene("house")["entities"] if e.get("tag") == "player")
    batch = [{"op": "remove_entity", "room": "house", "entity_id": house["id"]},
             {"op": "share_player", "source": "house"}]
    before = _hashes(root)
    with pytest.raises(authoring.ChangeError, match="room 'house' has no player of its own") as caught:
        authoring.apply(project, batch)
    assert caught.value.index == 1
    refused = tools.apply_changes(batch, root=str(root))
    assert not refused["ok"] and refused["reason"] == "invalid_change" and "house" in refused["message"]
    assert _hashes(root) == before


@pytest.mark.integration
@pytest.mark.parametrize("changes", [START, SHARE, HD2D])
def test_a_project_held_by_another_owner_is_refused_and_nothing_is_written(root: Path, changes: list) -> None:
    before = _hashes(root)
    held = project_ownership.acquire(root, project_ownership.EDITOR)
    try:
        refused = tools.apply_changes(changes, root=str(root))
        assert not refused["ok"]
        assert _hashes(root) == before
    finally:
        held.release()
    assert _hashes(root) == before


@pytest.mark.fast
def test_a_refusal_names_the_setting(root: Path) -> None:
    with pytest.raises(authoring.ChangeError, match="setting 'key'"):
        authoring.apply(authoring_session.open_project(root), [{"op": "set_start_room", "key": "attic"}])
    with pytest.raises(authoring.ChangeError, match="setting 'source'"):
        authoring.apply(authoring_session.open_project(root), [{"op": "share_player", "source": "attic"}])


# --- add_hd2d_room: needs the HD-2D starter kit already in the project (owner decision, T2c) -------------------------
@pytest.fixture
def kit_root(tmp_path: Path) -> Path:
    path = tmp_path / "hd2d"
    create_project(path, "Game", template_id="hd2d_rpg")
    return path


def _rooms(root: Path) -> list[str]:
    return [label for _key, label, _path in authoring_session.open_project(root).rooms()]


@pytest.mark.fast
def test_add_hd2d_room_is_listed() -> None:
    listed = {o["op"]: o for o in authoring.describe()}["add_hd2d_room"]
    assert [p["name"] for p in listed["params"]] == ["label", "width_m", "depth_m", "outdoor"]  # no install setting
    assert listed["scope"] == "project"


@pytest.mark.integration
def test_add_hd2d_room_over_mcp_and_the_command_line(kit_root: Path, tmp_path: Path) -> None:
    before = _hashes(kit_root)
    preview = tools.apply_changes(HD2D, root=str(kit_root), dry_run=True)
    assert preview["ok"] and any("Glade" in line for line in preview["summary"])
    assert _hashes(kit_root) == before
    run = _cli(kit_root, HD2D, tmp_path)
    assert run.returncode == 0, run.stdout + run.stderr
    assert "Glade" in _rooms(kit_root)


@pytest.mark.integration
def test_add_hd2d_room_undo_leaves_the_files_as_they_were(kit_root: Path) -> None:
    before = _hashes(kit_root)
    project = authoring_session.open_project(kit_root)
    authoring.apply(project, HD2D)
    assert any(label == "Glade" for _k, label, _p in project.rooms())
    assert project.undo() and not any(label == "Glade" for _k, label, _p in project.rooms())
    project.discard_unsaved_files()  # (closing the project: its map file stays only while undo/redo could use it)
    assert _hashes(kit_root) == before
    project.save()
    assert _hashes(kit_root) == before


@pytest.mark.integration
def test_a_later_refused_change_leaves_the_disk_byte_identical(kit_root: Path, tmp_path: Path) -> None:
    before = _hashes(kit_root)
    bad = [*HD2D, {"op": "set_start_room", "key": "nowhere"}]
    run = _cli(kit_root, bad, tmp_path)
    assert run.returncode == 1 and json.loads(run.stdout)["reason"] == "invalid_change"
    assert _hashes(kit_root) == before
    assert not tools.apply_changes(bad, root=str(kit_root))["ok"]
    assert _hashes(kit_root) == before


@pytest.mark.integration
def test_without_the_kit_it_is_refused_and_no_file_is_made(root: Path, tmp_path: Path) -> None:
    assert not (root / "assets/models").exists()
    before = _hashes(root)
    for run_it in (lambda: tools.apply_changes(HD2D, root=str(root)), lambda: tools.apply_changes(HD2D, root=str(root), dry_run=True)):
        refused = run_it()
        assert not refused["ok"] and refused["reason"] == "invalid_change" and "starter kit" in refused["message"]
        assert "Studio" in refused["message"]
        assert _hashes(root) == before and not (root / "assets/models").exists()
    run = _cli(root, HD2D, tmp_path)
    assert run.returncode == 1 and _hashes(root) == before
    assert not (root / "assets/models").exists() and not (root / "assets/models/catalog.json").exists()
    with pytest.raises(authoring.ChangeError, match="starter kit"):  # (the dry run then the real apply: still no way in)
        authoring.apply(authoring_session.open_project(root), HD2D)
    assert _hashes(root) == before and not (root / "assets/models").exists()


@pytest.mark.integration
def test_the_refusal_names_what_installs_the_kit_and_not_a_model_import(root: Path) -> None:
    refused = tools.apply_changes(HD2D, root=str(root))
    message = refused["message"]
    assert "doesn't have Mesh's HD-2D starter kit" in message
    assert "add an HD-2D room" in message and "place a campfire" in message and "import" not in message


@pytest.mark.integration
def test_an_out_of_date_kit_is_refused_as_out_of_date_not_as_missing(kit_root: Path) -> None:
    sheet = next(p for p in sorted((kit_root / "assets/hd2d_starter").rglob("*.png")))
    sheet.unlink()  # (a kit texture gone: the kit is incomplete, not absent)
    before = _hashes(kit_root)
    refused = tools.apply_changes(HD2D, root=str(kit_root))
    assert not refused["ok"] and "out-of-date or incomplete" in refused["message"]
    assert "doesn't have" not in refused["message"] and _hashes(kit_root) == before
