"""G3 items 25 to 27: `mesh new-behaviour`, `mesh new-scene` and `mesh wizard` in a project made by `mesh new` (real subprocesses)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from engine.project_scaffold import create_project

pytestmark = pytest.mark.integration  # (subprocesses)

REPO = Path(__file__).resolve().parents[1]


def _mesh(cwd: Path, *argv: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "MESH_REPO_ROOT"}
    return subprocess.run([sys.executable, "-m", "mesh_cli", *argv], cwd=cwd, capture_output=True, text=True,
                          timeout=300, env={**env, "PYTHONPATH": str(REPO)})


@pytest.fixture
def game(tmp_path: Path) -> Path:
    create_project(tmp_path / "game", "game")
    return tmp_path / "game"


def _files(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*"))
            if p.is_file() and p.relative_to(root).as_posix() != ".mesh/owner.lock"}


def test_new_behaviour_in_a_project_fails_and_says_where_a_games_behaviours_go(game: Path) -> None:  # item 25
    before = _files(game)
    done = _mesh(game, "new-behaviour", "Foo")
    assert done.returncode == 1 and "Created behaviour" not in done.stdout, done.stdout
    assert "mods/" in done.stdout
    assert _files(game) == before  # (nothing made, the index included)


@pytest.mark.parametrize("template", ["topdown", "dialogue-playground"])
def test_new_scene_has_the_projects_own_player(game: Path, template: str) -> None:  # item 26
    done = _mesh(game, "new-scene", "cave", "--template", template)
    assert done.returncode == 0, done.stdout
    room = json.loads((game / "scenes" / "cave.json").read_text(encoding="utf-8"))
    players = [e for e in room["entities"] if e.get("tag") == "player" or e.get("prefab_id") == "player"]
    assert len(players) == 1 and players[0].get("prefab_id") == "player", players  # (the shared player, with its health)
    prefabs = json.loads((game / "assets" / "prefabs.json").read_text(encoding="utf-8"))
    assert "Health" in json.dumps(next(p for p in prefabs if p.get("id") == "player"))


def test_wizard_new_region_keeps_its_difficulty_and_encounter_set(game: Path) -> None:  # item 27
    done = _mesh(game, "wizard", "new-region", "--name", "Cavern", "--difficulty", "hard", "--encounter-set", "ruins_set",
                 "--dry-run", "--plan", "plan.json")
    assert done.returncode == 0, done.stdout
    plan = json.loads((game / "plan.json").read_text(encoding="utf-8"))
    rooms = [a["args"] for a in plan["actions"] if a["type"] == "create_scene"]
    assert rooms and all(r["difficulty"] == "hard" and r["encounter_set"] == "ruins_set" for r in rooms), rooms
