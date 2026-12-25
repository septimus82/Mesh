"""`mesh doctor` and content.lock.json: a lock another version of Mesh wrote still fits an unchanged project (it said "out
of date" after every version change), and every other difference is still an error."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from engine.content_lock import build_lock, write_lock
from engine.paths import reset_path_caches
from engine.tooling.doctor import DoctorRunner

pytestmark = pytest.mark.fast
WORLD = "worlds/main_world.json"
CHANGES: dict[str, Any] = {
    "version": 2,
    "packs": [],
    "overrides": {"assets/prefabs.json": {"provider": "a", "shadowed": ["b"]}},
    "content_files": {WORLD: "0" * 64},
    "audit_snapshot": {"unused_assets_count": 99},
}


@pytest.fixture
def lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """A locked project's lock, as written."""
    (tmp_path / "worlds").mkdir()
    (tmp_path / "config.json").write_text(json.dumps({"world_file": WORLD}), encoding="utf-8")
    (tmp_path / WORLD).write_text(json.dumps({"scenes": {}}), encoding="utf-8")
    monkeypatch.setenv("MESH_REPO_ROOT", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    reset_path_caches()
    yield build_lock(WORLD)
    reset_path_caches()


def _doctor(lock: dict[str, Any]) -> int:
    write_lock(Path("content.lock.json"), lock)
    run = DoctorRunner()._run_lock_audit(WORLD)
    assert run is not None and ("ERROR: content.lock.json is out of date" in run.output) == bool(run.exit_code), run
    return run.exit_code


def test_another_versions_lock_of_an_unchanged_project_is_up_to_date(lock: dict[str, Any]) -> None:
    assert _doctor(lock) == 0
    assert _doctor({**lock, "engine_version": "0.0.1"}) == 0


def test_every_other_part_of_the_lock_counts(lock: dict[str, Any]) -> None:
    assert set(lock) == {*CHANGES, "engine_version"}, "a new part of the lock: does a difference in it count?"
    for part, other in CHANGES.items():
        assert lock[part] != other and _doctor({**lock, part: other}) == 1, part
        assert _doctor({k: v for k, v in lock.items() if k != part}) == 1, f"no {part}"


def test_a_changed_world_is_out_of_date_whichever_version_locked_it(lock: dict[str, Any]) -> None:
    Path(WORLD).write_text(json.dumps({"scenes": {}, "title": "new"}), encoding="utf-8")
    assert _doctor({**lock, "engine_version": "0.0.1"}) == 1
