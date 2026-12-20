"""TD3-T3b: the one presentation clock's contract, by AST over engine/ and mesh_net/.

- Only two clocks are written: ``EnvironmentState.time`` (engine/environment.py, its only writer ``advance``) and the
  gameplay hour (engine/day_night.py). The scan finds every accumulation of the old clocks' names; at the T3b base
  it found eight files (water, motion, the weather layer, the footprints, the 2D flicker, the dead LightSource
  routine, day/night and the wind heard).
- Each loop advances it once a frame: the game's tick, Studio's edit view, the online client's frame; nothing else.

The behaviour is in tests/test_environment_clock.py (headless) and tests/test_environment_clock_gpu.py (hidden windows).
"""

from __future__ import annotations

import ast
import functools
from pathlib import Path

import pytest

pytestmark = [pytest.mark.integration]  # (parses every engine/ and mesh_net/ module: ~6 s; kept out of the fast tier)

REPO = Path(__file__).resolve().parents[1]
CLOCK_NAMES = {"time", "water_time", "motion_time", "_flicker_time", "_legacy_flicker_time", "_flicker_phase", "_hour"}


@functools.cache
def _sources() -> tuple[tuple[str, ast.AST], ...]:
    out = []
    for root in ("engine", "mesh_net"):
        for path in sorted((REPO / root).rglob("*.py")):
            out.append((path.relative_to(REPO).as_posix(), ast.parse(path.read_text(encoding="utf-8-sig"))))
    return tuple(out)


def _accumulations(tree: ast.AST) -> list[str]:
    """Each write of a clock's name that adds to it (``x.time += dt``, ``w.water_time = w.water_time + dt``)."""
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Assign, ast.AugAssign)):
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        adds = (isinstance(node, ast.AugAssign) and isinstance(node.op, ast.Add)) or any(
            isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add) for n in ast.walk(node.value))
        for target in targets:
            name = target.attr if isinstance(target, ast.Attribute) else getattr(target, "id", None)
            if name in CLOCK_NAMES and adds:
                found.append(f"{name}:{node.lineno}")
    return found


def test_two_clocks_are_kept_the_presentation_clock_and_the_day_night_hour() -> None:
    clocks = {rel: found for rel, tree in _sources() if (found := _accumulations(tree))}
    assert sorted(clocks) == ["engine/day_night.py", "engine/environment.py"], clocks
    assert [c.split(":")[0] for c in clocks["engine/environment.py"]] == ["time"], "one writer: advance"


def _advance_calls(tree: ast.AST) -> list[str]:
    """The functions (qualified names) that call ``engine.environment.advance``, once per call."""
    aliases = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
               and n.module == "engine.environment" for a in n.names if a.name == "advance"}
    modules = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module == "engine"
               for a in n.names if a.name == "environment"}
    calls: list[str] = []

    def walk(node: ast.AST, scope: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                walk(child, f"{scope}.{child.name}".lstrip("."))
                continue
            if isinstance(child, ast.Call):
                f = child.func
                if (isinstance(f, ast.Name) and f.id in aliases) or (
                        isinstance(f, ast.Attribute) and f.attr == "advance" and isinstance(f.value, ast.Name)
                        and f.value.id in modules):
                    calls.append(scope)
            walk(child, scope)

    walk(tree, "")
    return calls


def test_each_loop_advances_the_clock_once_a_frame_and_nothing_else_does() -> None:
    calls = sorted(f"{rel}::{scope}" for rel, tree in _sources() for scope in _advance_calls(tree))
    assert calls == ["engine/game_runtime/tick.py::on_update",
                     "engine/studio.py::Studio.on_update",
                     "engine/surface_fx.py::advance",  # (the old name's compatibility shim, until TD4; no engine caller)
                     "mesh_net/scene_client.py::SceneView.draw"], calls
    shim_callers = [rel for rel, tree in _sources() for n in ast.walk(tree)
                    if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "advance"
                    and isinstance(n.func.value, ast.Name) and n.func.value.id in {"surface_fx", "fx"}]
    assert not shim_callers, shim_callers
