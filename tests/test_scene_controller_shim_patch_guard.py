"""A patch aimed at a scene-controller shim path would silently do nothing.

``engine.scene_controller`` and ``engine.scene_controller_impl`` are plain re-export modules: the code reads its
globals (``get_prefab_manager``, ``random``, the ``*_runtime`` helpers) from ``engine.scene_controller_core``, so a
``patch("engine.scene_controller.get_prefab_manager")`` or a ``setattr`` on the shim module object changes the shim's
own namespace and nothing else. Patch ``engine.scene_controller_core`` instead.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = [pytest.mark.fast]

_ROOT = Path(__file__).resolve().parents[1]
_SHIMS = ("engine.scene_controller", "engine.scene_controller_impl")
_SCANNED = ("tests", "tooling", "mesh_cli", "mesh_net", "engine")


_PATCHERS = ("patch", "setattr", "delattr", "multiple")  # (a record_swallowed site label is a name, not a target)


def _callee(call: ast.Call) -> str:
    func = call.func
    return func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""


def _offences(source: str) -> list[str]:
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and _callee(node) in _PATCHERS:
            for arg in node.args[:1]:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    if any(arg.value.startswith(shim + ".") for shim in _SHIMS):
                        found.append(f"line {node.lineno}: patch target {arg.value!r} goes through a shim")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in _SHIMS and alias.asname:
                    found.append(f"line {node.lineno}: 'import {alias.name} as {alias.asname}' binds a shim module")
        elif isinstance(node, ast.ImportFrom) and node.module == "engine":
            for alias in node.names:
                if f"engine.{alias.name}" in _SHIMS:
                    found.append(f"line {node.lineno}: 'from engine import {alias.name}' binds a shim module")
    return found


def test_guard_detects_shim_patches() -> None:
    assert _offences('patch("engine.scene_controller.get_prefab_manager")')
    assert _offences('@patch("engine.scene_controller.get_theme_manager")\ndef t(): pass')
    assert not _offences('record_swallowed("engine.scene_controller.some_site", exc)')
    assert _offences('monkeypatch.setattr("engine.scene_controller_impl.random", x)')
    assert _offences("import engine.scene_controller as sc")
    assert _offences("from engine import scene_controller")
    assert not _offences('patch("engine.scene_controller_core.get_prefab_manager")')
    assert not _offences("from engine.scene_controller import SceneController")
    assert not _offences('importlib.import_module("engine.scene_controller")')


def test_nothing_patches_through_a_scene_controller_shim() -> None:
    this = Path(__file__).resolve()
    problems: list[str] = []
    for top in _SCANNED:
        for path in sorted((_ROOT / top).rglob("*.py")):
            if path.resolve() == this:
                continue
            source = path.read_text(encoding="utf-8-sig")
            if "scene_controller" not in source:  # (parsing every file costs ~10 s in the fast tier)
                continue
            for item in _offences(source):
                problems.append(f"{path.relative_to(_ROOT).as_posix()}: {item}")
    assert not problems, "patch engine.scene_controller_core instead:\n" + "\n".join(problems)
