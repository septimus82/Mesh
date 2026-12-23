from __future__ import annotations

import builtins
import importlib
import os

from tests._fresh_import import modules_put_back


def test_importing_game_has_no_side_effects_and_exports_surface(monkeypatch) -> None:
    import arcade  # noqa: F401
    import arcade.future.light  # noqa: F401  # (as arcade: with opencv installed, its import reads a file)

    from engine.logging_tools import suppress_stdout

    def guarded_open(*_a, **_k):
        raise AssertionError("builtins.open should not run at import time")

    def guarded_replace(*_a, **_k):
        raise AssertionError("os.replace should not run at import time")

    monkeypatch.setattr(builtins, "open", guarded_open)
    monkeypatch.setattr(os, "replace", guarded_replace)

    module_names = [
        "engine.game_runtime.ui_wiring",
        "engine.game_runtime.input_dispatch",
        "engine.game_runtime.scene_flow",
        "engine.game_runtime.tick",
        "engine.game_runtime",
        "engine.game",
    ]
    with modules_put_back(module_names):
        with suppress_stdout() as buf:
            mod = importlib.import_module("engine.game")

    assert buf.getvalue() == ""
    assert hasattr(mod, "GameWindow")

