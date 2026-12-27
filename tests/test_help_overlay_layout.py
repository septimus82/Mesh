"""Help (H): the hint line and the list don't touch, and the panel holds the whole list."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest

import engine.ui_overlays.help_overlay as help_module

LINE = 22.0  # (what a 13 pt line measures when drawn)


def _drawn(monkeypatch: pytest.MonkeyPatch, height: int) -> tuple[float, float, str, dict[str, float]]:
    drawn: list[tuple[Any, float]] = []
    panel: dict[str, float] = {}
    monkeypatch.setattr(help_module, "draw_text_cached", lambda text, x, y, **kw: drawn.append((text, y)))
    monkeypatch.setattr(help_module, "_draw_rectangle_filled",
                        lambda **kw: panel.update(centre=kw["center_y"], height=kw["height"]))
    monkeypatch.setattr(help_module, "_draw_tb_rectangle_outline", lambda *a, **k: None)
    monkeypatch.setattr(help_module, "get_action_hint", lambda action, source: "X")
    monkeypatch.setattr(help_module, "set_keyboard_hints", lambda hints: None)
    window: Any = MagicMock()  # (a game with developer keys, as the lighting-demos test builds its window)
    window.width, window.height = 1280, height
    window.input_controller = None
    overlay = help_module.HelpOverlay(window)
    overlay.visible = True
    overlay.draw()
    hint_y = next(y for text, y in drawn if "Back" in str(text))
    body, body_y = next((t, y) for t, y in drawn if "Movement" in str(t))
    return hint_y, body_y, str(body), panel


@pytest.mark.fast
@pytest.mark.parametrize("height", [720, 540, 360])
def test_help_list_starts_below_the_hint_line(monkeypatch: pytest.MonkeyPatch, height: int) -> None:
    hint_y, body_y, _body, _panel = _drawn(monkeypatch, height)
    assert hint_y - body_y >= LINE  # (the hint line's own height lies between them)


@pytest.mark.fast
def test_help_panel_holds_the_whole_list(monkeypatch: pytest.MonkeyPatch) -> None:
    _hint_y, body_y, body, panel = _drawn(monkeypatch, 720)
    lines = body.count("\n") + 1
    assert lines > 15  # (a game with developer keys)
    assert body_y - lines * LINE >= panel["centre"] - panel["height"] / 2.0
