"""An exported game, on its own engine in its own process: F5 saves, F9 loads, and F6 does nothing (owner decision
2026-12-25). tests/test_f6_by_launch.py holds the launch modes and the game-bound F6 in one process."""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import engine.optional_arcade as optional_arcade

pytestmark = [pytest.mark.e2e,
              pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")]

REPO = Path(__file__).resolve().parents[1]
DRIVER = Path(__file__).resolve().parent / "_export_keys_driver.py"
HIDDEN = REPO / "tooling" / "hidden_windows.py"


def _mesh(*argv: str) -> int:
    from mesh_cli.main import main as mesh

    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return int(mesh(list(argv)))


@contextlib.contextmanager
def _in_folder(folder: Path) -> Iterator[None]:
    from engine.paths import reset_path_caches

    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("MESH_REPO_ROOT", raising=False)
        mp.chdir(folder)
        reset_path_caches()
        try:
            yield
        finally:
            reset_path_caches()


def test_in_an_exported_game_f9_loads_and_f6_does_nothing(tmp_path: Path) -> None:
    assert _mesh("new", "game", "--template", "starter", "--dest", str(tmp_path)) == 0
    root = tmp_path / "game"
    with _in_folder(root):
        assert _mesh("export", "build", "--deterministic") == 0
    bundle = root / "dist" / "bundle"
    home = tmp_path / "home"
    env = {k: v for k, v in os.environ.items() if not k.startswith("MESH_") and k != "PYTHONPATH"}
    for var in ("APPDATA", "XDG_DATA_HOME", "XDG_CONFIG_HOME"):
        env[var] = str(home)
    env["MESH_USER_DATA_HOME"] = str(home)
    env["MESH_USER_DIR"] = str(home / "Mesh")
    (tmp_path / "elsewhere").mkdir()
    proc = subprocess.run([sys.executable, "-I", "-B", str(DRIVER), str(bundle), str(HIDDEN)], cwd=tmp_path / "elsewhere",
                          env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=420)
    line = next((x for x in reversed(proc.stdout.splitlines()) if x.startswith("MESH-KEYS ")), None)
    assert line is not None, f"the game crashed (exit {proc.returncode}):\n{(proc.stdout + proc.stderr)[-4000:]}"
    facts: dict[str, Any] = json.loads(line[len("MESH-KEYS "):])
    assert "error" not in facts, facts["error"]
    assert str(bundle) in facts["engine"], "the bundle's own engine ran"
    assert facts["launch_mode"] is None
    assert facts["after_f6"] is False and facts["after_f9"] is True
