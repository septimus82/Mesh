"""GameWindow.run takes a view, as the arcade.Window it is does: ``window.run(my_view)`` raised a TypeError."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine import optional_arcade

pytestmark = pytest.mark.fast


def test_run_shows_the_view_it_is_given_then_starts_the_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.game import GameWindow

    done: list[object] = []
    monkeypatch.setattr(optional_arcade.arcade, "run", lambda: done.append("loop"))
    window, view = SimpleNamespace(show_view=done.append), object()

    GameWindow.run(window, view)
    assert done == [view, "loop"]

    done.clear()
    GameWindow.run(window)
    assert done == ["loop"]
