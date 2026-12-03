"""#806 E1: ``mesh play`` opens the room the game itself opens on (as ``main.py`` and a project's ``main.py`` do): the
main menu if there is one, else the world's start room at the world's start spawn, else ``config.start_scene``;
``--scene`` still wins."""

from __future__ import annotations

import argparse
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from engine.game_runtime import scene_flow
from engine.paths import reset_path_caches, set_content_roots
from mesh_cli import misc

pytestmark = pytest.mark.integration  # (files under tmp_path)


class _World:
    id = "lingard"

    def get_start_scene_key(self) -> str:
        return "square"

    def get_scene_path(self, key: str) -> str:
        return f"scenes/{key}.json"

    def get_start_spawn(self) -> str:
        return "gate"


class _Window:
    def __init__(self, **kwargs: Any) -> None:
        self.world_controller = _World()
        self.loaded: list[str] = []
        self.spawn: str | None = None
        self.vars: dict[str, Any] = {}
        self.game_state_controller = SimpleNamespace(set_var=self.vars.__setitem__)
        _Window.last = self

    def set_next_spawn_point(self, spawn_id: str) -> None:
        self.spawn = spawn_id

    def load_scene(self, path: str) -> dict[str, Any]:
        self.loaded.append(path)
        return {}

    def run(self) -> None:
        pass


@pytest.fixture
def game(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "scenes").mkdir()
    (tmp_path / "scenes" / "square.json").write_text("{}", encoding="utf-8")
    set_content_roots([tmp_path])
    monkeypatch.setattr("engine.game.GameWindow", _Window)
    yield tmp_path
    reset_path_caches()


def _play(monkeypatch: pytest.MonkeyPatch, scene: str | None = None, **config: Any) -> _Window:
    cfg = SimpleNamespace(**{"width": 320, "height": 180, "title": "t", "fullscreen": False, "vsync": False,
                             "main_menu_scene": None, "start_scene": "scenes/old.json", **config})
    monkeypatch.setattr(misc, "load_config", lambda: cfg)
    assert misc._handle_play(argparse.Namespace(scene_path=scene)) == 0
    return _Window.last


def test_play_opens_the_worlds_start_room_at_its_spawn(game: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    window = _play(monkeypatch)
    assert window.loaded == ["scenes/square.json"] and window.spawn == "gate"
    assert window.vars == {"world_id": "lingard", "world_scene_key": "square"}


def test_the_main_menu_comes_first_and_scene_still_wins(game: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _play(monkeypatch, main_menu_scene="scenes/menu.json").loaded == ["scenes/menu.json"]
    assert _play(monkeypatch, scene="scenes/cellar.json").loaded == ["scenes/cellar.json"]


def test_a_world_start_room_that_isnt_there_falls_back_to_the_config(game: Path) -> None:
    (game / "scenes" / "square.json").unlink()
    window = _Window()
    scene_flow.start_game(window, SimpleNamespace(main_menu_scene=None, start_scene="scenes/old.json"))
    assert window.loaded == ["scenes/old.json"]
    assert window.spawn is None and window.vars == {}  # (the world's spawn belongs to its own start room)
