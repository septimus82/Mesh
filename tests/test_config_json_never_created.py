"""TD3-T2a-2, carried item (b), owner decision "Don't create it": a launch without a config.json never creates one.

``bind``, ``unbind``, ``saveconfig`` and the input controller's ``persist_bindings`` write the config only when its
config.json already exists. A bare folder or a packs-only project stays the project-less folder it was after them: no
config.json, no ``.mesh`` lock folder. The change applies to this session, and the console says so. An existing
config.json still persists. (At base the first of them created ``<folder>/config.json``, which turned the folder into a
config.json project and moved its ownership domain.)
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.config import load_config
from engine.console_controller import ConsoleController
from engine.input import InputManager
from tests._typing import as_any

pytestmark = [pytest.mark.integration]


def _window(folder: Path, config_path: str) -> SimpleNamespace:
    cfg = load_config(str(folder / "config.json"))  # (a folder without one: the defaults, based there)
    return SimpleNamespace(engine_config=cfg, config_path=config_path, input=InputManager())


def _folders(tmp_path: Path) -> dict[str, Path]:
    bare, packs = tmp_path / "bare", tmp_path / "packs_only"
    bare.mkdir()
    (packs / "packs" / "p").mkdir(parents=True)
    return {"bare": bare, "packs-only": packs}


def _untouched(folder: Path, before: set[str]) -> None:
    assert {p.relative_to(folder).as_posix() for p in folder.rglob("*")} == before
    assert not (folder / "config.json").exists() and not (folder / ".mesh").exists()


@pytest.mark.parametrize("kind", ["bare", "packs-only"])
@pytest.mark.parametrize("command", ["bind attack SPACE", "saveconfig"])
def test_console_commands_create_no_config_json(tmp_path: Path, kind: str, command: str,
                                                monkeypatch: pytest.MonkeyPatch) -> None:
    folder = _folders(tmp_path)[kind]
    before = {p.relative_to(folder).as_posix() for p in folder.rglob("*")}
    monkeypatch.chdir(folder)
    for config_path in ("config.json", str(folder / "config.json")):  # (the window's default, and an absolute one)
        window = _window(folder, config_path)
        console = ConsoleController(as_any(window))
        console.execute_command(command)
        assert any("this session only" in line for line in console.lines), console.lines
        _untouched(folder, before)
    if command.startswith("bind"):
        assert window.engine_config.input_bindings["attack"] == ["SPACE"]  # (the session has it)


@pytest.mark.parametrize("kind", ["bare", "packs-only"])
def test_the_input_controller_creates_no_config_json(tmp_path: Path, kind: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.input_controller import InputController

    folder = _folders(tmp_path)[kind]
    before = {p.relative_to(folder).as_posix() for p in folder.rglob("*")}
    monkeypatch.chdir(folder)
    window = _window(folder, "config.json")
    controller = InputController(as_any(window))
    controller.persist_bindings(save=True)
    _untouched(folder, before)


def test_an_existing_config_json_still_persists(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "game"
    folder.mkdir()
    (folder / "config.json").write_text("{}", encoding="utf-8")
    monkeypatch.chdir(folder)
    window = _window(folder, "config.json")
    console = ConsoleController(as_any(window))
    console.execute_command("bind attack SPACE")
    assert json.loads((folder / "config.json").read_text(encoding="utf-8"))["input_bindings"]["attack"] == ["SPACE"]
    console.execute_command("saveconfig")
    assert any("Config saved" in line for line in console.lines)


# --- the legacy editor's first-launch tour (a fourth writer of config.json)
def _tour(folder: Path) -> tuple[object, SimpleNamespace]:
    from engine.editor.editor_first_launch_tour_controller import EditorTourController

    window = _window(folder, "config.json")
    window.engine_config.tour_completed = False
    return EditorTourController(SimpleNamespace(window=window, config=None)), window


@pytest.mark.parametrize("kind", ["bare", "packs-only"])
@pytest.mark.parametrize("how", ["skip", "complete"])
def test_the_tour_creates_no_config_json(tmp_path: Path, kind: str, how: str, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = _folders(tmp_path)[kind]
    before = {p.relative_to(folder).as_posix() for p in folder.rglob("*")}
    monkeypatch.chdir(folder)
    tour, window = _tour(folder)
    getattr(tour, how)()
    assert window.engine_config.tour_completed is True  # (this session's)
    _untouched(folder, before)


def test_the_tour_still_persists_to_an_existing_config_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "game"
    folder.mkdir()
    (folder / "config.json").write_text("{}", encoding="utf-8")
    monkeypatch.chdir(folder)
    tour, _window_ = _tour(folder)
    getattr(tour, "skip")()
    assert json.loads((folder / "config.json").read_text(encoding="utf-8"))["tour_completed"] is True


def test_game_window_switch_project_reaches_the_switch(tmp_path: Path) -> None:
    """``GameWindow.switch_project`` is the documented entry point: a folder that isn't a project is refused through it."""
    from engine.game import GameWindow

    folder = tmp_path / "nothing"
    folder.mkdir()
    result = GameWindow.switch_project(as_any(SimpleNamespace()), str(folder))
    assert result.ok is False and "isn't a Mesh project" in str(result.error)
    assert GameWindow.switch_project(as_any(SimpleNamespace()), "").error is None
