import importlib
import subprocess
import sys


def _forget(monkeypatch, name: str) -> None:
    """Drop `name` so the next import runs its body; teardown puts the original back in sys.modules and on its package
    (a bare pop left a second copy of the module behind for every later test, #742)."""
    parent, _, child = name.rpartition(".")
    if name in sys.modules and hasattr(sys.modules.get(parent), child):
        monkeypatch.setattr(sys.modules[parent], child, getattr(sys.modules[parent], child))
    monkeypatch.delitem(sys.modules, name, raising=False)


def test_verify_demo_import_has_no_side_effects(monkeypatch, capsys) -> None:
    # Make sure we execute the import body.
    _forget(monkeypatch, "engine.tooling_runtime.verify_demo")
    _forget(monkeypatch, "engine.tooling.verify_demo")

    def _boom(*_a, **_k):
        raise AssertionError("subprocess.run should not be called at import time")

    monkeypatch.setattr(subprocess, "run", _boom)

    importlib.import_module("engine.tooling_runtime.verify_demo")
    importlib.import_module("engine.tooling.verify_demo")

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
