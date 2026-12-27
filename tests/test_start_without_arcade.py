"""#918: a game whose arcade or pyglet can't be loaded says so and exits with status 1, on every way a player starts one.

The engine has a stand-in for arcade, for tests and tools that open no window. A game started on it "ran" and ended at once,
with status 0 and without a word. Real processes with the import really blocked (tests/_blocked_start_driver.py, which
makes windows hidden, sound silent and the message box a fake first, and asserts it): pythonw on Windows, where the box
is the only sign, a console elsewhere."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

import engine.startup_errors as se

pytestmark = [pytest.mark.integration]

REPO = Path(__file__).resolve().parents[1]
PYTHONW = Path(sys.executable).with_name("pythonw.exe")
WINDOWED = sys.platform == "win32" and PYTHONW.exists()
# A project's main.py from before set_game_dpi_mode, start_game and player_window.
OLD_MAIN = """import os
os.chdir(os.path.dirname(os.path.abspath(__file__)))
from engine.config import load_config
from engine.game import GameWindow
config = load_config()
window = GameWindow(width=config.width, height=config.height, title=config.title, config=config)
window.load_scene(config.start_scene)
window.run()
"""


@pytest.fixture(scope="module")
def games(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """What each way of starting runs: ``play`` is the project's folder, the others a main.py."""
    from engine.project_scaffold import create_project
    from engine.tooling.export_bundle import build_bundle

    base = tmp_path_factory.mktemp("no_arcade")
    game, bundle = base / "My Game", base / "Exported Game"
    create_project(game, "My Game", template_id="hd2d_rpg")
    build_bundle(game, bundle)
    old = base / "Old Game"
    create_project(old, "Old Game", template_id="blank")
    (old / "main.py").write_text(OLD_MAIN, encoding="utf-8")
    return {"project main.py": game / "main.py", "exported game": bundle / "main.py", "old main.py": old / "main.py",
            "Mesh's main.py": REPO / "main.py", "mesh play": game}


def _start(games: dict[str, Path], way: str, blocked: str, tmp_path: Path, exe: Path) -> tuple[int, dict[str, Any], str]:
    target = games[way]
    drop = ("MESH_AUTOMATION", se.NO_DIALOG, *se._HEADLESS_VARS)
    env = {k: v for k, v in os.environ.items() if not (k.startswith("PYTEST_") or k in drop)}
    env.update(MESH_USER_DIR=str(tmp_path / "user"), MESH_USER_DATA_HOME=str(tmp_path / "home"),
               MESH_SAVE_DIR=str(tmp_path / "saves"), MESH_RUNTIME_SETTINGS_PATH=str(tmp_path / "settings.json"),
               MESH_PROJECTS_PATH=str(tmp_path / "projects.json"), PYTHONPATH="" if way == "exported game" else str(REPO))
    env.pop("MESH_REPO_ROOT", None)
    report = tmp_path / "report.json"
    done = subprocess.run([str(exe), str(REPO / "tests/_blocked_start_driver.py"), blocked,
                           str(REPO / "tooling/hidden_windows.py"), str(report), "play" if way == "mesh play" else str(target)],
                          cwd=games["mesh play"], env=env, capture_output=exe != PYTHONW,  # (given pipes, it has a stderr)
                          text=True, errors="replace", timeout=120)
    said = (done.stdout or "") + (done.stderr or "")
    assert report.is_file(), said
    facts = json.loads(report.read_text(encoding="utf-8"))
    assert facts["ready"], f"nothing was started: {said}"
    assert facts["windows"] == 0 and "timed_out" not in facts, facts
    return done.returncode, facts, said


@pytest.mark.parametrize("blocked", ["arcade", "pyglet"])
@pytest.mark.parametrize("way", ["project main.py", "exported game", "old main.py", "Mesh's main.py", "mesh play"])
def test_a_game_that_cant_load_arcade_says_so_and_exits_1(games: dict[str, Path], way: str, blocked: str, tmp_path: Path) -> None:
    code, facts, said = _start(games, way, blocked, tmp_path, PYTHONW if WINDOWED else Path(sys.executable))
    assert code == 1, (facts, said)
    engine = games[way].parent if way == "exported game" else REPO
    assert Path(facts["engine"]).resolve() == (engine / "engine" / "__init__.py").resolve()
    if WINDOWED:
        [[title, said]] = facts["boxes"]
        assert title == "Mesh" and "The game will now close." in said
    missing = f"ModuleNotFoundError: No module named '{blocked}'"
    # (mesh play without pyglet stops at pyglet itself: the CLI has its own stand-in for arcade)
    assert (f"The game couldn't start: {missing}" if (way, blocked) == ("mesh play", "pyglet") else
            f"The game couldn't start: arcade, which draws it, can't be loaded ({missing})") in said


def test_with_a_console_it_is_a_line_and_status_1_never_a_box(games: dict[str, Path], tmp_path: Path) -> None:
    code, facts, said = _start(games, "project main.py", "arcade", tmp_path, Path(sys.executable))
    assert code == 1 and facts["boxes"] == [] and "[Mesh] The game couldn't start: arcade" in said


def test_the_stand_in_is_still_there_for_a_window_nobody_plays_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """A tool or a test may make a window on it; only starting a game asks for the real arcade."""
    import engine.optional_arcade as optional_arcade

    monkeypatch.setattr(optional_arcade, "ARCADE_PROBLEM", "ImportError: gone")
    with pytest.raises(SystemExit) as exit_:
        se.refuse_without_arcade()
    assert exit_.value.code == 1
    monkeypatch.setattr(optional_arcade, "ARCADE_PROBLEM", "")
    se.refuse_without_arcade()
