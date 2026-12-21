"""TD3-T3d PR-1 (A-13): Studio's 16 px object grid has one owner, ``engine.studio_ui``. ``engine.studio``'s ``GRID``
and ``_snap`` are the same objects (re-exports for their importers), and no other Studio module defines its own
(``GRID`` is a small int, so ``is`` alone can't see a second ``GRID = 16``; the scan does). What the grid does is
pinned by ``test_studio_object_grid.py``."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import engine.studio as studio
import engine.studio_ui as studio_ui

pytestmark = pytest.mark.fast


def test_studio_re_exports_studio_ui_s_grid() -> None:
    assert studio._snap is studio_ui.snap_to_grid
    assert studio.GRID is studio_ui.GRID


def test_only_studio_ui_defines_the_object_grid() -> None:
    found = []
    for path in sorted(Path(studio_ui.__file__).parent.glob("studio*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "snap_to_grid":
                found.append(f"{path.name}:{node.lineno} def snap_to_grid")
            elif isinstance(node, ast.Name) and node.id == "GRID" and isinstance(node.ctx, ast.Store):
                found.append(f"{path.name}:{node.lineno} GRID =")
    assert [f.split(":")[0] for f in found] == ["studio_ui.py", "studio_ui.py"], found
