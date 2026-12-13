"""Tests for Web Preview contract."""

import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock

import pytest

from engine.ui_overlays.menus import MainMenuOverlay
from tests._typing import as_any

# (No module-level arcade swap: without arcade, engine.optional_arcade.arcade is already engine.arcade_fallback, and the
# assignment that was here outlived the module.)
pytestmark = pytest.mark.fast


def _patch_arcade(monkeypatch):
    import engine.optional_arcade as optional_arcade
    if not optional_arcade.has_arcade():
        from engine import arcade_fallback
        monkeypatch.setattr(optional_arcade, "arcade", arcade_fallback)

def test_web_preview_hidden_on_web(monkeypatch):
    _patch_arcade(monkeypatch)
    monkeypatch.setenv("PYGBAG", "1")

    window = SimpleNamespace(width=800, height=600, paused=False)
    menu = MainMenuOverlay(as_any(window))

    items = menu._items()
    actions = [item[1] for item in items]
    assert "run_web_preview" not in actions

def test_web_preview_success(monkeypatch, tmp_path):
    _patch_arcade(monkeypatch)
    monkeypatch.setenv("PYGBAG", "0")
    (tmp_path / "config.json").write_text("{}", encoding="utf-8")  # (a project: a selection that isn't one is an error since #910)
    monkeypatch.setenv("MESH_REPO_ROOT", str(tmp_path))

    # Mock tooling
    mock_tooling = MagicMock()
    mock_preview = MagicMock()
    mock_tooling.web_preview = mock_preview
    # (monkeypatch: left in place, every later `import tooling.X` in the run failed with "'tooling' is not a package")
    monkeypatch.setitem(sys.modules, "tooling", mock_tooling)
    monkeypatch.setitem(sys.modules, "tooling.web_preview", mock_preview)

    mock_start = MagicMock(return_value=(8000, "http://localhost:8000"))
    mock_preview.start_web_preview = mock_start

    window = SimpleNamespace(width=800, height=600, paused=False, player_hud=MagicMock())
    menu = MainMenuOverlay(as_any(window))

    menu._attempt_run_web_preview()

    mock_start.assert_called_once()
    args, _ = mock_start.call_args
    assert str(args[0]) == str(tmp_path)

    # Check toast
    window.player_hud.enqueue_toast.assert_called_once()
    call_args = window.player_hud.enqueue_toast.call_args
    assert "Preview: http://localhost:8000" in call_args[0][0]

def test_web_preview_missing_build(monkeypatch, tmp_path):
    _patch_arcade(monkeypatch)
    monkeypatch.setenv("PYGBAG", "0")

    mock_tooling = MagicMock()
    mock_preview = MagicMock()
    mock_tooling.web_preview = mock_preview
    monkeypatch.setitem(sys.modules, "tooling", mock_tooling)
    monkeypatch.setitem(sys.modules, "tooling.web_preview", mock_preview)

    mock_start = MagicMock(side_effect=FileNotFoundError("No build"))
    mock_preview.start_web_preview = mock_start

    window = SimpleNamespace(width=800, height=600, paused=False, player_hud=MagicMock())
    menu = MainMenuOverlay(as_any(window))

    menu._attempt_run_web_preview()

    mock_start.assert_called_once()

    # Check toast
    window.player_hud.enqueue_toast.assert_called_once()
    call_args = window.player_hud.enqueue_toast.call_args
    assert "Build web demo first" in call_args[0][0]


def test_the_real_tooling_package_is_back_after_the_mocked_previews() -> None:
    # (last in the module: the tests above swap in a mocked `tooling`, which must not outlive them)
    assert isinstance(sys.modules.get("tooling"), ModuleType)
    assert isinstance(sys.modules.get("tooling.web_preview", ModuleType("absent")), ModuleType)
