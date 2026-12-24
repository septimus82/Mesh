"""TD5-A1: builds, ``mesh --version``, ``mesh doctor`` and the logs name the right engine.

An exported game's manifest named the commit of the GAME's folder under "Mesh Engine". It now names the engine's own
(``engine.version_info.engine_state``), and the game's in a field of its own; what can't be known is ``unknown``."""

from __future__ import annotations

import json
import logging
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import engine.version_info as vi
from engine.tooling.export_bundle import build_bundle

REPO = Path(__file__).resolve().parents[1]
SHA = "a" * 40


def _git(folder: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false",
                           *args], cwd=folder, check=True, capture_output=True, text=True, timeout=60).stdout.strip()


def _commit(folder: Path) -> str:
    """``folder`` as a git repository of its own, everything in it committed: the commit."""
    _git(folder, "init", "-q")
    _git(folder, "add", "-A")
    _git(folder, "commit", "-qm", "one")
    return _git(folder, "rev-parse", "HEAD")


def _engine(folder: Path, *, project: str = "mesh-engine") -> Path:
    """A stand-in for the folder that holds the ``engine`` package."""
    (folder / "engine").mkdir(parents=True)
    (folder / "engine" / "version.py").write_text('ENGINE_VERSION = "1.2.3"\n', encoding="utf-8")
    (folder / "pyproject.toml").write_text(f'[project]\nname = "{project}"\n', encoding="utf-8")
    return folder


# --------------------------------------------------------------------- an exported game's manifest
@pytest.mark.integration
def test_an_exported_games_manifest_names_the_engines_commit_and_the_games(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.project_scaffold import create_project

    game = tmp_path / "game"
    bundle = game / "dist" / "bundle"  # (where ``mesh export build`` puts it: the export's own folder is no change)
    create_project(game, "Game", "blank")
    games_commit = _commit(game)
    monkeypatch.chdir(game)  # (as ``mesh export build`` is run)
    code, manifest = build_bundle(game, bundle)
    assert code == 0 and manifest is not None and manifest.provenance is not None
    made_with = json.loads((bundle / "bundle_manifest.json").read_text(encoding="utf-8"))["provenance"]
    assert made_with == manifest.provenance
    assert made_with["tool_name"] == "Mesh Engine"
    assert made_with["git_commit"] == _git(REPO, "rev-parse", "HEAD") != games_commit
    assert made_with["game_git_commit"] == games_commit and made_with["game_git_dirty"] is False
    assert isinstance(made_with["git_dirty"], bool)  # (which: the checkout's, and other tests may be writing in it)
    # the exported game says the same of itself, from its manifest: the game's own repository around it doesn't matter
    commit, changes = vi.engine_state(bundle, check_changes=False)
    assert commit == made_with["git_commit"] and changes == ("yes" if made_with["git_dirty"] else "no")


@pytest.mark.integration
def test_a_manifest_writes_unknown_for_a_wheels_engine_and_a_game_git_doesnt_hold(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Both lie in somebody's repository, whose commit names neither."""
    from engine import provenance
    from engine.tooling import export_bundle

    site_packages = _engine(tmp_path / "site-packages")
    for module in (vi, provenance):
        monkeypatch.setattr(module, "engine_root", lambda: site_packages)
    _commit(tmp_path)
    game, staging = tmp_path / "game", tmp_path / "staging"
    for folder in (game, staging):
        folder.mkdir()
    monkeypatch.setattr(export_bundle, "_validate_staged", lambda *_args: None)
    made_with = export_bundle._stage(export_bundle.ExportPlan(), game, staging, tmp_path / "out", deterministic=True).provenance
    assert made_with is not None
    assert {k: v for k, v in made_with.items() if "git" in k} == {
        "git_commit": "unknown", "git_dirty": "unknown", "game_git_commit": "unknown", "game_git_dirty": "unknown"}


@pytest.mark.integration
def test_an_exports_own_folders_are_no_change_to_the_game_and_all_else_is(tmp_path: Path) -> None:
    from engine.tooling import export_bundle

    game, out, staging = tmp_path / "game", tmp_path / "game" / "dist" / "bundle", tmp_path / "staging"
    for folder in (game, staging):
        folder.mkdir()
    (game / "config.json").write_text("{}", encoding="utf-8")
    _commit(game)
    # an export over an earlier one: that one, its two working folders and its journal
    for path in (out / "main.py", *(p / "b" / "main.py" for p in export_bundle._staging_paths(out)),
                 export_bundle._journal_path(out)):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")

    def dirty() -> object:
        made_with = export_bundle._stage(export_bundle.ExportPlan(), game, staging, out, deterministic=True).provenance
        assert made_with is not None
        return made_with["game_git_dirty"]

    assert dirty() is False
    (game / "dist" / "notes.txt").write_text("mine", encoding="utf-8")
    assert dirty() is True


# --------------------------------------------------------------------- the engine's own commit
@pytest.mark.integration
def test_the_commit_is_read_as_git_says_it_without_running_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _engine(tmp_path / "mesh")
    first = _commit(root)
    _git(root, "worktree", "add", "-q", "-b", "side", str(tmp_path / "side"))
    (tmp_path / "side" / "new.txt").write_text("x", encoding="utf-8")
    _git(tmp_path / "side", "add", "-A")
    _git(tmp_path / "side", "commit", "-qm", "two")
    second = _git(tmp_path / "side", "rev-parse", "HEAD")
    with monkeypatch.context() as patched:
        patched.setattr(subprocess, "run", lambda *_a, **_k: pytest.fail("a game's start ran a process"))
        assert vi.engine_state(root, check_changes=False) == (first, "not checked")
        assert vi.engine_state(tmp_path / "side", check_changes=False) == (second, "not checked")
    _git(root, "pack-refs", "--all")
    assert not list((root / ".git" / "refs" / "heads").iterdir())
    # (as a submodule's .git says it: relative to its own folder, not the current one)
    (tmp_path / "side" / ".git").unlink()  # (git hides it on Windows, and a hidden file can't be opened to write)
    (tmp_path / "side" / ".git").write_text("gitdir: ../mesh/.git/worktrees/side\n", encoding="utf-8")
    assert vi.engine_state(root) == (first, "no") and vi.engine_state(tmp_path / "side") == (second, "no")
    _git(root, "commit", "-q", "--allow-empty", "-m", "after pack-refs")  # (the packed entry of its branch is now old)
    packed, first = first, _git(root, "rev-parse", "HEAD")
    assert packed in (root / ".git" / "packed-refs").read_text(encoding="utf-8") and packed != first
    assert vi.engine_state(root) == (first, "no")
    _git(root, "checkout", "-q", "--detach")
    (root / "engine" / "version.py").write_text('ENGINE_VERSION = "9"\n', encoding="utf-8")
    assert vi.engine_state(root) == (first, "yes")
    # a git hook's variables point at the repository it runs in (a game's, say): the engine is still asked about itself
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "nowhere"))
    assert vi.engine_state(root) == (first, "yes")
    # no git on the PC: the commit is still known; whether anything was changed isn't
    monkeypatch.setenv("PATH", "")
    assert vi.engine_state(root) == (first, "unknown") and vi.git_state(root) == (None, None)


@pytest.mark.fast
@pytest.mark.parametrize("case", ["wheel", "in a game's repository", "copied to the top of a game's repository",
                                  "an exported game without a commit", "an exported game with a broken manifest"])
def test_an_engine_whose_commit_cant_be_known_says_unknown(tmp_path: Path, case: str) -> None:
    root = _engine(tmp_path / "engine_folder", project="their-game" if case.startswith("copied") else "mesh-engine")
    game_repository = tmp_path if case.startswith("in ") else root
    if case != "wheel":
        (game_repository / ".git").mkdir()
        (game_repository / ".git" / "HEAD").write_text(SHA + "\n", encoding="utf-8")
    if case.startswith("an exported"):
        (root / "bundle_manifest.json").write_text("[" if "broken" in case else '{"files": []}', encoding="utf-8")
    assert vi.engine_state(root) == (None, "unknown") and not vi.is_mesh_checkout(root)


@pytest.mark.integration
def test_a_folder_its_repository_doesnt_track_has_no_commit(tmp_path: Path) -> None:
    (tmp_path / "kept").mkdir()
    (tmp_path / "kept" / "config.json").write_text("{}", encoding="utf-8")
    commit = _commit(tmp_path)
    (tmp_path / "mine").mkdir()
    (tmp_path / "mine" / "config.json").write_text("{}", encoding="utf-8")
    assert vi.git_state(tmp_path / "kept") == (commit, False)  # (what lies beside it is not its change)
    assert vi.git_state(tmp_path / "mine") == (None, None) and vi.git_state(tmp_path) == (commit, True)
    from mesh_cli import verify_reuse

    assert verify_reuse.state(tmp_path)["git_commit"] == commit  # (the repository named, not the current folder's)


@pytest.mark.integration
def test_only_changes_that_can_end_up_in_a_build_are_the_engines(tmp_path: Path) -> None:
    root = _engine(tmp_path / "mesh")
    with (root / "pyproject.toml").open("a", encoding="utf-8") as handle:
        handle.write('[tool.setuptools.data-files]\n"share/mesh-engine/assets" = ["assets/door.png"]\n')
    for name in ("assets/door.png", "user_settings.json"):
        (root / name).parent.mkdir(exist_ok=True)
        (root / name).write_text("1", encoding="utf-8")
    commit = _commit(root)
    for name in ("NOTES.md", "mygame/config.json", "assets/sample.png", "user_settings.json"):
        (root / name).parent.mkdir(exist_ok=True)
        (root / name).write_text("mine", encoding="utf-8")
    assert vi.engine_state(root) == (commit, "no"), "loose notes, a game kept in the checkout, unshipped files"
    for name in ("engine/new.py", "assets/door.png"):  # (an untracked module; a data file the wheel ships)
        path = root / name
        before = path.read_bytes() if path.exists() else None
        path.write_text("changed", encoding="utf-8")
        assert vi.engine_state(root) == (commit, "yes"), name
        path.unlink() if before is None else path.write_bytes(before)
    assert vi.engine_state(root) == (commit, "no")


@pytest.mark.integration
def test_a_file_git_ignores_counts_exactly_when_an_export_would_ship_it(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import engine
    from engine.tooling import export_bundle

    root, game = _engine(tmp_path / "mesh"), tmp_path / "game"
    (root / ".gitignore").write_text((REPO / ".gitignore").read_text(encoding="utf-8"), encoding="utf-8")
    commit = _commit(root)
    (game / "packs").mkdir(parents=True)
    (game / "config.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(engine, "__file__", str(root / "engine" / "__init__.py"))  # (the engine an export copies)
    for name, ships in (("engine/build/x.py", True), ("engine/x.log", True), ("engine/__pycache__/x.cpython-313.pyc", False),
                        ("engine/__pycache__/x.nbi", False), ("engine/x.pyc", False), ("engine/.mypy_cache/x.json", False)):
        path = root / name
        path.parent.mkdir(exist_ok=True)
        path.write_text("", encoding="utf-8")
        assert _git(root, "status", "--porcelain") == "", f"git ignores {name}"
        assert (name in {f.rel_path for f in export_bundle._collect_runtime_files(game)}) is ships, name
        assert vi.engine_state(root) == (commit, "yes" if ships else "no"), name
        path.unlink()


@pytest.mark.fast
@pytest.mark.parametrize("delay, dirty, describe", [(1.0, False, "v1-2-gabc"), (3.0, None, None), (6.0, None, None),
                                                    (0.0, None, None)])  # (0: its status fails, as on a broken index)
def test_a_slow_or_failing_git_never_gives_half_an_answer_that_reads_as_clean(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, delay: float, dirty: bool | None, describe: str | None) -> None:
    from engine import provenance

    root = _engine(tmp_path / "mesh")
    (root / ".git").mkdir()
    (root / ".git" / "HEAD").write_text(SHA + "\n", encoding="utf-8")
    clock = [100.0]

    def slow(command: list[str], *, timeout: float, **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        clock[0] += min(delay, timeout)
        if delay > timeout:
            raise subprocess.TimeoutExpired(command, timeout)
        return subprocess.CompletedProcess(command, 128 if not delay and "status" in command else 0, "v1-2-gabc\n" if "describe" in command else "", "")

    for module in (vi, provenance):
        monkeypatch.setattr(module, "engine_root", lambda: root)
    monkeypatch.setattr(vi, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(subprocess, "run", slow)
    prov = provenance.get_provenance()
    assert (prov.git_commit, prov.git_dirty, prov.git_describe) == (SHA, dirty, describe)
    text = provenance.format_provenance_text(prov).splitlines()  # (what ``mesh version`` prints)
    assert (f"Git: {SHA}" if dirty is False else f"Git: {SHA} (uncommitted changes: unknown)") in text


@pytest.mark.fast
def test_a_git_that_hangs_costs_one_short_wait_in_all(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from engine import provenance
    from engine.tooling import export_bundle

    root, staging = _engine(tmp_path / "mesh"), tmp_path / "staging"
    staging.mkdir()
    (root / ".git").mkdir()
    (root / ".git" / "HEAD").write_text(SHA + "\n", encoding="utf-8")
    clock = [100.0]

    def hangs(command: list[str], *, timeout: float, **_kwargs: Any) -> None:
        clock[0] += timeout
        raise subprocess.TimeoutExpired(command, timeout)

    for module in (vi, provenance):
        monkeypatch.setattr(module, "engine_root", lambda: root)
    monkeypatch.setattr(vi, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(subprocess, "run", hangs)
    # an export asks about the engine, then the game
    export = export_bundle._stage(export_bundle.ExportPlan(), tmp_path, staging, tmp_path / "out", deterministic=True)
    assert export.provenance is not None
    assert {k: v for k, v in export.provenance.items() if "git" in k} == {
        "git_commit": SHA, "git_dirty": "unknown", "game_git_commit": "unknown", "game_git_dirty": "unknown"}
    assert clock[0] - 100 == vi.GIT_SECONDS <= 5
    provenance.get_provenance()  # (a new question: a limit of its own)
    assert clock[0] - 100 == 2 * vi.GIT_SECONDS
    assert vi.engine_state(root) == (SHA, "unknown") and clock[0] - 100 == 3 * vi.GIT_SECONDS


# --------------------------------------------------------------------- the line, and who shows it
FACTS = {"version": "1.2.3", "commit": SHA, "uncommitted_changes": "no", "python": "3.13.3", "arcade": "3.3.3",
         "pyglet": "2.1.11", "system": "Linux 6"}


@pytest.mark.fast
def test_the_line_says_each_thing_and_nothing_personal() -> None:
    assert vi.about_line(FACTS) == ("Mesh Engine 1.2.3, commit aaaaaaaaaaaa (uncommitted changes: no), Python 3.13.3, "
                                    "arcade 3.3.3, pyglet 2.1.11, Linux 6")
    assert "commit unknown, Python" in vi.about_line({**FACTS, "commit": "unknown", "uncommitted_changes": "unknown"})
    facts = vi.about()
    assert facts.keys() == FACTS.keys() and all(facts.values()) and facts["arcade"][0].isdigit()
    line = vi.about_line(facts)
    assert "/" not in line and "\\" not in line and Path.home().name not in line.split()


@pytest.mark.fast
def test_mesh_version_and_doctor_show_it(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    import mesh_cli
    from engine.tooling import doctor_command
    from engine.tooling.tool_result import ToolResult
    from mesh_cli.legacy import dispatch

    for module in (dispatch, doctor_command):
        monkeypatch.setattr(module, "about", lambda: FACTS)
    monkeypatch.setattr(doctor_command.DoctorRunner, "run_result",
                        lambda self, world: ToolResult.from_issues([], suggestions=[], meta={"target": world, "runs": []}))
    line = vi.about_line(FACTS)
    assert mesh_cli.main(["--version"]) == 0 and capsys.readouterr().out == line + "\n"
    assert mesh_cli.main(["doctor", "--world", "w.json"]) == 0
    assert capsys.readouterr().out.splitlines()[:2] == [f"[DOCTOR] {line}",
                                                        "[DOCTOR] Summary: errors=0 warnings=0 checks=0"]
    for explain in ([], ["--explain"]):
        assert mesh_cli.main(["doctor", "--world", "w.json", "--json", *explain]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["engine"] == FACTS and payload["version"] == 1, "added; the rest as it was"


@pytest.fixture
def fresh_log(monkeypatch: pytest.MonkeyPatch) -> None:
    """A new process's log (the line is written once a process), and no process started for it."""
    from engine.log_utils import reset_log_once_state

    reset_log_once_state()
    monkeypatch.setattr(vi, "run_git", lambda *_args: pytest.fail("a game's start ran git"))


@pytest.mark.fast
def test_a_game_without_a_console_starts_its_log_with_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                         fresh_log: None) -> None:
    import engine.startup_errors as se

    monkeypatch.setenv("MESH_USER_DIR", str(tmp_path))
    monkeypatch.setattr(se, "no_console", lambda: True)
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "game" / "main.py")])
    for name in ("excepthook", "stdout", "stderr"):
        monkeypatch.setattr(sys, name, getattr(sys, name))
    se.install_no_console_reporting()
    log = tmp_path / "logs" / "game-game.log"
    first = log.read_text(encoding="utf-8")
    vi.log_about()  # (its window's: the line is there once)
    sys.stderr.close()
    assert first == f"INFO:engine.version_info:[Mesh] {vi.about_line(vi.about(check_changes=False))}\n"
    assert log.read_text(encoding="utf-8") == first


@pytest.mark.fast
def test_a_driver_that_fails_to_say_what_it_is_stops_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    from pyglet.gl import GLException

    def fails() -> str:
        raise GLException("lost")

    info = SimpleNamespace(get_vendor=lambda: "ACME", get_renderer=fails, get_version_string=lambda: "3.3")
    vi.log_graphics(SimpleNamespace(get_info=lambda: info))
    assert "[Mesh] Graphics: unknown, unknown, OpenGL unknown" in capsys.readouterr().err


@pytest.mark.fast
def test_studios_log_has_it_even_when_no_window_opens(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                                      fresh_log: None) -> None:
    from engine.game_launch import launch_editor

    assert launch_editor(project_root=tmp_path) == 1  # (not a project)
    assert vi.about_line(vi.about(check_changes=False)) in capsys.readouterr().err


@pytest.mark.fast
def test_a_windows_log_starts_with_it_and_adds_its_graphics_driver(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fresh_log: None) -> None:
    from engine import game_launch
    from tests import _headless_editor

    monkeypatch.setattr(game_launch, "log_about", lambda: None)  # (as a game's main.py: the window's own is the first)

    info = SimpleNamespace(get_vendor=lambda: "ACME", get_renderer=lambda: "Card 9", get_version_string=lambda: "3.3 drv 1")
    monkeypatch.setattr(_headless_editor._DummyWindow, "context", SimpleNamespace(get_info=lambda: info), raising=False)
    written: list[str] = []

    def emit(self: Any, record: logging.LogRecord) -> None:
        written.append(record.getMessage())

    monkeypatch.setattr("engine.log_utils._DynamicStderrHandler.emit", emit)
    launch = _headless_editor.launch_editor

    def launch_editor(**kwargs: Any) -> int:
        written.clear()  # (what making the test's project logged)
        return launch(**kwargs)

    monkeypatch.setattr(_headless_editor, "launch_editor", launch_editor)
    with _headless_editor.headless_editor(tmp_path, monkeypatch):
        pass
    assert written[0] == f"[Mesh] {vi.about_line(vi.about(check_changes=False))}"
    assert written[1] == "[Mesh] Graphics: ACME, Card 9, OpenGL 3.3 drv 1"
    assert sum(line.startswith("[Mesh] Mesh Engine") for line in written) == 1
