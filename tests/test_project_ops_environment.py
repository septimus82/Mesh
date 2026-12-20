"""The room's 2D environment ops (T3c S2) live in ``engine.project_ops_environment``; ``engine.project_ops`` re-exports
every name there as the same object. The ops' behaviour is tested through ``engine.project_ops`` by their feature tests
(weather, water, sound, campfire, lighting, wind). Also: each op module imports only what T3c's design allows."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

from engine import project_ops, project_ops_environment

pytestmark = pytest.mark.fast


def test_project_ops_re_exports_every_name_the_environment_module_defines_as_the_same_object() -> None:
    """Constants and private helpers too, not only the public functions: a name redefined in engine.project_ops would
    be a second copy that the environment module's own ops never read."""
    tree = ast.parse(Path(str(project_ops_environment.__file__)).read_text(encoding="utf-8"))
    defined = {node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.ClassDef))}
    defined |= {target.id for node in tree.body if isinstance(node, (ast.Assign, ast.AnnAssign))
                for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
                if isinstance(target, ast.Name)}
    assert len(defined) == 45
    assert [name for name in sorted(defined)
            if getattr(project_ops, name, None) is not getattr(project_ops_environment, name)] == []


# What each op module may import of the engine (lazy imports included), per T3c DESIGN §1; anything else must be the
# standard library. A new edge here is a design change, not a fix.
_ALLOWED_ENGINE_IMPORTS = {
    "engine.project_ops_base": {"engine.project_context", "engine.scene_loader", "engine.schema_validation"},
    "engine.project_ops_environment": {"engine.project_ops_base", "engine.water", "engine.fire", "engine.sound_emitters",
                                       "engine.scene_particles", "engine.wind", "engine.lighting.flicker",
                                       "engine.surface_fx"},  # (check_behaviour_config's SurfaceFX check)
}


@pytest.mark.parametrize("module", sorted(_ALLOWED_ENGINE_IMPORTS))
def test_each_op_module_imports_only_what_its_design_allows(module: str) -> None:
    path = Path(str(project_ops.__file__)).with_name(module.rsplit(".", 1)[1] + ".py")
    imported: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            imported |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            # ``from engine import project_context`` imports the module engine.project_context
            imported |= {f"engine.{alias.name}" for alias in node.names} if node.module == "engine" else {node.module}
    engine = {name for name in imported if name.split(".")[0] in ("engine", "mesh_cli", "mesh_net")}
    assert engine - _ALLOWED_ENGINE_IMPORTS[module] == set()
    assert [name for name in sorted(imported - engine) if name.split(".")[0] not in sys.stdlib_module_names] == []
