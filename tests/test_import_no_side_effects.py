from __future__ import annotations

import importlib
import sys


def _forget(monkeypatch, name: str) -> None:
    """Drop `name` so the next import runs its body; teardown puts the original back in sys.modules and on its package
    (a bare pop left a second copy of the module behind for every later test, #742)."""
    parent, _, child = name.rpartition(".")
    if name in sys.modules and hasattr(sys.modules.get(parent), child):
        monkeypatch.setattr(sys.modules[parent], child, getattr(sys.modules[parent], child))
    monkeypatch.delitem(sys.modules, name, raising=False)


def test_importing_editor_controller_does_not_load_prefab_palette(monkeypatch):
    import engine.editor_palette as editor_palette

    monkeypatch.setattr(
        editor_palette,
        "load_prefab_palette",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("load_prefab_palette should not run at import time")),
    )

    _forget(monkeypatch, "engine.editor_controller_core")
    _forget(monkeypatch, "engine.editor_controller")
    mod = importlib.import_module("engine.editor_controller")
    assert getattr(mod, "PREFAB_PALETTE") is None


def test_importing_encounter_sets_does_not_instantiate_theme_manager(monkeypatch):
    _forget(monkeypatch, "engine.encounter_sets")
    mod = importlib.import_module("engine.encounter_sets")
    assert getattr(mod, "_THEME_MANAGER") is None
