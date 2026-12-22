"""TD4-M1: the console's `reload_behaviours` (``reload_behaviour_modules``) reloads the engine's behaviour modules and
rebuilds the registry. Audit defect 3: a behaviour a project's mod registered stays (its module isn't reloaded, so
nothing would register it again). D1: every built-in is still registered afterwards, in the same registry (the reload
re-ran registry.py mid-loop: 72 built-ins became 16). In a child process: the reload gives this one new classes."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = [pytest.mark.integration]

_MOD_PROBE = """
import engine.behaviours.registry as registry
from engine.behaviours import load_builtin_behaviours
from engine.behaviours.base import Behaviour

load_builtin_behaviours()
Probe = registry.register_behaviour("ModProbe", description="a mod's")(
    type("Probe", (Behaviour,), {"__module__": "mods.probe.main"}))
registry.reload_behaviour_modules()
print(registry.BEHAVIOUR_REGISTRY.get("ModProbe") is Probe, registry.get_behaviour_info("modprobe").description)
"""

_BUILTINS_PROBE = """
import engine.behaviours.base as base
import engine.behaviours.registry as registry
from engine.behaviours import load_builtin_behaviours

load_builtin_behaviours()
table, before = registry.BEHAVIOUR_REGISTRY, set(registry.BEHAVIOUR_REGISTRY)
registry.reload_behaviour_modules()
print(len(before), len(table), set(table) == before, registry.BEHAVIOUR_REGISTRY is table,
      registry.AUTHORED_PARAMS is base.AUTHORED_PARAMS and registry.Behaviour is base.Behaviour)
"""


def _run(probe: str) -> list[str]:
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": str(root)}
    out = subprocess.run([sys.executable, "-c", probe], cwd=root, env=env, capture_output=True, text=True, timeout=180)
    assert out.returncode == 0, out.stdout + out.stderr
    return out.stdout.split()


def test_reloading_behaviours_keeps_a_mod_s_behaviour() -> None:
    assert _run(_MOD_PROBE) == ["True", "a", "mod's"]


def test_reloading_behaviours_keeps_every_built_in_in_the_same_registry() -> None:
    count, after, same_names, same_table, one_base = _run(_BUILTINS_PROBE)
    assert int(count) > 60 and (after, same_names, same_table, one_base) == (count, "True", "True", "True"), \
        (count, after, same_names, same_table, one_base)
