import logging

import pytest

import engine.swallowed_exceptions as swallowed_exceptions
from engine.ui import PlayerHUD

pytestmark = [pytest.mark.fast]


class _GameplayBus:
    @staticmethod
    def get_history(limit: int) -> int:
        _ = limit
        return 1


class _EventBus:
    @staticmethod
    def get_recent_events(limit: int) -> object:
        raise ValueError(f"bad limit {limit}")


class _Window:
    gameplay_event_bus = _GameplayBus()
    event_bus = _EventBus()


def test_collect_hud_history_logs_typed_failures_once(capsys: pytest.CaptureFixture[str]) -> None:
    hud = object.__new__(PlayerHUD)
    hud.window = _Window()
    swallowed_exceptions._SWALLOW_ONCE_TAGS.clear()
    logging.getLogger("engine.swallowed_exceptions").setLevel(logging.DEBUG)

    try:
        assert hud._collect_hud_history(limit=5) == ()
        assert hud._collect_hud_history(limit=5) == ()
    finally:
        swallowed_exceptions._SWALLOW_ONCE_TAGS.clear()

    stderr = capsys.readouterr().err
    # Once each, at DEBUG: the first occurrence's one-line WARNING and its traceback (C-02), never the second call's.
    for tag in ("HUD-003", "HUD-004"):
        assert stderr.count(f"WARNING:engine.swallowed_exceptions:SWALLOW[{tag}]") == 1
        assert stderr.count(f"DEBUG:engine.swallowed_exceptions:SWALLOW[{tag}]") == 1
        assert stderr.count(f"SWALLOW[{tag}]") == 2
