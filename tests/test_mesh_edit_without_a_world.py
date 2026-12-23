"""TD4 Q2 (owner, 2026-12-21): ``mesh edit`` on a project without a world opens the old editor, and says so in one line:
why, and what to do to get Mesh Studio. Through the real command, with stand-ins for the window and Studio (no window
opens)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import mesh_cli
from engine import game_launch, studio
from engine.repo_root import clear_launched_project_root

pytestmark = pytest.mark.fast

ROOM = "scenes/cellar.json"


class _Window:
    """What the launch uses of a window; ``opened`` names the editor it is running when its loop would start."""

    world_controller = None
    opened: list[str] = []

    def __init__(self, **_kwargs: Any) -> None:
        self.studio: Any = None
        self.scene_controller = SimpleNamespace(load_scene=lambda _path, strict: {})
        self.editor_controller = SimpleNamespace(active=False, tile=SimpleNamespace(tilemap_available=lambda: False),
                                                 _enable_editor_mode=self._enable)

    def _enable(self) -> None:
        self.editor_controller.active = True

    def run(self) -> None:
        self.opened.append("old editor" if self.editor_controller.active else self.studio.name)


def _studio(_window: Any, project: Any, _held: Any) -> Any:  # (``project``: Studio's own reading of the world)
    return SimpleNamespace(name=f"Studio in {project.path(project.current)}", project=project)


@pytest.fixture
def edit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Any:
    """``mesh edit`` on a project whose config.json holds ``config``: (what opened, the lines about the old editor)."""
    (tmp_path / "scenes").mkdir()
    (tmp_path / ROOM).write_text(json.dumps({"entities": []}), encoding="utf-8")
    monkeypatch.delenv("MESH_LEGACY_EDITOR", raising=False)
    monkeypatch.setenv("MESH_STUDIO_WINDOWED", "1")
    monkeypatch.setattr(game_launch, "GameWindow", _Window)
    monkeypatch.setattr(studio, "Studio", _studio)
    monkeypatch.setattr(studio, "set_app_icon", lambda _window: None)

    def run(**config: Any) -> tuple[str, list[str]]:
        (tmp_path / "config.json").write_text(json.dumps({"start_scene": ROOM, **config}), encoding="utf-8")
        assert game_launch.GameWindow is _Window and studio.Studio is _studio, "no real window may open"
        _Window.opened = []
        capsys.readouterr()
        try:
            assert mesh_cli.main(["edit", str(tmp_path)]) == 0
        finally:
            clear_launched_project_root()
        out, err = capsys.readouterr()
        return _Window.opened[0], [line for line in (out + err).splitlines() if "old editor" in line]

    return run


@pytest.mark.parametrize(("config", "why"), [
    ({"world_file": None}, '"world_file" in config.json is null'),
    ({"world_file": "worlds/mine.json"}, "its world file, worlds/mine.json, isn't there"),
    ({}, "its world file, worlds/main_world.json, isn't there"),
])
def test_it_says_the_old_editor_opened_and_its_advice_opens_studio(edit: Any, tmp_path: Path, config: dict[str, Any],
                                                                   why: str) -> None:
    opened, lines = edit(**config)
    assert opened == "old editor"
    assert len(lines) == 1 and f"this project has no world ({why})" in lines[0], lines

    advised = re.search(r'set "world_file" in config\.json to .* such as (\S+) holding (\{.*\})', lines[0])
    assert advised, lines[0]
    world = tmp_path / advised[1]
    world.parent.mkdir(exist_ok=True)
    world.write_text(advised[2], encoding="utf-8")
    assert edit(world_file=advised[1]) == (f"Studio in {ROOM}", [])


def test_it_says_nothing_when_the_old_editor_was_asked_for(edit: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MESH_LEGACY_EDITOR", "1")
    assert edit(world_file=None) == ("old editor", [])
