"""What importing a core module loads, in a fresh interpreter (TD3-T3f): the layer ratchet sees the import graph; this
sees the imports that really run. Integration lane: each case starts a Python process."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = [pytest.mark.integration]

REPO = Path(__file__).resolve().parents[1]

_CODE = """
import sys
{statements}
import engine
print(engine.__file__)
print("\\n".join(sorted(m for m in sys.modules if m.startswith(("engine.", "mesh_cli", "mesh_net")))))
"""


def _loaded(statements: str) -> list[str]:
    """The engine/mesh_cli/mesh_net modules ``statements`` load, from this checkout (not an installed copy)."""
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(REPO), os.environ.get("PYTHONPATH", "")])}
    done = subprocess.run([sys.executable, "-c", _CODE.format(statements=statements)], capture_output=True, text=True,
                          timeout=120, cwd=REPO, env=env)
    assert done.returncode == 0, done.stdout + done.stderr
    first, *loaded = done.stdout.splitlines()
    assert Path(first).resolve().is_relative_to(REPO), f"engine came from {first}, not {REPO}"
    return loaded


def test_logging_loads_no_editor_overlay_or_behaviour() -> None:
    """A-12: engine.singletons (which log_utils imports for log-once) resets and reports only what it owns, so logging
    and the registry's reset no longer pull in the legacy editor, the overlays or the behaviours."""
    statements = ("import engine.log_utils, engine.singletons\n"
                  "engine.singletons.reset_registry_for_tests()\n"
                  "engine.singletons.get_registry().snapshot_singletons()")
    bad = [m for m in _loaded(statements)
           if m.startswith(("engine.editor", "engine.ui_overlays", "engine.behaviours"))]
    assert not bad, f"import engine.log_utils loads {bad}"
