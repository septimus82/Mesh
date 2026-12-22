"""TD4-M1 (mods audit defect 3): the console's `reload_behaviours` reloads the engine's behaviour modules and rebuilds
the registry; a behaviour a project's mod registered stays (its module isn't reloaded, so nothing would register it
again). In a child process: reloading the engine's behaviour modules would give this one new classes. (The registry
is read through its module: the reload re-runs registry.py too, so a dict imported by name before it is a stale one.)"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = [pytest.mark.integration]

_PROBE = """
import engine.behaviours.registry as registry
from engine.behaviours import load_builtin_behaviours
from engine.behaviours.base import Behaviour

load_builtin_behaviours()
Probe = registry.register_behaviour("ModProbe", description="a mod's")(
    type("Probe", (Behaviour,), {"__module__": "mods.probe.main"}))
registry.reload_behaviour_modules()
print(registry.BEHAVIOUR_REGISTRY.get("ModProbe") is Probe, registry.get_behaviour_info("modprobe").description)
"""


def test_reloading_behaviours_keeps_a_mod_s_behaviour() -> None:
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": str(root)}
    out = subprocess.run([sys.executable, "-c", _PROBE], cwd=root, env=env, capture_output=True, text=True,
                         timeout=180)
    assert out.stdout.split() == ["True", "a", "mod's"], out.stdout + out.stderr
