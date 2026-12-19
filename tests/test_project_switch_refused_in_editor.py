"""The legacy editor's main-menu project switch is refused (TD3-T1c-2, #917, owner decision D-8).

While the legacy editor is active it holds its project and every legacy form writes the selected one, so a switch wrote the
new project under the old project's hold, or under none. Now the switch is refused with nothing changed. The standalone
launch (no editor) still switches.
"""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.project_scaffold import create_project
from engine.ui_overlays.main_menu_overlay import MainMenuOverlay
from tests._typing import as_any

pytestmark = pytest.mark.fast


def _overlay(editor_active: bool) -> MainMenuOverlay:
    overlay = MainMenuOverlay.__new__(MainMenuOverlay)
    overlay.window = as_any(SimpleNamespace(editor_controller=SimpleNamespace(active=editor_active), engine_config=None))
    overlay._project_error = ""
    return overlay


def test_the_switch_is_refused_while_the_editor_is_active_and_nothing_changes(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Failed at the base: the switch went on (set ``MESH_REPO_ROOT`` and re-pinned) with the editor open."""
    other = tmp_path / "other"
    create_project(other, "Other", template_id="blank")
    monkeypatch.setenv("MESH_REPO_ROOT", str(tmp_path))
    overlay = _overlay(editor_active=True)
    assert overlay._apply_project_root(str(other)) is False
    assert "close the editor to open another project" in overlay._project_error
    assert os.environ["MESH_REPO_ROOT"] == str(tmp_path)
    assert overlay.window.engine_config is None
    assert not (other / ".mesh").exists()


def test_without_the_editor_the_switch_is_not_refused_for_that_reason(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The check is on ``editor.active`` only: a project that isn't one is refused for its own reason."""
    monkeypatch.setenv("MESH_REPO_ROOT", str(tmp_path))
    overlay = _overlay(editor_active=False)
    assert overlay._apply_project_root(str(tmp_path / "nowhere")) is False
    assert "close the editor" not in overlay._project_error


def test_create_new_project_in_the_editor_creates_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Review r1 P3: the create form ran ``create_project`` first and refused to open it after, leaving a folder."""
    monkeypatch.setenv("MESH_REPO_ROOT", str(tmp_path))
    overlay = _overlay(editor_active=True)
    target = tmp_path / "brand_new"
    overlay._create_path, overlay._create_name, overlay._create_template_id = str(target), "Brand New", "blank"
    overlay._create_error = ""
    overlay._attempt_create_project()
    assert "close the editor to open another project" in overlay._create_error
    assert not target.exists()
