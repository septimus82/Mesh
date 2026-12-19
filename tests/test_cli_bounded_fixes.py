"""Three CLI commands do what they say (TD2-S11: S9-D1, S9-D2, S9-D5 / S9b-D2).

- ``edit-scene --budget/--elite-cap/--allow-elites/--boss-reserve`` said "Successfully updated" and changed nothing
  (no plan action sets a scene's settings): now refused, named, with nothing written.
- ``polish --export-graph`` was a plain flag passed on as the output path: ``open(True)`` wrote the graph to the
  output and closed it, so nothing after it was printed and no file was made. It takes the PATH now; with no PATH the
  graph is printed.
- ``auto-wire-transitions`` exited 1 after a successful run: now 0, and 1 only when it fails.

Real ``mesh`` subprocesses (a closed output can't be seen in-process) on scaffolded projects.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from mesh_cli import write_guard
from mesh_cli.legacy.dispatch import build_parser
from tests.test_world_command_target import SCENES, WORLD, _project

pytestmark = pytest.mark.integration  # (subprocesses)

REPO = Path(__file__).resolve().parents[1]
START = f"{SCENES}/start.json"


def _mesh(cwd: Path, *argv: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "MESH_REPO_ROOT"}
    return subprocess.run([sys.executable, "-m", "mesh_cli", *argv], cwd=cwd, capture_output=True, text=True,
                          timeout=300, env={**env, "PYTHONPATH": str(REPO)})


def _snapshot(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*"))
            if p.is_file() and p.relative_to(root).as_posix() != ".mesh/owner.lock"}


@pytest.fixture
def game(tmp_path: Path) -> Path:
    return _project(tmp_path / "game", "Game")


# ------------------------------------------------------------------------------------------- edit-scene (S9-D1)
@pytest.mark.parametrize("option", [["--budget", "5"], ["--elite-cap", "2"], ["--allow-elites", "true"],
                                    ["--boss-reserve", "0.5"], ["--budget", "5", "--add-transition", START]])
def test_edit_scene_refuses_the_encounter_settings_it_cant_set(game: Path, option: list[str]) -> None:
    before = _snapshot(game)
    result = _mesh(game, "edit-scene", START, *option)
    assert result.returncode == 1, result.stdout
    assert f"can't set {option[0]}" in result.stdout and "nothing was changed" in result.stdout, result.stdout
    assert "Successfully" not in result.stdout
    assert _snapshot(game) == before  # (no scene change, no plan backup or history either)


def test_edit_scene_still_adds_a_transition(game: Path) -> None:
    result = _mesh(game, "edit-scene", START, "--add-transition", f"{SCENES}/annex.json", "--at", "5,6")
    assert result.returncode == 0 and "Successfully updated" in result.stdout, result.stdout
    scene = json.loads((game / START).read_text(encoding="utf-8"))
    assert any(e.get("behaviour_config", {}).get("SceneTransition", {}).get("target_scene") == f"{SCENES}/annex.json"
               and (e.get("x"), e.get("y")) == (5, 6) for e in scene["entities"])


# ---------------------------------------------------------------------------------------- polish --export-graph (S9-D2)
def test_polish_export_graph_writes_the_path_given(game: Path) -> None:
    result = _mesh(game, "polish", WORLD, "--export-graph", "world.dot")
    assert result.returncode == 0, result.stdout + result.stderr
    assert (game / "world.dot").read_text(encoding="utf-8").startswith("digraph")
    assert "Successfully polished" in result.stdout  # (the output is still open after the graph)


def test_polish_export_graph_with_no_path_prints_the_graph_and_goes_on(game: Path) -> None:
    before = _snapshot(game)
    result = _mesh(game, "polish", WORLD, "--export-graph")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "digraph" in result.stdout and "Successfully polished" in result.stdout, result.stdout
    assert _snapshot(game) == before  # (no file named "True" or anything else)


def test_the_write_guard_covers_the_graph_file(tmp_path: Path) -> None:
    def destinations(*extra: str) -> list[Path]:
        return write_guard.destinations(build_parser().parse_args(["polish", "w.json", *extra]))

    assert Path("g.dot") in destinations("--export-graph", "g.dot")
    assert destinations("--export-graph") == destinations() == [Path("w.json")]


# --------------------------------------------------------------------------- auto-wire-transitions (S9-D5 / S9b-D2)
@pytest.mark.parametrize("apply", [True, False])
def test_auto_wire_exits_0_when_it_succeeds(game: Path, apply: bool) -> None:
    result = _mesh(game, "auto-wire-transitions", WORLD, *(["--apply"] if apply else []))
    expected = "[AutoWire] Applied 1 changes." if apply else "[AutoWire] Found 1 changes (dry-run)."
    assert result.returncode == 0 and expected in result.stdout, result.stdout
    if apply:
        again = _mesh(game, "auto-wire-transitions", WORLD, "--apply")
        assert again.returncode == 0 and "[AutoWire] No changes needed." in again.stdout, again.stdout


def test_auto_wire_exits_1_when_it_fails(game: Path) -> None:
    result = _mesh(game, "auto-wire-transitions", "worlds/missing.json", "--apply")
    assert result.returncode == 1 and "[AutoWire] Error:" in result.stdout, result.stdout
