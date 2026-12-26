"""The room's ``settings.hd2d`` ops (T3c S3) live in ``engine.project_ops_hd2d``; ``engine.project_ops`` re-exports
every name there as the same object. The ops' behaviour is tested through ``engine.project_ops`` by their feature tests
(structures, rivers, motion, the look, camera, sun, terrain, scatter). What the module may import is pinned in
tests/test_project_ops_environment.py with the other op modules."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from engine import project_ops, project_ops_hd2d

pytestmark = pytest.mark.fast


def test_project_ops_re_exports_every_name_the_hd2d_module_defines_as_the_same_object() -> None:
    """Constants, private helpers and scatter's module-state caches (``_MODELS_READ``, ``_DRAWN``) too, not only the
    public functions: a name redefined in engine.project_ops would be a second copy that the hd2d module's own ops
    never read."""
    tree = ast.parse(Path(str(project_ops_hd2d.__file__)).read_text(encoding="utf-8"))
    defined = {node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.ClassDef))}
    defined |= {target.id for node in tree.body if isinstance(node, (ast.Assign, ast.AnnAssign))
                for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
                if isinstance(target, ast.Name)}
    assert len(defined) == 75
    assert [name for name in sorted(defined)
            if getattr(project_ops, name, None) is not getattr(project_ops_hd2d, name)] == []
