from __future__ import annotations

import builtins
import importlib
import os

from tests._fresh_import import modules_put_back


def test_importing_state_controller_has_no_side_effects_and_exports_surface(monkeypatch) -> None:
    import arcade  # noqa: F401

    from engine.logging_tools import suppress_stdout

    def guarded_open(*_a, **_k):
        raise AssertionError("builtins.open should not run at import time")

    def guarded_replace(*_a, **_k):
        raise AssertionError("os.replace should not run at import time")

    monkeypatch.setattr(builtins, "open", guarded_open)
    monkeypatch.setattr(os, "replace", guarded_replace)

    module_names = [
        "engine.state_runtime.variables",
        "engine.state_runtime.flags",
        "engine.state_runtime.economy",
        "engine.state_runtime.events",
        "engine.state_runtime",
        "engine.game_state_controller",
    ]
    with modules_put_back(module_names):
        with suppress_stdout() as buf:
            mod = importlib.import_module("engine.game_state_controller")

    assert buf.getvalue() == ""
    assert hasattr(mod, "GameStateController")

