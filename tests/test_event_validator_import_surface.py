from __future__ import annotations

import builtins
import importlib
import os

from tests._fresh_import import modules_put_back


def test_importing_event_validator_has_no_side_effects(monkeypatch) -> None:
    import arcade  # noqa: F401

    from engine.logging_tools import suppress_stdout

    def guarded_open(*_a, **_k):
        raise AssertionError("builtins.open should not run at import time")

    def guarded_replace(*_a, **_k):
        raise AssertionError("os.replace should not run at import time")

    monkeypatch.setattr(builtins, "open", guarded_open)
    monkeypatch.setattr(os, "replace", guarded_replace)

    module_names = [
        "engine.tooling_runtime.event_validator",
        "engine.tooling.event_validator",
    ]
    with modules_put_back(module_names):
        with suppress_stdout() as buf:
            importlib.import_module("engine.tooling_runtime.event_validator")
            mod = importlib.import_module("engine.tooling.event_validator")

    assert buf.getvalue() == ""
    assert hasattr(mod, "EventValidator")

