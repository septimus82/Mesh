"""The session guard on the checkout's git-ignored .mesh/, saves/ and artifacts/ (tests/conftest.py, D-07, S6b): what
counts as a test's write there, checked on a stand-in checkout."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.conftest import _changed_entries, _checkout_ignored_entries

pytestmark = pytest.mark.integration


def test_writes_into_mesh_or_artifacts_count_and_the_runners_streamed_log_does_not(tmp_path: Path) -> None:
    (tmp_path / ".mesh").mkdir()
    (tmp_path / ".mesh" / "owner.lock").write_text("", encoding="utf-8")
    (tmp_path / ".mesh" / "editor_ui_state.json").write_text("{}", encoding="utf-8")
    (tmp_path / "artifacts").mkdir()
    (tmp_path / "artifacts" / "pytest_fast.log").write_text("start\n", encoding="utf-8")
    (tmp_path / "scenes").mkdir()
    before = _checkout_ignored_entries(tmp_path)
    assert _changed_entries(before, _checkout_ignored_entries(tmp_path)) == []

    with (tmp_path / "artifacts" / "pytest_fast.log").open("a", encoding="utf-8") as log:  # the runner's own log
        log.write("tests ran\n")
    (tmp_path / "scenes" / "room.json").write_text("{}", encoding="utf-8")  # tracked content: git status sees it
    assert _changed_entries(before, _checkout_ignored_entries(tmp_path)) == []

    lock = tmp_path / ".mesh" / "owner.lock"
    lock.write_text('{"kind": "legacy_editor"}', encoding="utf-8")  # a test took the project lock
    os.utime(lock, ns=(1, 1))
    (tmp_path / ".mesh" / "editor_ui_state.json").unlink()
    (tmp_path / ".mesh" / "reports").mkdir()
    (tmp_path / "artifacts" / "runtime_editor_import_ratchet.txt").write_text("7\n", encoding="utf-8")
    assert _changed_entries(before, _checkout_ignored_entries(tmp_path)) == [
        ".mesh/editor_ui_state.json", ".mesh/owner.lock", ".mesh/reports", "artifacts/runtime_editor_import_ratchet.txt"]


def test_creating_either_folder_counts(tmp_path: Path) -> None:
    before = _checkout_ignored_entries(tmp_path)
    assert before == {}
    (tmp_path / "artifacts").mkdir()
    (tmp_path / ".mesh").mkdir()
    assert _changed_entries(before, _checkout_ignored_entries(tmp_path)) == [".mesh", "artifacts"]


def test_a_save_in_the_checkouts_saves_folder_counts(tmp_path: Path) -> None:
    """S6b: a test's save in the checkout's saves/ made the title menu offer Continue to the next run there."""
    (tmp_path / "saves").mkdir()
    (tmp_path / "saves" / "slot2.json").write_text("{}", encoding="utf-8")  # one a person made playing from it
    before = _checkout_ignored_entries(tmp_path)
    (tmp_path / "saves" / "slot1.json").write_text("{}", encoding="utf-8")
    (tmp_path / "saves" / "slot2.json").write_text('{"meta": {}}', encoding="utf-8")
    os.utime(tmp_path / "saves" / "slot2.json", ns=(1, 1))
    assert _changed_entries(before, _checkout_ignored_entries(tmp_path)) == ["saves/slot1.json", "saves/slot2.json"]


def test_an_empty_saves_folder_doesnt_count(tmp_path: Path) -> None:
    """A game window of no project folder makes an empty saves/ where it runs: no save, no Continue offered."""
    before = _checkout_ignored_entries(tmp_path)
    (tmp_path / "saves" / "older").mkdir(parents=True)
    assert _changed_entries(before, _checkout_ignored_entries(tmp_path)) == []
    (tmp_path / "saves" / "older" / "save_1.json").write_text("{}", encoding="utf-8")
    assert _changed_entries(before, _checkout_ignored_entries(tmp_path)) == ["saves/older/save_1.json"]


def test_the_sessions_own_basetemp_and_cache_are_not_test_writes(tmp_path: Path) -> None:
    run = tmp_path / "artifacts" / "verify_demo_pytest" / "run1"  # where verify-demo puts its pytest's
    basetemp, cache = run / "basetemp", run / "cache"
    basetemp.mkdir(parents=True)
    before = _checkout_ignored_entries(tmp_path, skip=(basetemp, cache))
    (basetemp / "test_a0").mkdir()
    (basetemp / "test_a0" / "out.json").write_text("{}", encoding="utf-8")
    (cache / "v").mkdir(parents=True)
    assert _changed_entries(before, _checkout_ignored_entries(tmp_path, skip=(basetemp, cache))) == []

    (run / "report.json").write_text("{}", encoding="utf-8")  # beside them: a write like any other
    assert _changed_entries(before, _checkout_ignored_entries(tmp_path, skip=(basetemp, cache))) == [
        "artifacts/verify_demo_pytest/run1/report.json"]
