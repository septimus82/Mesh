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
