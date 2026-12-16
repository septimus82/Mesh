"""The one place that writes ``window.paused`` (TD3-T2b-1).

Reads stay plain ``window.paused`` attribute reads. A writer says why it pauses or resumes; the reason is only kept in
``window.pause_reason`` for diagnostics and never changes what is paused. A leaf module (logging would close an import
cycle) and a free function, not a ``GameWindow`` method, so the many test fakes and partial windows keep working.
tests/test_window_access_ratchet.py fails on any other ``window.paused = ...`` write.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.game import GameWindow


def set_paused(window: GameWindow, paused: bool, reason: str) -> None:
    """Set ``window.paused`` to ``bool(paused)``; ``reason`` is for diagnostics only."""
    paused = bool(paused)
    window.pause_reason = reason
    window.paused = paused
