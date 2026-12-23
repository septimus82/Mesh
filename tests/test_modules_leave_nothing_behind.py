"""What keeps one test module's leftovers from the next (TD4 H6): a re-imported module is put back everywhere, and each
module saves to a folder of its own."""

from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

import pytest

import engine.palette_mode
from tests import conftest
from tests._fresh_import import modules_put_back

pytestmark = pytest.mark.fast

NAME = "engine.palette_mode"


def test_a_module_imported_afresh_is_put_back_as_its_packages_attribute_too() -> None:
    first = sys.modules[NAME]
    with pytest.raises(ZeroDivisionError), modules_put_back([NAME]):
        assert NAME not in sys.modules
        again = importlib.import_module(NAME)
        assert again is not first and engine.palette_mode is again
        raise ZeroDivisionError
    assert sys.modules[NAME] is first and engine.palette_mode is first


def test_a_module_nobody_had_imported_is_gone_again(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(sys.modules, NAME)
    monkeypatch.delattr(engine, "palette_mode")
    with modules_put_back([NAME]):
        importlib.import_module(NAME)
    assert NAME not in sys.modules and not hasattr(engine, "palette_mode")


def test_each_module_saves_to_a_new_folder(tmp_path_factory: pytest.TempPathFactory) -> None:
    mine = os.environ["MESH_SAVE_DIR"]
    seen = [mine]
    for _module in range(2):
        held = conftest._saves_of_its_own_per_module.__wrapped__(tmp_path_factory, None)
        next(held)
        seen.append(os.environ["MESH_SAVE_DIR"])
        assert next(held, None) is None and os.environ["MESH_SAVE_DIR"] == mine
    assert len(set(seen)) == 3 and not any(Path(path).exists() for path in seen[1:]), seen
