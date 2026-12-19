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


_PATCHERS = ("patch", "setattr", "delattr", "multiple", "object")  # (a record_swallowed site label is a name, not a target)
_TARGET_KEYWORDS = ("target", "name")


def _callee(call: ast.Call) -> str:
    func = call.func
    return func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""


def _is_shim_string(node: ast.AST, *, prefix: bool) -> bool:
    if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
        return False
    return any(node.value.startswith(shim + ".") if prefix else node.value == shim for shim in _SHIMS)


def _offences(source: str) -> list[str]:
    found: list[str] = []
    tree = ast.parse(source)
    patches = False  # the file calls a patcher
    reaches: list[int] = []  # lines that get hold of a shim module object (bare import, import_module, a string naming it)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _callee(node) in ("import_module", "__import__") and node.args and _is_shim_string(node.args[0], prefix=False):
            reaches.append(node.lineno)  # importlib.import_module("engine.scene_controller")
        if isinstance(node, ast.Call) and _callee(node) in _PATCHERS:
            patches = True
            targets = node.args[:1] + [kw.value for kw in node.keywords if kw.arg in _TARGET_KEYWORDS]
            for arg in targets:
                if _is_shim_string(arg, prefix=True):
                    found.append(f"line {node.lineno}: patch target {getattr(arg, 'value', '')!r} goes through a shim")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in _SHIMS and alias.asname:
                    found.append(f"line {node.lineno}: 'import {alias.name} as {alias.asname}' binds a shim module")
                elif alias.name in _SHIMS:
                    reaches.append(node.lineno)
        elif isinstance(node, ast.ImportFrom) and node.module == "engine":
            for alias in node.names:
                if f"engine.{alias.name}" in _SHIMS:
                    found.append(f"line {node.lineno}: 'from engine import {alias.name}' binds a shim module")
        elif isinstance(node, ast.Subscript) and _is_shim_string(node.slice, prefix=False):
            reaches.append(node.lineno)  # sys.modules["engine.scene_controller"]
    if patches:
        for line in reaches:
            found.append(f"line {line}: reaches a shim module object in a file that patches (patch engine.scene_controller_core)")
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
    assert not _offences('importlib.import_module("engine.scene_controller")')  # (a read-only import is fine)
    # P3-1 (review of #941): a bare import or import_module followed by a patch, the keyword form, patch.object
    assert _offences('import engine.scene_controller\nmonkeypatch.setattr(engine.scene_controller, "random", x)')
    assert _offences('m = importlib.import_module("engine.scene_controller")\npatch.object(m, "random", x)')
    assert _offences('setattr(sys.modules["engine.scene_controller"], "random", x)')
    assert _offences('patch(target="engine.scene_controller.get_prefab_manager")')
    assert not _offences("import engine.scene_controller")  # (no patcher in the file: a read)
    assert not _offences("import engine.scene_controller_core\nmonkeypatch.setattr(engine.scene_controller_core, 'random', x)")


def test_nothing_patches_through_a_scene_controller_shim() -> None:
    this = Path(__file__).name
    problems: list[str] = []
    for top in _SCANNED:
        for path in (_ROOT / top).rglob("*.py"):
            if path.name == this:
                continue
            raw = path.read_bytes()  # (filter on bytes: decoding all ~3,500 files costs more than parsing the 108 that matter)
            if b"engine.scene_controller" not in raw and b"import scene_controller" not in raw:
                continue
            source = raw.decode("utf-8-sig")
            for item in _offences(source):
                problems.append(f"{path.relative_to(_ROOT).as_posix()}: {item}")
    assert not problems, "patch engine.scene_controller_core instead:\n" + "\n".join(problems)
