"""#910 (TD2-S13): the project chosen is the project used: its config, content and saves, wherever Mesh started.

One rule (engine/repo_root.py): a selection (``MESH_REPO_ROOT``: the project browser, a recent project, a pinned
launch, the CLI's env) is honoured as given when it is a project, a ``config.json`` or a ``packs/`` folder; one that
isn't is an error, never a walk up to the project around it. Here the current folder is always another project, P,
with its own config, world and saves (as when Mesh starts in one project and the creator picks another).
The older-save fallback and the save rules one at a time: tests/test_project_root_resolver.py, test_save_storage.py.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from engine import repo_root
from tests._save_store_worker import ROOM, Window
from tests._typing import as_any

pytestmark = pytest.mark.integration  # (folders in tmp_path; no window)


def _write(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


@pytest.fixture()
def launch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """P, the project Mesh started in (the current folder): its own title, world and a save."""
    p = tmp_path / "launch_p"
    _write(p / "config.json", {"title": "Game P", "start_scene": "scenes/p.json", "world_file": "worlds/p.json"})
    _write(p / "worlds" / "p.json", {"id": "world_p", "start_scene": "p", "scenes": {"p": "scenes/p.json"}})
    _write(p / "scenes" / "p.json", {"name": "P", "schema_version": 1, "version": 1, "layers": [], "entities": []})
    _slot(p / "saves" / "p_slot.json", gold=99)
    monkeypatch.chdir(p)
    monkeypatch.delenv("MESH_REPO_ROOT", raising=False)
    monkeypatch.delenv("MESH_SAVE_DIR", raising=False)
    monkeypatch.setenv("MESH_PROJECTS_PATH", str(tmp_path / "recent_projects.json"))
    repo_root.clear_launched_project_root()
    return p.resolve()


def _chosen(tmp_path: Path, kind: str) -> Path:
    """Q, the project chosen: a ``config.json`` one, or one with only ``packs/`` (the engine defaults, based in Q)."""
    q = tmp_path / f"chosen_{kind}"
    (q / "packs" / "core").mkdir(parents=True)
    if kind == "config":
        _write(q / "config.json", {"title": "Game Q"})
    return q.resolve()


def _files(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def _game(config: Any) -> Window:
    """A headless window (the real game state; the room is ROOM) whose saves are where its project keeps them."""
    from engine.save_manager import SaveManager

    window = Window(Path(config._config_base_dir) / "saves")
    window.engine_config = config
    window.editor_controller = SimpleNamespace(active=False)
    window.world_controller = None
    window.save_manager = SaveManager(as_any(window))  # (relocated: storage.resolve of its project)
    return window


def _menu(window: Window) -> Any:
    from engine.ui_overlays.main_menu_overlay import MainMenuOverlay

    return MainMenuOverlay(as_any(window))


@pytest.fixture()
def started_in_p(launch: Path) -> Window:
    from engine.config import load_config
    from engine.paths import pin_config, reset_path_caches

    reset_path_caches()
    config = load_config(str(launch / "config.json"))
    pin_config(config)
    return _game(config)


# ----------------------------------------------------------------------------------------------- the resolver
@pytest.mark.fast
def test_a_packs_only_selection_is_honoured_not_the_project_around_the_current_folder(launch: Path, tmp_path: Path,
                                                                                    monkeypatch: pytest.MonkeyPatch
                                                                                    ) -> None:
    from engine.config import load_config

    q = _chosen(tmp_path, "packs")
    monkeypatch.setenv("MESH_REPO_ROOT", str(q))
    assert repo_root.find_repo_root() == q and repo_root.get_repo_root() == q
    assert repo_root.get_repo_root(start=Path.cwd(), strict=True) == q
    config = load_config()
    assert Path(config._config_base_dir).resolve() == q
    assert (config.title, config.start_scene, config.world_file) == ("Mesh Engine - Demo", "scenes/cellar.json",
                                                                     "worlds/main_world.json"), "plain defaults"


@pytest.mark.fast
def test_a_selection_that_is_no_project_is_an_error_never_the_project_above(launch: Path, tmp_path: Path,
                                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.config import load_config

    inside = launch / "not_a_project"  # (a folder inside P: the walk up from it is P)
    inside.mkdir()
    monkeypatch.setenv("MESH_REPO_ROOT", str(inside))
    with pytest.raises(ValueError, match="is not a Mesh project"):
        repo_root.get_repo_root(strict=True)
    assert repo_root.find_repo_root() == inside.resolve() and repo_root.get_repo_root() == inside.resolve()
    assert Path(load_config()._config_base_dir).resolve() == inside.resolve(), "P's config.json was loaded"
    gone = tmp_path / "deleted_project"
    monkeypatch.setenv("MESH_REPO_ROOT", str(gone))
    with pytest.raises(ValueError, match="is not a directory"):
        repo_root.get_repo_root(strict=True)
    assert repo_root.find_repo_root() == gone.absolute() and repo_root.find_repo_root() != launch


@pytest.mark.fast
def test_with_no_selection_the_project_is_the_current_folder_s(launch: Path, tmp_path: Path,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    q = _chosen(tmp_path, "packs")
    (q / "scenes").mkdir()
    monkeypatch.chdir(q / "scenes")
    assert repo_root.find_repo_root() == q and repo_root.get_repo_root() == q, "a packs/-only project is one too"
    monkeypatch.chdir(launch)
    assert repo_root.find_repo_root() == launch and repo_root.get_repo_root() == launch
    nowhere = tmp_path / "nowhere"
    nowhere.mkdir()
    monkeypatch.chdir(nowhere)
    assert repo_root.find_repo_root() is None
    mesh = repo_root._walk_up_for_markers(Path(repo_root.__file__).resolve().parent)
    assert repo_root.get_repo_root() == (mesh or nowhere.resolve()), "in no project: Mesh's own folder, as before"


@pytest.mark.fast
def test_the_project_browser_and_the_resolver_agree_on_what_a_project_is(tmp_path: Path) -> None:
    from engine.projects import is_valid_project_root

    cases = {"config": _chosen(tmp_path, "config"), "packs": _chosen(tmp_path, "packs"), "empty": tmp_path / "e",
             "missing": tmp_path / "missing"}
    (tmp_path / "e").mkdir()
    (tmp_path / "e" / "packs").write_text("a file, not a folder", encoding="utf-8")
    got = {name: (is_valid_project_root(path), repo_root.is_project_root(path)) for name, path in cases.items()}
    assert got == {"config": (True, True), "packs": (True, True), "empty": (False, False), "missing": (False, False)}


# ----------------------------------------------------------------------------------------------- the main menu
@pytest.mark.parametrize("kind", ["config", "packs"])
def test_switching_saves_continues_and_restarts_in_the_chosen_project(started_in_p: Window, launch: Path,
                                                                     tmp_path: Path, kind: str) -> None:
    """Project switch, a manual save, Continue, and a later start (a fresh game choosing it from the recents)."""
    from engine.config import load_config
    from engine.paths import pin_config, reset_path_caches
    from engine.projects import get_recent_projects

    q = _chosen(tmp_path, kind)
    p_before = _files(launch)
    window = started_in_p
    assert window.save_manager.save_dir == launch / "saves"
    assert _menu(window)._apply_project_root(str(q)) is True
    config = window.engine_config
    assert Path(config._config_base_dir).resolve() == q
    assert config.title == ("Game Q" if kind == "config" else "Mesh Engine - Demo")
    assert window.world_controller is None, "P's world was loaded"
    assert window.save_manager.save_dir == q / "saves" and window.save_manager.legacy_dir is None
    window.scene_controller.current_scene_path = ROOM
    window.switch_room_pending = False  # (the switch waits for Q's room: here it has loaded)
    window.game_state_controller.state.counters["gold"] = 7
    assert window.save_manager.save_game("manual") is True
    assert (q / "saves" / "manual.json").is_file()
    assert window.save_manager.continue_save() == "manual", "Continue offers P's save"
    assert _files(launch) == p_before, "something was written to, or moved in, the launch folder's project"
    assert str(q) in get_recent_projects()

    # A later start: Mesh in P again, a fresh game; Q chosen from the recent projects.
    os.environ.pop("MESH_REPO_ROOT", None)
    repo_root.clear_launched_project_root()
    reset_path_caches()
    restarted = load_config(str(launch / "config.json"))
    pin_config(restarted)
    again = _game(restarted)
    menu = _menu(again)
    rows = menu._project_items()
    menu._project_index = next(i for i, row in enumerate(rows) if row["root"] == str(q))
    menu.state = "project_browser"
    menu._activate_project_selection()
    assert menu.state == "main" and again.save_manager.save_dir == q / "saves"
    assert again.save_manager.list_saves() == ["manual"] and again.save_manager.continue_save() == "manual"
    assert _files(launch) == p_before


@pytest.mark.parametrize("project", ["the open one", "another"])
@pytest.mark.parametrize("started_with", ["mesh play", "main.py"])
def test_mesh_play_keeps_its_console_in_the_chosen_project(started_in_p: Window, launch: Path, tmp_path: Path,
                                                           started_with: str, project: str) -> None:
    """After "Use current repo" the console and debug mode were gone: the project's config came without the mark
    `mesh play` sets. A game as players start it gets none by switching."""
    from engine.action_runtime.registry import dev_tools_allowed
    from engine.projects import switch_project

    if started_with == "mesh play":
        setattr(started_in_p.engine_config, "_mesh_launch_mode", "play")
    assert switch_project(as_any(started_in_p), launch if project == "the open one" else _chosen(tmp_path, "config")).ok
    assert dev_tools_allowed(as_any(started_in_p)) == (started_with == "mesh play")


def test_a_stale_recent_project_is_refused_kept_and_named(started_in_p: Window, launch: Path, tmp_path: Path) -> None:
    from engine.projects import add_recent_project, get_recent_projects

    q = _chosen(tmp_path, "config")
    add_recent_project(str(q))
    (q / "config.json").unlink()
    (q / "packs" / "core").rmdir()
    (q / "packs").rmdir()  # (Q is a folder, no project any more)
    window = started_in_p
    menu = _menu(window)
    menu.state = "project_browser"
    rows = menu._project_items()
    menu._project_index = next(i for i, row in enumerate(rows) if row["root"] == str(q))
    assert rows[menu._project_index]["label"].endswith("(not a project any more)")
    before = (os.environ.get("MESH_REPO_ROOT"), window.engine_config, window.save_manager.save_dir)
    menu._activate_project_selection()
    assert menu.state == "project_browser", "the stale project was opened"
    assert any(line.startswith("Error: ") and str(q) in line and "isn't a Mesh project" in line
               for line in menu.get_lines())
    assert (os.environ.get("MESH_REPO_ROOT"), window.engine_config, window.save_manager.save_dir) == before
    assert str(q) in get_recent_projects(), "a stale recent stays listed"
    assert not (q / "saves").exists()


def test_a_missing_folder_is_refused_by_open_existing(started_in_p: Window, tmp_path: Path) -> None:
    window = started_in_p
    menu = _menu(window)
    menu.state = "open_project_path"
    menu._open_path = str(tmp_path / "no_such_project")
    menu._attempt_open_project()
    assert "Invalid project directory" in menu._open_error
    assert os.environ.get("MESH_REPO_ROOT") is None and window.save_manager.save_dir == Path(
        window.engine_config._config_base_dir).resolve() / "saves"
    assert not (tmp_path / "no_such_project").exists()


def test_an_unreadable_config_is_refused_before_anything_changes(started_in_p: Window, launch: Path,
                                                                 tmp_path: Path) -> None:
    q = _chosen(tmp_path, "config")
    (q / "config.json").write_text("{ not json", encoding="utf-8")
    window = started_in_p
    before = (os.environ.get("MESH_REPO_ROOT"), window.engine_config, window.save_manager.save_dir)
    menu = _menu(window)
    assert menu._apply_project_root(str(q)) is False
    assert "config.json can't be read" in menu._project_error and str(q) in menu._project_error
    assert (os.environ.get("MESH_REPO_ROOT"), window.engine_config, window.save_manager.save_dir) == before
    assert window.save_manager.save_dir == launch / "saves"


def test_a_saves_folder_that_can_t_be_written_fails_the_save_and_writes_nowhere_else(started_in_p: Window,
                                                                                    launch: Path,
                                                                                    tmp_path: Path) -> None:
    """(A file where the saves folder goes: Windows ignores a folder's read-only flag.)"""
    q = _chosen(tmp_path, "packs")
    (q / "saves").write_text("not a folder", encoding="utf-8")
    p_before = _files(launch)
    window = started_in_p
    assert _menu(window)._apply_project_root(str(q)) is True
    assert window.save_manager.save_dir == q / "saves"
    window.scene_controller.current_scene_path = ROOM
    window.switch_room_pending = False
    assert window.save_manager.save_game("manual") is False
    assert (q / "saves").read_text(encoding="utf-8") == "not a folder"
    assert _files(launch) == p_before and not (tmp_path / "saves").exists()


# ----------------------------------------------------------------------------------------------- editing
def test_studio_owns_a_packs_only_projects_files(tmp_path: Path) -> None:
    """Studio's lock on a packs/-only project covers its files (its save path): ownership stays config.json-only."""
    from engine.editor import project_ownership as po

    q = _chosen(tmp_path, "packs")
    with po.acquire(q, po.STUDIO) as held:
        assert held.owns(q / "scenes" / "room.json") and held.owns(q / "packs" / "core" / "x.json")


def test_mesh_edit_refuses_a_packs_only_project_naming_it(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from engine.game_launch import launch_editor

    q = _chosen(tmp_path, "packs")
    assert launch_editor(project_root=q) == 1
    assert f"no config.json in project root: {q}" in capsys.readouterr().out


# ----------------------------------------------------------------------------------------------- mesh saves import
def _slot(path: Path, gold: int) -> None:
    from engine.save_runtime import payloads

    window = Window(path.parent)
    window.game_state_controller.state.counters["gold"] = gold
    snapshot, _hash = payloads.build_slot_payload(as_any(window), path.stem, compact=False, timestamp="2026-12-13T10:00")
    _write(path, snapshot)


def _digests(folder: Path) -> dict[str, tuple[str, int]]:
    return {p.name: (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns) for p in sorted(folder.iterdir())}


@pytest.fixture()
def misplaced(launch: Path, tmp_path: Path) -> tuple[Path, Path]:
    """Q (packs/-only) with a save of its own, and the saves Q's game put in P's folder before #910 (beside P's)."""
    q = _chosen(tmp_path, "packs")
    _slot(q / "saves" / "slot1.json", gold=1)
    lost = launch / "saves"
    _slot(lost / "slot1.json", gold=11)  # (the name Q has: the next free one)
    _slot(lost / "slot1_2.json", gold=12)  # (and the next one after it too)
    _slot(lost / "quicksave.json", gold=13)
    (lost / "broken.json").write_text("{ not json", encoding="utf-8")
    (lost / "quicksave.json.diagnostics.json").write_text("{}", encoding="utf-8")
    (lost / "quick.json").write_text("{ an older quick save, damaged", encoding="utf-8")
    return q, lost


def test_import_copies_saves_never_over_one_and_keeps_the_originals(misplaced: tuple[Path, Path],
                                                                    capsys: pytest.CaptureFixture[str]) -> None:
    from mesh_cli.saves import import_saves

    q, lost = misplaced
    originals, q_own = _digests(lost), (q / "saves" / "slot1.json").read_bytes()
    assert import_saves(lost, q) == 0
    out = [line for line in capsys.readouterr().out.splitlines() if not line.startswith("[Mesh][Config]")]  # (Q has none)
    assert _digests(lost) == originals, "an original was changed"
    assert (q / "saves" / "slot1.json").read_bytes() == q_own, "Q's own save was overwritten"
    copied = {p.name: p.read_bytes() for p in (q / "saves").iterdir()}
    assert set(copied) == {"slot1.json", "slot1_2.json", "slot1_2_2.json", "quicksave.json", "p_slot.json"}
    assert copied["slot1_2.json"] == (lost / "slot1.json").read_bytes()
    assert copied["slot1_2_2.json"] == (lost / "slot1_2.json").read_bytes(), "slot1_2 was taken by then"
    assert (q / "saves" / "slot1_2.json").stat().st_mtime_ns == (lost / "slot1.json").stat().st_mtime_ns
    assert len(out) == len(originals), out  # (one line per file)
    assert {line.split(":")[0] for line in out if line.startswith("skipped ")} == {
        "skipped broken.json", "skipped quicksave.json.diagnostics.json", "skipped quick.json"}
    assert f"imported slot1.json -> {q / 'saves' / 'slot1_2.json'}" in out
    window = _game(SimpleNamespace(_config_base_dir=str(q), game_id=None, title="", start_scene="", world_file=None))
    assert window.save_manager.list_saves() == ["p_slot", "quicksave", "slot1", "slot1_2", "slot1_2_2"]
    assert window.save_manager.load_game("slot1_2") and window.game_state_controller.state.counters["gold"] == 11


def test_import_is_refused_while_studio_has_the_project_and_for_no_project(misplaced: tuple[Path, Path],
                                                                         tmp_path: Path,
                                                                         capsys: pytest.CaptureFixture[str]) -> None:
    from engine.editor import project_ownership as po
    from mesh_cli.saves import handle, import_saves

    q, lost = misplaced
    with po.acquire(q, po.STUDIO):
        before = _files(q)
        assert import_saves(lost, q) == 1
        assert _files(q) == before
    assert "Mesh Studio has this project open" in capsys.readouterr().out
    nowhere = tmp_path / "nowhere"
    nowhere.mkdir()
    args = SimpleNamespace(saves_command="import", folder=str(lost), project=str(nowhere))
    assert handle(as_any(args)) == 1
    assert "is not a Mesh project (no config.json or packs/)" in capsys.readouterr().out
    assert not (nowhere / "saves").exists()


# ----------------------------------------------------------------------------------------------- #913 review round 1
@pytest.mark.parametrize("broken", ["invalid json", "a folder"])
def test_open_existing_shows_the_refusal_and_stays_in_p(started_in_p: Window, launch: Path, tmp_path: Path,
                                                        broken: str) -> None:
    """F1: the refusal is shown where the creator is looking, and nothing of P changes (Continue: still P's)."""
    q = _chosen(tmp_path, "packs")
    if broken == "invalid json":
        (q / "config.json").write_text("{ not json", encoding="utf-8")
    else:
        (q / "config.json").mkdir()
    window = started_in_p
    before = (os.environ.get("MESH_REPO_ROOT"), window.engine_config, window.save_manager.save_dir)
    menu = _menu(window)
    menu.state, menu._open_path = "open_project_path", str(q)
    menu._attempt_open_project()
    assert menu.state == "open_project_path", "the creator was sent on, to P's menu"
    assert "config.json can't be read" in menu._open_error and str(q) in menu._open_error
    assert any(line.startswith("Error: ") and "config.json can't be read" in line for line in menu.get_lines())
    assert (os.environ.get("MESH_REPO_ROOT"), window.engine_config, window.save_manager.save_dir) == before
    assert window.save_manager.save_dir == launch / "saves"


def test_create_project_shows_the_refusal_and_starts_no_game(started_in_p: Window, launch: Path, tmp_path: Path,
                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    """F1: a new project that can't be opened (here its template wrote a config.json that doesn't read) is named on
    the create screen; no new game starts, in P or anywhere."""
    import engine.project_scaffold as scaffold

    def broken_template(path: Path, _name: str, **_kw: Any) -> Path:
        (path / "packs").mkdir(parents=True)
        (path / "config.json").write_text("{ not json", encoding="utf-8")
        return path

    monkeypatch.setattr(scaffold, "create_project", broken_template)
    window = started_in_p
    before = (os.environ.get("MESH_REPO_ROOT"), window.engine_config, window.save_manager.save_dir)
    menu = _menu(window)
    menu.state, menu._create_name, menu._create_path = "create_project_name", "Q", str(tmp_path / "new_q")
    menu._attempt_create_project()
    assert "config.json can't be read" in menu._create_error and str(tmp_path / "new_q") in menu._create_error
    assert window.scene_changes == [], "a new game started"
    assert (os.environ.get("MESH_REPO_ROOT"), window.engine_config, window.save_manager.save_dir) == before


def test_a_packs_only_launch_folder_s_saves_are_never_offered(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """F2: Mesh started in P, a packs/-only project with its own save: Q's Load list and Continue are Q's alone."""
    from engine.config import load_config
    from engine.paths import pin_config, reset_path_caches

    p = tmp_path / "launch_packs_p"
    (p / "packs" / "core").mkdir(parents=True)
    _slot(p / "saves" / "p_slot.json", gold=5)
    monkeypatch.chdir(p)
    monkeypatch.delenv("MESH_REPO_ROOT", raising=False)
    monkeypatch.delenv("MESH_SAVE_DIR", raising=False)
    monkeypatch.setenv("MESH_PROJECTS_PATH", str(tmp_path / "recent_projects.json"))
    repo_root.clear_launched_project_root()
    reset_path_caches()
    config = load_config(str(p.resolve() / "config.json"))
    pin_config(config)
    window = _game(config)
    q = _chosen(tmp_path, "config")
    assert _menu(window)._apply_project_root(str(q)) is True
    assert window.save_manager.save_dir == q / "saves" and window.save_manager.legacy_dir is None
    assert window.save_manager.list_saves() == [] and window.save_manager.continue_save() is None


def test_a_bad_selection_is_warned_once_per_value(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import logging

    class _Seen(logging.Handler):  # (the engine's loggers don't propagate to pytest's caplog)
        def emit(self, record: logging.LogRecord) -> None:
            warned.append(record.getMessage())

    first, second = tmp_path / "not_a_project", tmp_path / "nor_this"
    first.mkdir(), second.mkdir()
    warned: list[str] = []
    seen, logger = _Seen(level=logging.WARNING), logging.getLogger("engine.repo_root")
    logger.addHandler(seen)
    try:
        for folder in (first, first, first, second, second):  # (the project browser asks every frame)
            monkeypatch.setenv("MESH_REPO_ROOT", str(folder))
            repo_root.get_repo_root()
            repo_root.find_repo_root()
    finally:
        logger.removeHandler(seen)
    assert len(warned) == 2 and first.as_posix() in warned[0] and second.as_posix() in warned[1], warned


def test_import_into_a_project_whose_config_doesn_t_read_writes_nothing(misplaced: tuple[Path, Path],
                                                                        capsys: pytest.CaptureFixture[str]) -> None:
    from mesh_cli.saves import handle

    q, lost = misplaced
    (q / "config.json").write_text("{ not json", encoding="utf-8")
    before, originals = _files(q), _digests(lost)
    assert handle(as_any(SimpleNamespace(saves_command="import", folder=str(lost), project=str(q)))) == 1
    out = capsys.readouterr().out
    assert "Nothing imported" in out and "config.json can't be read" in out and "Traceback" not in out
    assert _files(q) == before and _digests(lost) == originals


def test_a_second_import_copies_nothing(misplaced: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    from mesh_cli.saves import import_saves

    q, lost = misplaced
    assert import_saves(lost, q) == 0
    after_first = _files(q)
    capsys.readouterr()
    assert import_saves(lost, q) == 0
    out = capsys.readouterr().out.splitlines()
    assert _files(q) == after_first, "the second run copied again"
    assert not [line for line in out if line.startswith("imported ")], out
    again = [line for line in out if "already imported" in line]
    assert {line.split(":")[0] for line in again} == {
        "skipped slot1.json", "skipped slot1_2.json", "skipped quicksave.json", "skipped p_slot.json"}, out


def test_a_name_taken_between_the_check_and_the_copy_is_never_written_over(misplaced: tuple[Path, Path],
                                                                         monkeypatch: pytest.MonkeyPatch,
                                                                         capsys: pytest.CaptureFixture[str]) -> None:
    import mesh_cli.saves as saves

    q, lost = misplaced
    chosen = saves._free_name

    def and_then_another_writer(stem: str, taken: set[str], *, keep: bool) -> str | None:
        name = chosen(stem, taken, keep=keep)
        if name is not None:  # (the game, or another tool, saves under that name just now)
            (q / "saves" / f"{name}.json").write_bytes(b"another writer's save")
        return name

    monkeypatch.setattr(saves, "_free_name", and_then_another_writer)
    assert saves.import_saves(lost, q) == 1
    out = capsys.readouterr().out.splitlines()
    raced = sorted(p.name for p in (q / "saves").iterdir() if p.read_bytes() == b"another writer's save")
    assert raced == ["p_slot.json", "quicksave.json", "slot1_2.json"], raced  # (slot1_2 raced twice)
    assert len([line for line in out if line.startswith("failed ")]) == 4 and not any(
        line.startswith("imported ") for line in out), out


def test_an_older_save_keeps_its_name_or_is_skipped(launch: Path, tmp_path: Path,
                                                    capsys: pytest.CaptureFixture[str]) -> None:
    """An older ``save_1`` is found by its name: imported as ``save_1`` when the project has none, else skipped,
    never renamed (``save_1_2`` would be a slot that doesn't load) and never over the project's own."""
    from engine.savegame import SaveGameV1, save_savegame
    from mesh_cli.saves import import_saves

    q = _chosen(tmp_path, "packs")
    first, second = tmp_path / "lost_a", tmp_path / "lost_b"
    save_savegame(first / "save_1.json", SaveGameV1(scene_path=ROOM, player_x=1.0, player_y=2.0, flags={"a": True}))
    save_savegame(second / "save_1.json", SaveGameV1(scene_path=ROOM, player_x=3.0, player_y=4.0, flags={"b": True}))
    assert import_saves(first, q) == 0
    assert (q / "saves" / "save_1.json").read_bytes() == (first / "save_1.json").read_bytes()
    capsys.readouterr()
    assert import_saves(second, q) == 0
    out = capsys.readouterr().out
    assert "skipped save_1.json: the project already has its own save_1.json" in out
    assert sorted(p.name for p in (q / "saves").iterdir()) == ["save_1.json"]
    assert (q / "saves" / "save_1.json").read_bytes() == (first / "save_1.json").read_bytes()


def test_saves_beside_a_packs_only_child_project_are_never_offered(launch: Path, tmp_path: Path,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    """S13b (R5): the current folder is no project but holds a packs/-only project X, whose game run from here saved
    here. Those saves are X's as much as anyone's: never offered to Q (the same as a config.json child, #675)."""
    from engine.save_runtime.storage import cwd_legacy_saves

    here = tmp_path / "parent_of_x"
    _slot(here / "saves" / "slot1.json", gold=7)  # (X's game, run from here, saved here)
    monkeypatch.chdir(here)
    q = _chosen(tmp_path, "config")
    assert cwd_legacy_saves(q) == (here / "saves").resolve(), "with no project in it, the folder's saves are offered"
    (here / "x" / "packs" / "core").mkdir(parents=True)
    assert cwd_legacy_saves(q) is None
    window = _game(SimpleNamespace(_config_base_dir=str(q), game_id=None, title="", start_scene="", world_file=None))
    assert window.save_manager.legacy_dir is None and window.save_manager.list_saves() == []


def test_the_same_save_twice_in_one_import_is_copied_once(misplaced: tuple[Path, Path], tmp_path: Path,
                                                          capsys: pytest.CaptureFixture[str]) -> None:
    """S13b (R9): two files of one run with the same bytes (a save and its copy under another name): one copy."""
    from mesh_cli.saves import import_saves

    q, _lost = misplaced
    twins = tmp_path / "twins"
    _slot(twins / "a_slot.json", gold=21)
    (twins / "b_slot.json").write_bytes((twins / "a_slot.json").read_bytes())
    before = _files(q / "saves")
    assert import_saves(twins, q) == 0
    out = [line for line in capsys.readouterr().out.splitlines() if not line.startswith("[Mesh][Config]")]
    assert sorted(set(_files(q / "saves")) - set(before)) == ["a_slot.json"], out
    assert "skipped b_slot.json: already imported (the project's a_slot.json is the same file)" in out, out


@pytest.fixture()
def with_content_root(tmp_path: Path) -> Path:
    """P (config.json) listing ``content`` (a packs/ folder) as its content root, and an unlisted packs/ folder."""
    p = tmp_path / "p_content"
    _write(p / "config.json", {"title": "P", "content_roots": ["content"]})
    (p / "content" / "packs" / "core" / "scenes").mkdir(parents=True)
    (p / "other" / "packs" / "core").mkdir(parents=True)
    return p.resolve()


@pytest.mark.fast
def test_with_no_selection_a_listed_content_root_is_its_projects(with_content_root: Path,
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    """#916 review P3: one rule for every resolver. From inside P's content root: P; an unlisted packs/ folder inside
    P is still a project of its own."""
    p = with_content_root
    monkeypatch.delenv("MESH_REPO_ROOT", raising=False)
    monkeypatch.chdir(p / "content" / "packs" / "core" / "scenes")
    assert repo_root.get_repo_root() == p and repo_root.find_repo_root() == p
    assert repo_root.project_of(p / "content" / "packs" / "core" / "scenes" / "a.json") == p
    assert repo_root.project_of(p / "other" / "packs") == p / "other"
    monkeypatch.chdir(p / "other")
    assert repo_root.get_repo_root() == p / "other"


@pytest.mark.fast
def test_a_selected_content_root_is_honoured_as_given(with_content_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    content = with_content_root / "content"
    monkeypatch.setenv("MESH_REPO_ROOT", str(content))
    monkeypatch.chdir(with_content_root)
    assert repo_root.get_repo_root() == content and repo_root.find_repo_root() == content


def test_the_menu_opens_a_content_root_as_given(started_in_p: Window, with_content_root: Path) -> None:
    content = with_content_root / "content"
    assert _menu(started_in_p)._apply_project_root(str(content)) is True
    assert started_in_p.save_manager.save_dir == content / "saves"
