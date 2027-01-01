"""The room's 2D environment ops (T3c S2) live in ``engine.project_ops_environment``; ``engine.project_ops`` re-exports
every name there as the same object. The ops' behaviour is tested through ``engine.project_ops`` by their feature tests
(weather, water, sound, campfire, lighting, wind). Also: each op module imports only what T3c's design allows, and
the guarantee of ``_check_behaviour_config`` (set_behaviour_param's environment checks): a change that raises is not
checked."""

from __future__ import annotations

import ast
import copy
import pkgutil
import sys
from pathlib import Path

import pytest

import engine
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
# standard library. A new edge here is a design change, not a fix. Every engine.project_ops_* module needs its row.
_ALLOWED_ENGINE_IMPORTS = {
    "engine.project_ops_base": {"engine.project_context", "engine.scene_loader", "engine.schema_validation",
                                "engine.prefabs"},  # (_behaviour_config: what the game gives an object, prefab included)
    "engine.project_ops_data": {"engine.project_ops_base", "engine.inventory"},  # (parse_item_specs: the game's own reading)
    "engine.project_ops_quests": {"engine.project_ops_base", "engine.project_ops_data", "engine.project_data",
                                  "engine.quest_runtime.normalize", "engine.quest_runtime.validation"},  # (the game's own reading)
    "engine.project_ops_templates": {"engine.project_ops_base", "engine.project_ops_quests", "engine.project_data",
                                     "engine.schema_validation"},  # (the game's own check of a template, lazily)
    "engine.project_ops_environment": {"engine.project_ops_base", "engine.water", "engine.fire", "engine.sound_emitters",
                                       "engine.scene_particles", "engine.wind", "engine.lighting.flicker",
                                       "engine.surface_fx"},  # (_check_behaviour_config's SurfaceFX check)
    "engine.project_ops_hd2d": {"engine.project_ops_base", "engine.project_ops_environment", "engine.player_identity",
                                "engine.project_context", "engine.hd2d.river", "engine.hd2d.settings",
                                "engine.hd2d.terrain", "engine.hd2d.scatter", "engine.hd2d.motion", "engine.hd2d.dof",
                                "engine.hd2d.post", "engine.hd2d.haze", "engine.hd2d.bloom", "engine.hd2d.backdrop",
                                "engine.hd2d.glb", "engine.paths", "engine.water"},
}
_OP_MODULES = sorted(f"engine.{info.name}" for info in pkgutil.iter_modules(engine.__path__)
                     if info.name.startswith("project_ops_"))
_IMPORT_CALLS = {"import_module", "__import__"}  # importlib.import_module("engine.x"), __import__("engine.x")


def _imported(source: str, package: str = "engine") -> set[str]:
    """Every module ``source`` (a module of ``package``) imports, anywhere: ``import x``, ``from x import y`` (``from
    engine import y``: engine.y), relative imports resolved against ``package``, and ``importlib.import_module`` /
    ``__import__`` called with a literal name."""
    found: set[str] = set()

    def resolve(level: int, module: str | None, names: list[str]) -> set[str]:
        parts = package.split(".")
        if level > len(parts):
            return {"." * level + (module or ",".join(names))}  # above the top package: never allowed
        base = ".".join(parts[:len(parts) - level + 1])
        if module is None:
            return {f"{base}.{name}" for name in names}
        return {f"{base}.{module}"}

    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            names = [alias.name for alias in node.names]
            if node.level:
                found |= resolve(node.level, node.module, names)
            elif node.module == "engine":  # ``from engine import project_context`` imports engine.project_context
                found |= {f"engine.{name}" for name in names}
            elif node.module:
                found.add(node.module)
        elif isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant) \
                and isinstance(node.args[0].value, str) and getattr(node.func, "attr", getattr(node.func, "id", None)) in _IMPORT_CALLS:
            name = node.args[0].value
            level = len(name) - len(name.lstrip("."))
            found |= resolve(level, name.lstrip(".") or None, []) if level else {name}
    return found


def _not_allowed(module: str, source: str) -> list[str]:
    """What ``module`` imports beyond its row of ``_ALLOWED_ENGINE_IMPORTS`` and the standard library."""
    imported = _imported(source)
    engine_names = {name for name in imported if name.split(".")[0] in ("engine", "mesh_cli", "mesh_net")}
    return sorted((engine_names - _ALLOWED_ENGINE_IMPORTS[module])
                  | {name for name in imported - engine_names if name.split(".")[0] not in sys.stdlib_module_names})


def _source(module: str) -> str:
    return Path(str(engine.__file__)).with_name(module.rsplit(".", 1)[1] + ".py").read_text(encoding="utf-8")


def test_the_op_modules_are_found() -> None:
    assert {"engine.project_ops_base", "engine.project_ops_environment", "engine.project_ops_hd2d"} <= set(_OP_MODULES)


@pytest.mark.parametrize("module", _OP_MODULES)
def test_each_op_module_imports_only_what_its_design_allows(module: str) -> None:
    assert module in _ALLOWED_ENGINE_IMPORTS, f"{module} has no row in _ALLOWED_ENGINE_IMPORTS: list what it may import"
    assert _not_allowed(module, _source(module)) == []


@pytest.mark.parametrize(("planted", "reported"), [
    ("from . import version", "engine.version"),
    ("from .hd2d import settings", "engine.hd2d"),
    ("from .. import anything", "..anything"),
    ("import importlib\nimportlib.import_module('engine.version')", "engine.version"),
    ("from importlib import import_module\nimport_module('.version', 'engine')", "engine.version"),
])
def test_a_planted_import_is_reported_however_it_is_written(planted: str, reported: str) -> None:
    """Relative imports and literal ``import_module`` calls count too (review #967 P2-1)."""
    source = _source("engine.project_ops_environment") + "\n\ndef _probe() -> None:\n" + "".join(
        f"    {line}\n" for line in planted.splitlines())
    assert _not_allowed("engine.project_ops_environment", source) == [reported]


def _pond(**config: object) -> dict:
    return {"id": "pond", "name": "Pond", "x": 0.0, "y": 0.0, "behaviours": ["WaterSurface"],
            "behaviour_config": {"WaterSurface": dict(config)}}


def test_a_change_that_raises_is_not_checked() -> None:
    """The context manager's guarantee: when the change itself raises, that error passes through unchanged and no
    check or water sync runs (a pond that blocks would otherwise be made solid)."""
    entity = _pond(preset="pond", walkable=False)
    before = copy.deepcopy(entity)
    boom = RuntimeError("the change failed")
    with pytest.raises(RuntimeError) as raised:
        with project_ops_environment._check_behaviour_config(entity, "WaterSurface"):
            raise boom
    assert raised.value is boom
    assert entity == before


def test_a_refused_setting_keeps_its_own_message_on_water_the_game_cant_read() -> None:
    """set_behaviour_param: the coercion's refusal is the error, not the existing config's unreadable water."""
    scene = {"name": "R", "schema_version": 1, "version": 1, "entities": [_pond(preset="nope")]}
    with pytest.raises(project_ops.OpError) as raised:
        project_ops.set_behaviour_param(scene, "pond", "WaterSurface", "width", "abc")
    assert str(raised.value) == "'width' needs a float, not 'abc'."
