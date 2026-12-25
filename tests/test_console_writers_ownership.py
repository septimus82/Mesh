"""The game's console and debug saves write a project as its one owner (TD3-T1c, #917, owner decisions D1/D2).

``scene save``, ``saveconfig``, ``bind`` / ``unbind`` and the debug-mode room and capture persists used to write creator
files with no lock at all. Each now takes the lock of the project it writes (``project_ownership.writing``): the
window's own hold when it has one (never a second lock), else the project's lock for that write. The real locks are used
throughout; a second process plays the Studio that holds the project. The cross-process matrix
(``tests/test_ownership_matrix.py``) holds which lock each takes from every folder of every project layout.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import types
from collections.abc import Iterator
from pathlib import Path

import pytest

from engine import project_ownership as po
from engine.config import EngineConfig
from engine.console_runtime.handlers_config import handle_saveconfig, handle_unbind
from engine.console_runtime.handlers_scene import handle_save_scene
from engine.input import InputManager
from engine.tooling_runtime.entity_persist import persist_scene_payload
from tests.test_studio_project_ownership import REPO

pytestmark = pytest.mark.integration  # (OS locks, a second process)

HOLDER = ("import sys, time; sys.path.insert(0, sys.argv[1]); from engine import project_ownership as o; "
          "h = o.acquire(sys.argv[2], o.STUDIO); print('held', flush=True); time.sleep(120)")
SCENE = {"name": "probe", "entities": []}


def _project(base: Path, name: str = "game") -> Path:
    root = base / name
    (root / "scenes").mkdir(parents=True)
    (root / "config.json").write_bytes(json.dumps({"title": name}).encode("utf-8"))
    return root


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def studio_elsewhere(tmp_path: Path) -> Iterator[Path]:
    """A project another process holds, as Mesh Studio does."""
    root = _project(tmp_path)
    holder = subprocess.Popen([sys.executable, "-c", HOLDER, str(REPO), str(root)], stdout=subprocess.PIPE, text=True,
                              env={**os.environ, "PYTHONPATH": str(REPO)})
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "held"
        yield root
    finally:
        holder.kill()
        holder.wait()
        assert holder.stdout is not None
        holder.stdout.close()


def _controller(window: types.SimpleNamespace) -> tuple[types.SimpleNamespace, list[str]]:
    said: list[str] = []
    return types.SimpleNamespace(log=said.append, window=window), said


def _window(**extra: object) -> types.SimpleNamespace:
    return types.SimpleNamespace(project_ownership=None, scene_controller=types.SimpleNamespace(current_scene_path=None),
                                 build_scene_snapshot=lambda compact=False: dict(SCENE), **extra)


def test_scene_save_is_refused_while_another_process_holds_the_project(studio_elsewhere: Path) -> None:
    """Failed at the base: it wrote the room behind the other process's Studio."""
    target = studio_elsewhere / "scenes" / "room.json"
    controller, said = _controller(_window())
    handle_save_scene(controller, [str(target)])
    assert not target.exists()
    assert any("nothing was changed" in line and "Mesh Studio" in line for line in said), said


@pytest.mark.slow
def test_saveconfig_and_bind_are_refused_while_another_process_holds_the_project(studio_elsewhere: Path) -> None:
    config = studio_elsewhere / "config.json"
    before = _sha(config)
    manager = InputManager()
    manager.bind("interact", 65)
    cfg = EngineConfig()
    setattr(cfg, "_config_path", str(config))
    controller, said = _controller(types.SimpleNamespace(project_ownership=None, engine_config=cfg, input=manager,
                                                         input_controller=None, config_path=str(config)))
    handle_saveconfig(controller, [])
    handle_unbind(controller, ["interact"])
    assert _sha(config) == before
    assert sum("nothing was changed" in line for line in said) == 2, said


def test_debug_room_persist_is_refused_while_another_process_holds_the_project(studio_elsewhere: Path) -> None:
    target = studio_elsewhere / "scenes" / "room.json"
    result = persist_scene_payload(str(target), dict(SCENE))
    assert not result.ok and not target.exists()
    assert "nothing was changed" in result.errors[0]


@pytest.mark.slow
def test_each_writes_and_lets_the_project_go_when_nothing_holds_it(tmp_path: Path) -> None:
    root = _project(tmp_path)
    controller, _said = _controller(_window())
    handle_save_scene(controller, [str(root / "scenes" / "a.json")])
    assert json.loads((root / "scenes" / "a.json").read_text(encoding="utf-8")) == SCENE
    assert persist_scene_payload(str(root / "scenes" / "b.json"), dict(SCENE)).ok
    assert po.owned(root) is None  # (released: Studio can open it now)


@pytest.mark.slow
def test_inside_the_window_the_hold_is_used_and_no_second_lock_is_taken(tmp_path: Path) -> None:
    """The editor window holds its project: its console writes under that hold. A second ``acquire`` of the same project
    would be refused (a lock is refused to any other holder, this process's too), so the write succeeding shows none was
    taken. A file the hold does not own (a nested project's) is refused, not written under it."""
    root = _project(tmp_path)
    nested = _project(root, "nested")
    with po.acquire(root, po.EDITOR) as held:
        window = _window()
        window.project_ownership = held
        controller, said = _controller(window)
        handle_save_scene(controller, [str(root / "scenes" / "a.json")])
        assert (root / "scenes" / "a.json").is_file()
        assert persist_scene_payload(str(root / "scenes" / "b.json"), dict(SCENE), held=held).ok
        handle_save_scene(controller, [str(nested / "scenes" / "a.json")])
        assert not (nested / "scenes" / "a.json").exists()
        assert any("nothing was changed" in line for line in said), said
        assert held.held  # (and its own hold is still the one in force)


def test_bind_saves_the_config_the_game_was_loaded_from_not_one_in_the_current_folder(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Failed at the base: ``save_config(cfg)`` wrote ``config.json`` in the current folder."""
    game, other = _project(tmp_path, "game"), _project(tmp_path, "other")
    other_before = _sha(other / "config.json")
    monkeypatch.chdir(other)
    manager = InputManager()
    manager.bind("interact", 65)
    cfg = EngineConfig()
    setattr(cfg, "_config_path", str(game / "config.json"))
    controller, _said = _controller(types.SimpleNamespace(project_ownership=None, engine_config=cfg, input=manager,
                                                          input_controller=None))
    handle_unbind(controller, ["interact"])
    assert "input_bindings" in json.loads((game / "config.json").read_text(encoding="utf-8"))
    assert _sha(other / "config.json") == other_before


@pytest.mark.slow
def test_bind_with_no_config_path_writes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A window with neither ``cfg._config_path`` nor ``window.config_path``: nothing is written, and no ``config.json`` is
    guessed in the current folder. (A window with a ``config_path`` writes it: see ``test_input_bindings``.)"""
    here = _project(tmp_path)
    before = _sha(here / "config.json")
    monkeypatch.chdir(here)
    manager = InputManager()
    manager.bind("interact", 65)
    controller, said = _controller(types.SimpleNamespace(project_ownership=None, engine_config=EngineConfig(), input=manager,
                                                         input_controller=None))
    handle_unbind(controller, ["interact"])
    assert _sha(here / "config.json") == before
    assert any("not saved" in line for line in said), said


def test_a_window_whose_hold_is_on_its_studio_writes_under_that_hold(tmp_path: Path) -> None:
    """``open_studio`` keeps the hold it took on ``Studio.ownership`` (not ``window.project_ownership``): the console
    writes under it, never refused as another owner's. (A write of a file of the project by the console's `scene save` is
    refused there since #1054: Mesh Studio has the project's rooms open, and a debug save never writes behind it. TD3-era
    test, changed by the master's ruling of 2026-12-25; the hold checks below are unchanged.)"""
    root = _project(tmp_path)
    with po.acquire(root, po.STUDIO) as held:
        window = _window(studio=types.SimpleNamespace(ownership=held))
        controller, said = _controller(window)
        handle_save_scene(controller, [str(root / "scenes" / "a.json")])
        # (the console's save writes no file of a project Mesh Studio has open: it says so and writes nothing)
        assert not (root / "scenes" / "a.json").exists() and any("Mesh Studio" in line for line in said), said
        assert persist_scene_payload(str(root / "scenes" / "b.json"), dict(SCENE), held=po.held_by(window)).ok
        assert po.held_by(window) is held
