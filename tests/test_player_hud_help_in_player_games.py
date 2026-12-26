"""#806: a player without Health still sees the pinned objective (E19); a game as players run it (main.py, an
export) lists in Help only what works there: not the console, F3 or the variant picker, which #664 turned off (E24)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from engine.ui import HelpOverlay, PlayerHUD
from engine.ui_overlays import hud as hud_module

pytestmark = pytest.mark.integration  # (imports the HUD)

DEVELOPER_TOOLS = ("Variants", "Console", "Command Palette", "F3", "mesh run-preset")  # (off for players, #664)


@pytest.mark.parametrize("max_hp", [0, 10])
def test_the_objective_is_drawn_with_or_without_health(monkeypatch: pytest.MonkeyPatch, max_hp: int) -> None:
    hud = PlayerHUD.__new__(PlayerHUD)
    hud.window = SimpleNamespace(width=800, height=600, studio=None, engine_config=None, game_state_controller=None,
                                 monster_battle_mode_active=False)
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
    return SimpleNamespace(engine_config=SimpleNamespace(_mesh_launch_mode=mode), editor_controller=None)


def test_a_game_as_players_run_it_lists_only_what_works_there() -> None:
    body = HelpOverlay._build_body_text(SimpleNamespace(window=_window(None)))
    assert "Quest Log" in body and "I: Inspector" in body and "Esc: Pause" in body  # (read-only views stay, #664)
    assert not [tool for tool in DEVELOPER_TOOLS if tool in body], body


def test_a_developer_launch_lists_the_developer_tools() -> None:
    body = HelpOverlay._build_body_text(SimpleNamespace(window=_window("play")))
    assert all(tool in body for tool in DEVELOPER_TOOLS), body
