"""``mesh edit`` decides before the window is made whether Mesh Studio opens (the project's world file is there and
``MESH_LEGACY_EDITOR=1`` isn't set): then the window builds none of the legacy editor, and the developer tools it has are
the ones ``mesh play`` has. The legacy editor opens in its remaining ways, as before. If the world file goes away between
the decision and Studio's opening, the launch says so and exits 1: no fallback to the legacy editor (owner decision D6).
What a Studio window loads, by the real entry point: tests/test_running_game_loads_no_editor.py (gpu lane)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from engine.action_runtime.registry import dev_tools_allowed, legacy_editor_allowed
from engine.game import GameWindow
from engine.game_launch import launch_editor
from engine.paths import reset_path_caches

pytestmark = pytest.mark.fast


class _DummyWindow:
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.width = int(args[0]) if args else int(kwargs.get("width", 800))
        self.height = int(args[1]) if len(args) > 1 else int(kwargs.get("height", 600))
        self._ctx = MagicMock()


@pytest.fixture
def headless_game_window(monkeypatch: pytest.MonkeyPatch) -> Any:
    import engine.game
    import engine.optional_arcade as optional_arcade
    from engine import arcade_fallback

    original_bases = engine.game.GameWindow.__bases__
    engine.game.GameWindow.__bases__ = (_DummyWindow,)
    monkeypatch.setattr(optional_arcade, "arcade", arcade_fallback)
    monkeypatch.delenv("MESH_LEGACY_EDITOR", raising=False)
    try:
        with patch("engine.camera_controller.ArcadeCamera"):
            yield
    finally:
        engine.game.GameWindow.__bases__ = original_bases


def _project(root: Path, *, world: bool) -> None:
    (root / "scenes").mkdir(parents=True, exist_ok=True)
    (root / "scenes" / "cellar.json").write_text(json.dumps({"entities": []}), encoding="utf-8")
    (root / "worlds").mkdir(exist_ok=True)
    if world:
        (root / "worlds" / "main.json").write_text(json.dumps({"scenes": {}}), encoding="utf-8")
    config = {"width": 640, "height": 360, "title": "Launch Test", "start_scene": "scenes/cellar.json",
              "world_file": "worlds/main.json"}
    (root / "config.json").write_text(json.dumps(config), encoding="utf-8")


def _launch(root: Path, studio_result: Any) -> tuple[int, list[GameWindow], str]:
    """``mesh edit`` on ``root`` in a window without a screen; Studio's opening is ``studio_result`` (None: it found no
    world file). Returns the exit code, the window the launch made, and what it printed."""
    reset_path_caches()
    windows: list[GameWindow] = []

    def _load_scene(self: Any, scene_path: str, **_kwargs: Any) -> dict[str, Any]:
        self.current_scene_path = scene_path
        return {}

    def _open_studio(window: Any, *_args: Any, **_kwargs: Any) -> Any:
        windows.append(window)
        return studio_result

    with (
        patch("engine.game_launch.GameWindow.run", lambda self: windows.append(self)),
        patch("engine.scene_controller_core.SceneController.load_scene", _load_scene),
        patch("engine.studio.open_studio", _open_studio),
        patch("builtins.print") as printed,
    ):
        code = launch_editor(project_root=root, open_tile_paint=False)
    return code, windows, "\n".join(str(call.args[0]) for call in printed.call_args_list if call.args)


def test_a_project_with_a_world_opens_studio_and_builds_no_legacy_editor(tmp_path: Path, headless_game_window: Any) -> None:
    _project(tmp_path, world=True)
    code, windows, _said = _launch(tmp_path, MagicMock())
    window = windows[0]
    assert code == 0 and window.editor_controller is None
    assert not legacy_editor_allowed(window)
    assert dev_tools_allowed(window)  # (the console and debug saves of a developer's launch stay on, as in `mesh play`)


def test_the_legacy_editor_asked_for_by_name_is_still_built(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                            headless_game_window: Any) -> None:
    _project(tmp_path, world=True)
    monkeypatch.setenv("MESH_LEGACY_EDITOR", "1")
    code, windows, _said = _launch(tmp_path, None)
    assert code == 0 and windows[0].editor_controller is not None and legacy_editor_allowed(windows[0])


def test_a_project_whose_world_file_is_missing_still_opens_the_legacy_editor(tmp_path: Path,
                                                                             headless_game_window: Any) -> None:
    _project(tmp_path, world=False)
    code, windows, said = _launch(tmp_path, None)
    assert code == 0 and windows[0].editor_controller is not None and legacy_editor_allowed(windows[0])
    assert "The old editor opened" in said


def test_a_world_file_that_vanishes_after_the_decision_is_an_error_not_a_fallback(tmp_path: Path,
                                                                                  headless_game_window: Any) -> None:
    _project(tmp_path, world=True)
    code, windows, said = _launch(tmp_path, None)  # (Studio found no world file when it came to open)
    assert code == 1 and windows[0].editor_controller is None
    assert "Mesh Studio can't open" in said and "worlds/main.json" in said
    assert "The old editor opened" not in said
