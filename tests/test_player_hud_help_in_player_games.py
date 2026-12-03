"""#806: a player without Health still sees the pinned objective (E19); a game as players run it (main.py, an
export) lists only the player's controls in Help and the first-time hint, and I opens no Inspector (E24, as #664)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from engine.action_runtime.registry import dispatch_action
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


def _window(mode: str | None) -> SimpleNamespace:
    """A game window launched as players run it (``main.py``, an export: no mode) or by ``mesh play`` ("play")."""
    toggles = MagicMock()
    return SimpleNamespace(engine_config=SimpleNamespace(_mesh_launch_mode=mode, start_scene="scenes/a.json"),
                           editor_controller=None, inspector_overlay=SimpleNamespace(toggle=toggles), toggles=toggles)


def test_a_game_as_players_run_it_lists_only_the_players_controls() -> None:
    window = _window(None)
    body = HelpOverlay._build_body_text(SimpleNamespace(window=window))
    assert "Quest Log" in body and "Esc: Pause" in body
    assert not [tool for tool in DEVELOPER_TOOLS if tool in body], body
    hint = PlayerHUD.maybe_show_controls_hint(window, scene_id="scenes/a.json")
    assert hint and "Quest Log" in hint and "Inspector" not in hint
    dispatch_action(window, "toggle_inspector")  # (and I opens nothing)
    window.toggles.assert_not_called()


def test_a_developer_launch_keeps_the_developer_tools() -> None:
    window = _window("play")
    assert "I: Inspector" in HelpOverlay._build_body_text(SimpleNamespace(window=window))
    assert "I: Inspector" in (PlayerHUD.maybe_show_controls_hint(window, scene_id="scenes/a.json") or "")
    dispatch_action(window, "toggle_inspector")
    window.toggles.assert_called_once()
