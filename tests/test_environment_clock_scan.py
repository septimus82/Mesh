"""TD3-T3b: the one presentation clock's contract, by AST.

- **No second clock.** In the modules where the eight clocks lived and the loops that drive them, every write that adds
  to persistent state (an attribute, a subscript or a global) is found by its shape, not its name: ``x += ...``,
  ``x -= ...``, ``x = <x, or getattr(obj, "x"), in a sum>``, or ``x = <a sum with the frame step>`` (an accumulation
  read through a property, as the old ``advance_motion`` did). One is a time accumulation when what it adds uses the
  frame step (a ``dt`` / ``delta_time`` parameter, or a local made from one) or a fractional constant (``1 / 60``,
  ``0.016``). Each one found must be listed with its reason: CLOCKS, the presentation clock (``environment.advance``),
  the day/night hour (gameplay, owner Q1); NOT_CLOCKS, a few timers and distances that are not a clock.
  Not caught (ceiling): an integer frame counter (``+= 1``) turned into time elsewhere.
- **One advance per loop.** The game's tick, Studio's edit view and the online client's frame each call
  ``engine.environment.advance`` once, whatever the import's spelling; nothing else calls it.

The behaviour is in tests/test_environment_clock.py (headless) and tests/test_environment_clock_gpu.py (hidden windows).
At the T3b base the accumulation scan finds the eight clocks this slice merged.
"""

from __future__ import annotations

import ast
import functools
from collections.abc import Iterator
from pathlib import Path

import pytest

pytestmark = [pytest.mark.integration]  # (parses every engine/ and mesh_net/ module: ~6 s; kept out of the fast tier)

REPO = Path(__file__).resolve().parents[1]
# where the clocks lived (water, motion, weather, footprints, 2D flicker, LightSource, day/night, the wind heard), the
# effects beside them, and the three loops that drive them
SCOPE = ("engine/environment.py", "engine/water.py", "engine/scene_particles.py", "engine/surface_fx.py",
         "engine/fire.py", "engine/wind.py", "engine/day_night.py", "engine/sound_emitters.py",
         "engine/studio_hd2d.py", "engine/studio_models.py", "engine/studio.py", "engine/studio_routes.py",
         "engine/studio_brush.py", "engine/studio_lighting.py", "engine/behaviours/light_source.py",
         "engine/lighting/", "engine/hd2d/", "engine/game_runtime/", "mesh_net/scene_client.py")
STEP_PARAMS = {"dt", "delta_time", "delta", "elapsed", "frame_dt", "delta_seconds", "dt_s"}
CLOCKS = {
    "engine/environment.py::advance::environment_of(window).time": "the presentation clock: its one writer",
    "engine/day_night.py::DayNightCycle.update::self._hour": "the day/night hour: gameplay, saved and held (owner Q1)",
}
NOT_CLOCKS = {
    "engine/hd2d/route.py::FloorRoute.update::self._waiting": "an NPC route's wait countdown (gameplay), not drawn",
    "engine/hd2d/route.py::FloorRoute.update::self._retry": "a stranded NPC's retry countdown (gameplay), not drawn",
    "engine/hd2d/route.py::FloorRoute.update::self._clock": "an NPC route's waiting time for its points with no way (gameplay), not drawn",
    "engine/hd2d/search.py::Planner.tick::self.store": "a budget of checks filled by game time: a count of work, not a time",
    "engine/hd2d/route.py::FloorRoute._walk_out::self._stuck": "an NPC's no-headway timer (gameplay), not drawn",
    "engine/hd2d/route.py::FloorRoute.update::self._stuck": "an NPC's blocked timer (gameplay), not drawn",
    "engine/studio_hd2d.py::Hd2dView.turn::self.camera.yaw": "the edit camera's turn: an angle, not a time",
    "engine/studio_hd2d.py::Hd2dView.tilt::self.camera.pitch": "the edit camera's tilt: an angle, not a time",
    "engine/surface_fx.py::StepClock.advance::self.travelled": "the distance walked since the last footstep, not a time",
    "engine/sound_emitters.py::_behind_walls::live.occlusion": "a sound's muffling eased toward its goal: a level",
    "engine/studio.py::Studio.on_update::self.cam[0]": "the edit camera's pan: a distance, not a time",
    "engine/studio.py::Studio.on_update::self.cam[1]": "the edit camera's pan: a distance, not a time",
    "engine/studio.py::Studio.on_mouse_drag::self.cam[0]": "the edit camera's drag: a distance, not a time",
    "engine/studio.py::Studio.on_mouse_drag::self.cam[1]": "the edit camera's drag: a distance, not a time",
    "mesh_net/scene_client.py::SceneView.sync::self.flashes[enemy]": "an enemy's hit-flash countdown, per event",
    "mesh_net/scene_client.py::SceneView.sync::entry[1]": "a hit mark's life countdown, per event",
}
ALLOWED = {**CLOCKS, **NOT_CLOCKS}


@functools.cache
def _sources() -> tuple[tuple[str, ast.AST], ...]:
    out = []
    for root in ("engine", "mesh_net"):
        for path in sorted((REPO / root).rglob("*.py")):
            out.append((path.relative_to(REPO).as_posix(), ast.parse(path.read_text(encoding="utf-8-sig"))))
    return tuple(out)


@pytest.fixture(scope="module", autouse=True)
def _parsed_sources_end_with_the_module() -> Iterator[None]:
    yield
    _sources.cache_clear()  # (2.6 million objects, which every garbage collection after this file would walk)


def _in_scope(rel: str) -> bool:
    return any(rel == s or (s.endswith("/") and rel.startswith(s)) for s in SCOPE)


def _dotted(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f"{base}.{node.attr}" if base else None
    if isinstance(node, ast.Subscript):
        base = _dotted(node.value)
        return f"{base}[{ast.unparse(node.slice)}]" if base else None
    if isinstance(node, ast.Call):
        return ast.unparse(node)
    return None


def _reads(expr: ast.AST, key: str) -> bool:
    """Whether ``expr`` reads ``key`` (``w.t``), also as ``getattr(w, "t", ...)``."""
    for n in ast.walk(expr):
        if _dotted(n) == key:
            return True
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "getattr" and len(n.args) >= 2
                and isinstance(n.args[1], ast.Constant) and f"{_dotted(n.args[0])}.{n.args[1].value}" == key):
            return True
    return False


def _time_like(added: ast.AST, steps: set[str]) -> bool:
    return any((isinstance(n, ast.Name) and n.id in steps)
               or (isinstance(n, ast.Constant) and isinstance(n.value, float))
               or (isinstance(n, ast.BinOp) and isinstance(n.op, ast.Div)) for n in ast.walk(added))


def _function_accumulations(rel: str, fn: ast.FunctionDef | ast.AsyncFunctionDef, scope: str) -> list[str]:
    a = fn.args
    steps = {p.arg for p in a.posonlyargs + a.args + a.kwonlyargs if p.arg in STEP_PARAMS}
    globals_ = {name for s in ast.walk(fn) if isinstance(s, ast.Global) for name in s.names}
    for node in ast.walk(fn):  # locals made from the step (``dt = max(0.0, float(dt))``, ``step = dt * rate``)
        if (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                and any(isinstance(n, ast.Name) and n.id in steps for n in ast.walk(node.value))):
            steps.add(node.targets[0].id)
    found = []
    for node in ast.walk(fn):
        if isinstance(node, ast.AugAssign) and isinstance(node.op, (ast.Add, ast.Sub)):
            target, added = node.target, node.value
        elif (isinstance(node, ast.Assign) and len(node.targets) == 1
              and any(isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Sub)) for n in ast.walk(node.value))):
            target, added = node.targets[0], node.value
            key = _dotted(target)
            steps_added = any(isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Sub))
                              and any(isinstance(m, ast.Name) and m.id in steps for m in ast.walk(n))
                              for n in ast.walk(added))
            if key is None or not (_reads(added, key) or steps_added):  # (``x = x + 1/60``; ``x = y.prop + dt``)
                continue
        else:
            continue
        persistent = isinstance(target, (ast.Attribute, ast.Subscript)) or (
            isinstance(target, ast.Name) and target.id in globals_)
        if persistent and _time_like(added, steps):
            found.append(f"{rel}::{scope}::{_dotted(target)}")
    return found


def _accumulations(rel: str, tree: ast.AST) -> list[str]:
    found: list[str] = []

    def walk(node: ast.AST, scope: str) -> None:
        for child in ast.iter_child_nodes(node):
            inner = f"{scope}.{getattr(child, 'name', '')}".lstrip(".")
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                found.extend(_function_accumulations(rel, child, inner))
                walk(child, inner)
            elif isinstance(child, ast.ClassDef):
                walk(child, inner)
            else:
                walk(child, scope)

    walk(tree, "")
    return found


def test_the_scope_still_names_real_modules() -> None:
    rels = [rel for rel, _tree in _sources()]
    assert all(any(_in_scope(rel) and rel.startswith(s) for rel in rels) for s in SCOPE), SCOPE


def test_two_clocks_are_kept_the_presentation_clock_and_the_day_night_hour() -> None:
    found = sorted({a for rel, tree in _sources() if _in_scope(rel) for a in _accumulations(rel, tree)})
    unexplained = [a for a in found if a not in ALLOWED]
    assert not unexplained, ("a time accumulation outside engine.environment: read environment_of(window).time or "
                             f"room_time instead of keeping a clock (or add it to ALLOWED with its reason): {unexplained}")
    stale = sorted(set(ALLOWED) - set(found))
    assert not stale, f"no longer found: remove from ALLOWED: {stale}"
    assert sorted(a for a in found if a in CLOCKS) == sorted(CLOCKS)


def _advance_calls(tree: ast.AST) -> list[str]:
    """The functions (qualified names) that call ``engine.environment.advance``, once per call, however imported:
    ``from engine.environment import advance [as x]``, ``from engine import environment [as x]``,
    ``import engine.environment [as x]``."""
    names: set[str] = set()
    modules: set[str] = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom) and n.module == "engine.environment":
            names |= {a.asname or a.name for a in n.names if a.name == "advance"}
        elif isinstance(n, ast.ImportFrom) and n.module == "engine":
            modules |= {a.asname or a.name for a in n.names if a.name == "environment"}
        elif isinstance(n, ast.Import):
            modules |= {a.asname or a.name for a in n.names if a.name == "engine.environment"}
    callees = names | {f"{m}.advance" for m in modules}
    calls: list[str] = []

    def walk(node: ast.AST, scope: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                walk(child, f"{scope}.{child.name}".lstrip("."))
                continue
            if isinstance(child, ast.Call) and _dotted(child.func) in callees:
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
