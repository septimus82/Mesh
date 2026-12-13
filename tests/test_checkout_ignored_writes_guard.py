"""The session guard on the checkout's git-ignored .mesh/, saves/ and artifacts/ (tests/conftest.py, D-07, S6b): what
counts as a test's write there, checked on a stand-in checkout."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.conftest import _changed_entries, _checkout_ignored_entries, _foreign_env_names, _watched_entries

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


def test_an_empty_saves_folder_counts(tmp_path: Path) -> None:
    """TD3-T0a (was: "doesn't count", as an empty saves/ offers no Continue). The owner's rule is now that a test run
    leaves nothing in a checkout, and the session's MESH_SAVE_DIR keeps a game window of no project folder from making
    one, so a new saves/ means a test got round it. Folders that were there before still don't count."""
    before = _checkout_ignored_entries(tmp_path)
    (tmp_path / "saves" / "older").mkdir(parents=True)
    assert _changed_entries(before, _checkout_ignored_entries(tmp_path)) == ["saves", "saves/older"]
    (tmp_path / "saves" / "older" / "save_1.json").write_text("{}", encoding="utf-8")
    assert _changed_entries(before, _checkout_ignored_entries(tmp_path)) == [
        "saves", "saves/older", "saves/older/save_1.json"]
    kept = _checkout_ignored_entries(tmp_path)  # a checkout that already had them
    assert _changed_entries(kept, _checkout_ignored_entries(tmp_path)) == []


def test_the_runs_own_folder_is_watched_when_it_isnt_the_checkout(tmp_path: Path) -> None:
    """pytest run from tests/ saves project-less games to tests/saves (git ignores it as it does saves/): named."""
    root, run = tmp_path / "checkout", tmp_path / "checkout" / "tests"
    run.mkdir(parents=True)
    before = _watched_entries(root, run)
    (run / "saves").mkdir()
    (run / "saves" / "x.json").write_text("{}", encoding="utf-8")
    assert _changed_entries(before, _watched_entries(root, run)) == ["tests/saves", "tests/saves/x.json"]

    elsewhere = tmp_path / "elsewhere"  # a run from a folder that isn't in the checkout: named in full
    elsewhere.mkdir()
    before = _watched_entries(root, elsewhere)
    (elsewhere / "saves").mkdir()
    assert _changed_entries(before, _watched_entries(root, elsewhere)) == [(elsewhere / "saves").as_posix()]
    assert _watched_entries(root, root) == _checkout_ignored_entries(root)  # the same folder: once


def test_inherited_variables_outside_a_temp_folder_are_found(tmp_path: Path) -> None:
    safe = tmp_path / "temp"
    environ = {"MESH_REPO_ROOT": str(tmp_path / "game"), "MESH_SAVE_DIR": str(safe / "saves"),
               "MESH_USER_DIR": "", "MESH_PROJECTS_DIR": str(safe / ".." / "Mesh Projects"), "OTHER": "x"}
    assert _foreign_env_names(environ, [safe]) == ["MESH_PROJECTS_DIR", "MESH_REPO_ROOT"]


PROBE = Path(__file__).with_name("_session_env_probe.py")


def test_a_session_replaces_inherited_save_and_root_variables(tmp_path: Path) -> None:
    """TD3-T0a F1+F4, through a real pytest session of this suite's conftest (a probe test reads what it was given)."""
    import subprocess
    import sys

    foreign = PROBE.parent.parent / "not_a_real_folder_t0a"  # (named, never made: outside every temp folder)
    env = {**os.environ, "MESH_REPO_ROOT": str(foreign), "MESH_SAVE_DIR": str(foreign / "saves"),
           "MESH_USER_DIR": str(foreign / "user")}
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-o", "addopts=", "-q", "-p", "no:cacheprovider", "-p", "no:xdist",
         f"--basetemp={tmp_path / 'inner'}", str(PROBE)],
        cwd=PROBE.parent.parent, env=env, capture_output=True, text=True, timeout=300, check=False)
    assert done.returncode == 0, done.stdout + done.stderr
    for name in ("MESH_REPO_ROOT", "MESH_SAVE_DIR", "MESH_USER_DIR"):
        assert f"ignoring inherited {name}=" in done.stdout, done.stdout
    assert not foreign.exists()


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
