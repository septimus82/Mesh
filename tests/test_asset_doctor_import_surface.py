import importlib
import pathlib
import sys


def _forget(monkeypatch, name: str) -> None:
    """Drop `name` so the next import runs its body; teardown puts the original back in sys.modules and on its package
    (a bare pop left a second copy of the module behind for every later test, #742)."""
    parent, _, child = name.rpartition(".")
    if name in sys.modules and hasattr(sys.modules.get(parent), child):
        monkeypatch.setattr(sys.modules[parent], child, getattr(sys.modules[parent], child))
    monkeypatch.delitem(sys.modules, name, raising=False)


def _fresh_import(monkeypatch, name: str):
    _forget(monkeypatch, name)
    return importlib.import_module(name)


def test_asset_doctor_imports_have_no_stdout_and_no_fs_walk(monkeypatch, capsys) -> None:
    # Guard against import-time filesystem discovery (glob/rglob/read_text/read_bytes).
    def _boom(*_args, **_kwargs):  # pragma: no cover
        raise AssertionError("unexpected filesystem access during import")

    monkeypatch.setattr(pathlib.Path, "glob", _boom, raising=True)
    monkeypatch.setattr(pathlib.Path, "rglob", _boom, raising=True)
    monkeypatch.setattr(pathlib.Path, "read_text", _boom, raising=True)
    monkeypatch.setattr(pathlib.Path, "read_bytes", _boom, raising=True)

    _fresh_import(monkeypatch, "engine.tooling.asset_doctor")
    _fresh_import(monkeypatch, "engine.tooling_runtime.asset_doctor")

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
