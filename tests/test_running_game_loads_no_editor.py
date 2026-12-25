"""TD4-L-c: a running game loads none of the legacy editor, after its first frames and by its real entry points: its own
main.py, ``mesh play``, and an exported game with the engine in its bundle. The static and import-time ratchets
(tests/test_layer_boundaries.py) can't see this: before, `import engine.game` could load nothing of it and every window
still built it.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

import engine.optional_arcade as optional_arcade
from tests.test_layer_boundaries import GAME_IMPORT_GROUPS, _matches, _subsystem_of

REPO = Path(__file__).resolve().parents[1]
pytestmark = [pytest.mark.integration, pytest.mark.skipif(
    os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
    reason="real-GPU window test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)")]

# What a game may load of GAME_IMPORT_GROUPS' "legacy_editor": the debug paint, select and palette modes' state. Lower only.
MODES = {"engine.entity_paint_mode", "engine.entity_select_mode", "engine.palette_mode", "engine.tile_paint_mode"}
# `mesh play` has the Ctrl+F1 debug palette too.
DEBUG_PALETTE = {"engine.command_palette_controller", "engine.command_palette_preview", "engine.command_palette_registry_defs",
                 "engine.macro_specs"}
# The other modules tooling/subsystems.json gives to legacy_editor: overlays of the same developer tools, and the editor's
# chat panel, whose text helpers the game's dialogue box borrows (A-11).
TOOL_OVERLAYS = {"engine.ui_overlays.command_palette", "engine.ui_overlays.editors", "engine.ui_overlays.providers",
                 "engine.ui_overlays.ai_chat_overlay"}


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    from engine.project_scaffold import create_project

    root = tmp_path_factory.mktemp("running_game") / "game"
    create_project(root, "Game", template_id="adventure")
    return root


def _run(cwd: Path, how: str, engine_root: Path, **asked: str) -> dict[str, Any]:
    env = {**os.environ, "PYTHONPATH": str(engine_root), "MESH_STUDIO_NO_AI_BRIDGE": "1"}
    for name in ("MESH_LEGACY_EDITOR", "MESH_REPO_ROOT"):  # (a player's or a developer's shell)
        env.pop(name, None)
    env.update(asked)
    done = subprocess.run([sys.executable, str(REPO / "tests" / "_running_game_probe.py"), str(REPO), how], cwd=cwd, env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, check=False)
    lines = [line for line in done.stdout.splitlines() if line.startswith("LOADED ")]
    assert done.returncode == 0 and lines, f"the game didn't run (exit {done.returncode}):\n{done.stdout[-2000:]}\n{done.stderr[-3000:]}"
    said = dict(json.loads(lines[0][len("LOADED "):]))
    assert Path(said["engine"]).resolve().is_relative_to(engine_root.resolve()), said["engine"]
    return said


def _check(said: dict[str, Any], allowed: set[str]) -> None:
    assert said["editor"] is False
    owner = _subsystem_of()
    loaded = {m for m in said["modules"] if _matches(m, GAME_IMPORT_GROUPS["legacy_editor"]) or owner.get(m) == "legacy_editor"}
    assert loaded == allowed, (f"new in a running game: {sorted(loaded - allowed)} (import it where the editor or the tool is "
                               f"used); no longer loaded: {sorted(allowed - loaded)} (take it off the list here)")


def test_a_game_run_by_its_own_main_py(project: Path) -> None:
    _check(_run(project, "main", REPO), MODES | TOOL_OVERLAYS)


def test_mesh_play(project: Path) -> None:
    _check(_run(project, "play", REPO), MODES | TOOL_OVERLAYS | DEBUG_PALETTE)


def test_mesh_studio(project: Path) -> None:
    """``mesh edit`` on a project with a world file opens Mesh Studio, which uses none of the legacy editor (the launch
    decides before the window is made): it builds none, and editing, Play and Stop load only the tools a play-test has
    (``mesh play``'s)."""
    _check(_run(project, "studio", REPO), MODES | TOOL_OVERLAYS | DEBUG_PALETTE)


def test_the_legacy_editor_still_opens_when_asked_for_by_name(project: Path) -> None:
    said = _run(project, "legacy", REPO, MESH_LEGACY_EDITOR="1")
    assert said["editor"] is True and "engine.editor.extension" in said["modules"]


def test_the_legacy_editor_still_opens_on_a_project_without_a_world(project: Path, tmp_path: Path) -> None:
    import shutil

    bare = tmp_path / "no_world"
    shutil.copytree(project, bare, ignore=shutil.ignore_patterns(".mesh"))
    config = json.loads((bare / "config.json").read_text(encoding="utf-8"))
    config["world_file"] = None
    (bare / "config.json").write_text(json.dumps(config), encoding="utf-8")
    said = _run(bare, "noworld", REPO)
    assert said["editor"] is True and "engine.editor.extension" in said["modules"]


def test_an_exported_game(project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from mesh_cli.main import main

    monkeypatch.chdir(project)
    out = tmp_path / "bundle"
    assert main(["export", "build", "--out", str(out)]) == 0
    _check(_run(out, "main", out), MODES | TOOL_OVERLAYS)
