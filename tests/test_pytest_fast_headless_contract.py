from __future__ import annotations

import functools
import importlib.abc
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from tests._typing import as_any

REPO = Path(__file__).resolve().parents[1]


class ArcadeBlocker(importlib.abc.MetaPathFinder):
    """Block any import starting with 'arcade' to simulate headless envs."""

    def find_spec(self, fullname, path=None, target=None):  # noqa: ANN001
        if fullname == "arcade" or fullname.startswith("arcade."):
            raise ModuleNotFoundError(f"Arcade blocked for headless fast tests: {fullname}")
        return None


def run_headless_path(tmp_path: Path) -> None:
    """The fast tooling path in an interpreter where arcade can't be imported (installed by the caller)."""
    from engine.tooling import content_contract, validate_all
    from mesh_cli.main import create_parser

    create_parser()
    import mesh_cli.release_contract  # noqa: F401

    # With arcade blocked, the CLI imports install the headless stub (mesh_cli/headless_arcade.py).
    arcade_mod = sys.modules.get("arcade")
    assert arcade_mod is not None, "the fast headless path installed no arcade stub"
    assert getattr(arcade_mod, "__mesh_headless_stub__", False)

    class _SpriteList(list):
        def __init__(self, *args: object, **kwargs: object) -> None:
            raise AssertionError("SpriteList should not be instantiated in fast headless path")

    as_any(arcade_mod).SpriteList = _SpriteList

    scene_path = tmp_path / "headless_scene.json"
    scene_path.write_text('{"name":"Headless","entities":[]}', encoding="utf-8")

    rc = validate_all.main([scene_path.as_posix(), "--strict", "--schema-strict"])
    assert rc == 0

    assert content_contract is not None
    assert "arcade.gl" not in sys.modules


# (a fresh interpreter: in a test session mesh_cli and the engine are usually imported already, with the real arcade,
# so blocking arcade in-process installed no stub and the checks above never ran)
_PROBE = """
import sys
from pathlib import Path
from tests.test_pytest_fast_headless_contract import ArcadeBlocker, run_headless_path
sys.meta_path.insert(0, ArcadeBlocker())
run_headless_path(Path(sys.argv[1]))
"""


@functools.cache  # (tests/test_fast_suite_no_arcade_requirement.py asks for the same run: one interpreter, not two)
def _probe_run() -> "subprocess.CompletedProcess[str]":
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, (str(REPO), os.environ.get("PYTHONPATH"))))}
    with tempfile.TemporaryDirectory() as folder:
        return subprocess.run([sys.executable, "-W", "error", "-c", _PROBE, folder], cwd=REPO, env=env,
                              capture_output=True, text=True, timeout=300)


@pytest.mark.fast
def test_pytest_fast_headless_contract() -> None:
    proc = _probe_run()
    assert proc.returncode == 0, (proc.stdout + proc.stderr)[-4000:]
