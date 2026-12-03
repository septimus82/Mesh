"""#806: a player without Health still sees the pinned objective (E19); a player's exported game lists only the
player's controls in Help and the first-time hint, not the developer tools (E24)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from engine.save_runtime import storage as save_storage
from engine.ui import HelpOverlay, PlayerHUD
from engine.ui_overlays import hud as hud_module

pytestmark = pytest.mark.integration  # (imports the HUD)

DEVELOPER_TOOLS = ("Inspector", "Variants", "Console", "Command Palette", "F3", "mesh run-preset")


@pytest.mark.parametrize("max_hp", [0, 10])
def test_the_objective_is_drawn_with_or_without_health(monkeypatch: pytest.MonkeyPatch, max_hp: int) -> None:
    hud = PlayerHUD.__new__(PlayerHUD)
    hud.window = SimpleNamespace(width=800, height=600, studio=None, engine_config=None, game_state_controller=None)
    hud.drawn, hud._hud_frame = {}, 0
    hud._collect_hud_history = lambda limit: []
    hud._health_text = MagicMock()
    hud._draw_objective = MagicMock()
    health = SimpleNamespace(hp=max_hp, max_hp=max_hp)
    monkeypatch.setattr(hud_module, "find_player", lambda window: object())
    monkeypatch.setattr(hud_module, "build_hud_view_model", lambda *a, **k: SimpleNamespace(health_state=health))
    monkeypatch.setattr(hud_module, "_draw_rectangle_filled", lambda **k: None)
    hud._draw_stats()
    hud._draw_objective.assert_called_once_with(None)


@pytest.fixture
def exported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / save_storage.EXPORT_MARKER).write_text("{}", encoding="utf-8")
    monkeypatch.setenv("MESH_REPO_ROOT", str(tmp_path))
    return tmp_path


def test_a_players_game_lists_only_the_players_controls(exported: Path) -> None:
    assert save_storage.is_exported_launch()
    body = HelpOverlay._build_body_text(SimpleNamespace())
    assert "Quest Log" in body and "Esc: Pause" in body
    assert not [tool for tool in DEVELOPER_TOOLS if tool in body], body
    window = SimpleNamespace(engine_config=SimpleNamespace(start_scene="scenes/a.json"))
    hint = PlayerHUD.maybe_show_controls_hint(window, scene_id="scenes/a.json")
    assert hint and "Quest Log" in hint and "Inspector" not in hint


def test_a_project_in_development_keeps_the_developer_tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MESH_REPO_ROOT", str(tmp_path))  # (no export marker)
    assert not save_storage.is_exported_launch()
    assert "I: Inspector" in HelpOverlay._build_body_text(SimpleNamespace())
