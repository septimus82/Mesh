"""TD2-S12b: CLI follow-ups (FOLLOWUPS.md: S11-F1, the polish graph nit).

- ``polish <world> --export-graph nodir/g.dot`` printed an ERROR, then "Successfully polished world", and exited 0 with
  no file. A graph it can't write now fails the command (exit 1) after the polish result is reported; build-demo makes
  ``dist/`` before it asks for ``dist/demo_world.dot``, so its flow is unchanged.
- ``polish <scene> --export-graph x.dot`` ignored the option silently: graphs are only made for worlds. It says so.

Real ``mesh`` subprocesses on scaffolded projects, as ``tests/test_cli_bounded_fixes.py``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from engine.tooling import build_demo_command
from tests.test_cli_bounded_fixes import START, _mesh, _snapshot
from tests.test_world_command_target import WORLD, _project
from tests.utils.args_factory import make_build_demo_args

pytestmark = pytest.mark.integration  # (subprocesses)


@pytest.fixture
def game(tmp_path: Path) -> Path:
    return _project(tmp_path / "game", "Game")


# --------------------------------------------------------------------------------- polish --export-graph (S11-F1)
def test_polish_fails_when_it_cant_write_the_graph(game: Path) -> None:
    result = _mesh(game, "polish", WORLD, "--export-graph", "nodir/g.dot")
    out = result.stdout
    assert result.returncode == 1, out + result.stderr
    assert "Successfully polished world" in out, out  # (the polish itself is reported, then the failure)
    assert out.index("Successfully polished world") < out.index("the graph wasn't written to nodir/g.dot"), out
    assert not (game / "nodir").exists()


def test_polish_still_exits_0_when_the_graph_is_written(game: Path) -> None:
    result = _mesh(game, "polish", WORLD, "--export-graph", "g.dot")
    assert result.returncode == 0, result.stdout + result.stderr
    assert (game / "g.dot").read_text(encoding="utf-8").startswith("digraph")


def test_build_demo_makes_dist_before_polish_writes_its_graph(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    seen: dict[str, Any] = {}

    def polish(world: str, **kwargs: Any) -> int:
        seen.update(kwargs, dist=Path("dist").is_dir())
        return 0

    # (built before the stand-ins: building the parser imports every command module, and a module first imported
    # under a patch keeps the stand-in for good: `from engine.config import load_config` and the like)
    args = make_build_demo_args(strict_audit=False, diff_from=None)
    stats = {"unused_assets_count": 0, "unused_prefabs_count": 0, "unused_items_count": 0, "unused_quests_count": 0}
    policy = {"ignore": [], "allow_packs": [], **{k.replace("_count", "").replace("unused", "max_unused"): 0
                                                   for k in stats}}
    with patch("engine.tooling.check.run_check", return_value=True), \
            patch("engine.config.load_config", return_value=MagicMock(audit_policy=policy)), \
            patch("engine.content_audit.audit_world", return_value={"stats": stats}), \
            patch("engine.content_lock.build_lock", return_value={"packs": []}), \
            patch("engine.content_lock.compute_content_fingerprint", return_value="abc123def4567890"), \
            patch("engine.content_lock.write_lock"), patch("engine.tooling.polish.main", side_effect=polish), \
            patch("shutil.copytree"), patch("shutil.copy"), \
            patch("engine.tooling.build_demo_command.json_io.write_json_atomic"):
        assert build_demo_command.handle_build_demo(args) == 0
    assert seen == {"compact_scenes": True, "export_graph_path": "dist/demo_world.dot", "dist": True}


# ------------------------------------------------------------------------------- polish <scene> --export-graph (nit)
def test_polish_says_a_scene_gets_no_graph(game: Path) -> None:
    result = _mesh(game, "polish", START, "--export-graph", "x.dot")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "--export-graph is for worlds" in result.stdout and "no graph is made" in result.stdout, result.stdout
    assert not (game / "x.dot").exists()


def test_polish_of_a_scene_without_the_option_says_nothing_of_graphs(game: Path) -> None:
    before = _snapshot(game)
    result = _mesh(game, "polish", START)
    assert result.returncode == 0 and "graph" not in result.stdout, result.stdout
    assert set(_snapshot(game)) == set(before)
