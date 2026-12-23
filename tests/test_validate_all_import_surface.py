from __future__ import annotations

import builtins
import importlib
import os

from tests._fresh_import import modules_put_back


def test_importing_validate_all_and_runtime_has_no_side_effects(monkeypatch) -> None:
    import arcade  # noqa: F401

    from engine.logging_tools import suppress_stdout

    def guarded_open(*_a, **_k):
        raise AssertionError("builtins.open should not run at import time")

    def guarded_replace(*_a, **_k):
        raise AssertionError("os.replace should not run at import time")

    monkeypatch.setattr(builtins, "open", guarded_open)
    monkeypatch.setattr(os, "replace", guarded_replace)

    module_names = [
        "engine.tooling_runtime.discovery",
        "engine.tooling_runtime.json_lines",
        "engine.tooling_runtime.run",
        "engine.tooling_runtime",
        "engine.tooling.validate_all",
    ]
    with modules_put_back(module_names):
        with suppress_stdout() as buf:
            importlib.import_module("engine.tooling_runtime.run")
            mod = importlib.import_module("engine.tooling.validate_all")

    assert buf.getvalue() == ""
    assert hasattr(mod, "UnifiedValidator")

