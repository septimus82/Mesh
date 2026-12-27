"""TD2-S14: a game with no console that can't start shows a message box (engine.startup_errors), and nothing else does.

No real box ever opens: MessageBoxW is a fake and the "no console" is ``sys.stderr = None`` set in-process (the
Windows-only subprocess test runs real pythonw with the same fake)."""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator

import pytest

import engine.startup_errors as se
from engine.game_runtime.scene_flow import first_room_failed, start_game
from engine.scene_runtime.reload_check import RoomEntryError

pytestmark = pytest.mark.fast

REPO = Path(__file__).resolve().parents[1]
_HEADLESS = se._headless


def _fake_message_box(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    shown: list[tuple[str, str]] = []

    def message_box(_owner: Any, text: str, title: str, _flags: int) -> int:
        shown.append((text, title))
        return 1

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=SimpleNamespace(MessageBoxW=message_box)),
                        raising=False)
    return shown


@pytest.fixture
def game(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    """A game started without a console (pythonw: no stdout, no stderr) on Windows, by a person (not an automated
    run, not headless), with MessageBoxW faked."""
    shown = _fake_message_box(monkeypatch)
    for name in (se.NO_DIALOG, *se._HEADLESS_VARS):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MESH_USER_DIR", str(tmp_path / "user"))
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "My Game" / "main.py")])
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr(se, "is_automation", lambda: False)  # (pytest is an automated run: no box, by default)
    monkeypatch.setattr(se, "_headless", lambda: False)  # (a CI display may be headless)
    log = tmp_path / "user" / "logs" / "game-My_Game.log"
    yield SimpleNamespace(shown=shown, log=log, root=tmp_path, detach=lambda: _no_console(monkeypatch))


def _take_log(log: Path) -> str:
    """The game's log, as written (installing pointed ``sys.stderr`` at it), then closed. In the test's body: pytest's
    capture replaces ``sys.stderr`` again before teardown."""
    written = sys.stderr
    assert written is not None and getattr(written, "name", "") == str(log)
    written.close()
    return log.read_text(encoding="utf-8")


def _no_console(monkeypatch: pytest.MonkeyPatch) -> None:
    """No stdout and no stderr, as pythonw starts a game. In the test's body: pytest's capture sets them again at the
    start of each test phase."""
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)


def _project(root: Path, config: str | None = None) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "config.json").write_text(config if config is not None else json.dumps({"start_scene": "scenes/start.json"}),
                                      encoding="utf-8")
    return root / "config.json"


def _old_main(config_path: Path) -> None:
    """An older project's main.py: load_config, then start_game (its window's start room can't be entered)."""
    from engine.config import load_config

    def load_scene(path: str) -> None:
        raise RoomEntryError(path, "Room not entered: scenes/start.json doesn't exist", stage="preflight",
                             reason="scene_missing", recovered=False)

    config = load_config(str(config_path))
    start_game(SimpleNamespace(world_controller=None, load_scene=load_scene), config)


def test_a_start_room_that_cant_be_entered_says_so_in_a_box_and_the_game_exits_1(game: SimpleNamespace) -> None:
    game.detach()
    with pytest.raises(SystemExit) as exit_:
        _old_main(_project(game.root / "My Game"))
    assert exit_.value.code == 1
    [(text, title)] = game.shown
    assert title == "Mesh"
    assert text == ("The game couldn't start: Room not entered: scenes/start.json doesn't exist\n\n"
                    f"The details are in:\n{game.log}\n\nThe game will now close.")
    assert ("[Mesh] The game couldn't start: Room not entered: scenes/start.json doesn't exist"
            in _take_log(game.log))


@pytest.mark.parametrize("start", ["a project's main.py", "mesh play"])
def test_a_game_that_fails_before_its_config_is_read_says_so_too(game: SimpleNamespace, monkeypatch: pytest.MonkeyPatch,
                                                                 start: str) -> None:
    """#918: the engine (arcade, pyglet...) can't be loaded: no load_config yet, which used to set up the log and box."""
    import engine.dpi_bootstrap as dpi
    from engine.project_scaffold import _MAIN_PY
    from mesh_cli.main import main as mesh

    monkeypatch.setattr(dpi, "_applied", True)  # (this process's own DPI mode stays as it is)
    broken = "engine.config" if start == "a project's main.py" else "mesh_cli.legacy.dispatch"
    monkeypatch.setitem(sys.modules, broken, None)
    folder = _project(game.root / "My Game").parent
    monkeypatch.chdir(folder)
    game.detach()
    try:
        if start == "mesh play":
            mesh(["play"])
        else:
            exec(compile(_MAIN_PY, str(folder / "main.py"), "exec"),
                 {"__name__": "__main__", "__file__": str(folder / "main.py")})
    except ImportError:  # (the interpreter's part, as below)
        sys.excepthook(*sys.exc_info())  # type: ignore[arg-type]
    [(text, title)] = game.shown
    assert title == "Mesh" and text.startswith("The game couldn't start: ModuleNotFoundError:") and broken in text
    assert "Traceback (most recent call last)" in _take_log(game.log)


def test_other_mesh_commands_and_the_editor_dont_say_a_game_couldnt_start(
        game: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    import engine.dpi_bootstrap as dpi
    from mesh_cli.main import main as mesh

    monkeypatch.setattr(dpi, "_applied", True)
    monkeypatch.setitem(sys.modules, "mesh_cli.legacy.dispatch", None)
    game.detach()
    hook = sys.excepthook
    dpi.set_process_dpi_unaware()  # (what the editor's start calls)
    with pytest.raises(ImportError):
        mesh(["doctor"])
    assert (sys.stdout, sys.stderr, sys.excepthook) == (None, None, hook)


def test_a_config_that_cant_be_read_says_so_in_a_box_with_the_traceback_in_the_log(game: SimpleNamespace) -> None:
    from engine.config import load_config

    game.detach()
    try:
        load_config(str(_project(game.root / "My Game", "{not json")))
    except Exception:  # (the interpreter's part: an uncaught error goes to sys.excepthook, then exit status 1)
        sys.excepthook(*sys.exc_info())  # type: ignore[arg-type]
    [(text, _title)] = game.shown
    assert text.startswith("The game couldn't start: JSONDecodeError: Expecting property name")
    assert f"The details are in:\n{game.log}" in text and text.endswith("The game will now close.")
    logged = _take_log(game.log)
    assert "Traceback (most recent call last)" in logged and "json.decoder.JSONDecodeError" in logged


def test_installing_is_idempotent(game: SimpleNamespace) -> None:
    game.detach()
    se.install_no_console_reporting()
    log, hook = sys.stderr, sys.excepthook
    se.install_no_console_reporting()
    assert (sys.stdout, sys.stderr, sys.excepthook) == (log, log, hook)
    _take_log(game.log)


@pytest.mark.parametrize("case", ["MESH_NO_ERROR_DIALOG=1", "MESH_HEADLESS=1", "PYGLET_HEADLESS=1",
                                  "ARCADE_HEADLESS=1", "server", "net client", "automated run"])
def test_no_box_but_the_same_exit_and_log(game: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    if case == "MESH_NO_ERROR_DIALOG=1":
        monkeypatch.setenv(se.NO_DIALOG, "1")
    elif case.endswith("HEADLESS=1"):
        monkeypatch.setattr(se, "_headless", _HEADLESS)
        monkeypatch.setenv(case.split("=")[0], "1")
    elif case in ("server", "net client"):
        name = "mesh_net.server" if case == "server" else "mesh_net.scene_client"
        monkeypatch.setitem(sys.modules, "__main__", SimpleNamespace(__spec__=SimpleNamespace(name=name)))
    else:
        monkeypatch.setattr(se, "is_automation", lambda: True)
    game.detach()
    with pytest.raises(SystemExit) as exit_:
        _old_main(_project(game.root / "My Game"))
    assert exit_.value.code == 1 and game.shown == []
    assert "[Mesh] The game couldn't start:" in _take_log(game.log)


def test_an_error_after_the_game_loop_starts_shows_no_box(game: SimpleNamespace) -> None:
    """A gameplay error once the game runs (GameWindow.run has started its loop): the hook from before, into the log."""
    from engine.config import load_config

    game.detach()
    before = sys.excepthook
    load_config(str(_project(game.root / "My Game")))
    se.game_loop_started()
    try:
        raise RuntimeError("a behaviour broke mid-game")
    except RuntimeError:
        sys.excepthook(*sys.exc_info())  # type: ignore[arg-type]
    assert game.shown == [] and sys.excepthook is before
    assert "RuntimeError: a behaviour broke mid-game" in _take_log(game.log)


def test_a_projects_own_excepthook_runs_after_the_box_and_is_put_back_when_the_loop_starts(
        game: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    """A main.py that sets its own sys.excepthook before load_config: it still runs (after the log and the box), and
    it is the hook again once the game loop starts."""
    from engine.config import load_config

    game.detach()
    calls: list[str] = []

    def own_hook(kind: type[BaseException], value: BaseException, _tb: Any) -> None:
        calls.append(f"{kind.__name__}: boxes so far {len(game.shown)}")

    monkeypatch.setattr(sys, "excepthook", own_hook)
    try:
        load_config(str(_project(game.root / "My Game", "{not json")))
    except Exception:  # (the interpreter's part, as above)
        sys.excepthook(*sys.exc_info())  # type: ignore[arg-type]
    assert len(game.shown) == 1 and calls == ["JSONDecodeError: boxes so far 1"]
    se.game_loop_started()
    assert sys.excepthook is own_hook
    assert "Traceback (most recent call last)" in _take_log(game.log)


@pytest.mark.parametrize("case", ["MESH_USER_DIR is a file", "automated, no MESH_USER_DIR"])
def test_with_no_place_for_the_log_the_game_runs_as_before(game: SimpleNamespace, monkeypatch: pytest.MonkeyPatch,
                                                           case: str) -> None:
    """The log can't be made (#914 review P2): load_config still loads the config, nothing is installed, no box."""
    from engine.config import load_config

    if case == "MESH_USER_DIR is a file":
        (game.root / "not_a_folder").write_text("", encoding="utf-8")
        monkeypatch.setenv("MESH_USER_DIR", str(game.root / "not_a_folder"))
    else:  # (user_data_dir refuses the real per-user folder in an automated run: RealUserDataError)
        monkeypatch.delenv("MESH_USER_DIR")
        monkeypatch.setenv("MESH_AUTOMATION", "1")
    game.detach()
    hook = sys.excepthook
    config = load_config(str(_project(game.root / "My Game")))
    assert config.start_scene == "scenes/start.json"
    assert (sys.stdout, sys.stderr, sys.excepthook) == (None, None, hook) and game.shown == []


def test_the_default_in_tests_is_no_box(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the fake no-console and the faked MessageBoxW: an automated run (pytest) still shows nothing."""
    shown = _fake_message_box(monkeypatch)
    monkeypatch.setenv("MESH_USER_DIR", str(tmp_path / "user"))
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "game" / "main.py")])
    _no_console(monkeypatch)
    with pytest.raises(SystemExit):
        _old_main(_project(tmp_path / "game"))
    assert shown == []
    _take_log(tmp_path / "user" / "logs" / "game-game.log")


def test_with_a_console_nothing_changes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                        capsys: pytest.CaptureFixture[str]) -> None:
    shown = _fake_message_box(monkeypatch)
    monkeypatch.setattr(se, "is_automation", lambda: False)
    hook = sys.excepthook
    with pytest.raises(SystemExit) as exit_:
        _old_main(_project(tmp_path / "game"))
    assert exit_.value.code == 1 and shown == [] and sys.excepthook is hook
    assert "[Mesh] The game couldn't start: Room not entered" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        first_room_failed(RuntimeError("x"))
    assert shown == []


PYTHONW = Path(sys.executable).with_name("pythonw.exe")


@pytest.mark.integration
@pytest.mark.skipif(sys.platform != "win32" or not PYTHONW.exists(),
                    reason="needs pythonw (no console): the Windows lane runs this on a Windows Python")
def test_a_real_pythonw_game_whose_config_cant_be_read(tmp_path: Path) -> None:
    """Real pythonw (sys.stdout and sys.stderr None), an older main.py, MessageBoxW faked by the wrapper that runs it."""
    game = tmp_path / "My Game"
    _project(game, "{not json")
    (game / "main.py").write_text("from engine.config import load_config\n\nload_config()\n", encoding="utf-8")
    box = tmp_path / "box.txt"
    (game / "run_hidden.py").write_text(
        "import ctypes, runpy, sys\n"
        f"BOX = {str(box)!r}\n"
        "def box(_owner, text, title, _flags):\n"
        "    open(BOX, 'w', encoding='utf-8').write(title + '|' + text)\n"
        "    return 1\n"
        "ctypes.windll.user32.MessageBoxW = box\n"
        "sys.argv = [sys.argv[0]]\n"
        "runpy.run_path('main.py', run_name='__main__')\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items()
           if not (k.startswith("PYTEST_") or k in ("MESH_AUTOMATION", se.NO_DIALOG, *se._HEADLESS_VARS))}
    env.update(PYTHONPATH=str(REPO), MESH_USER_DIR=str(tmp_path / "user"))
    proc = subprocess.run([str(PYTHONW), "run_hidden.py"], cwd=game, env=env, timeout=120)
    log = tmp_path / "user" / "logs" / "game-My_Game.log"
    assert proc.returncode == 1
    title, text = box.read_text(encoding="utf-8").split("|", 1)
    assert title == "Mesh" and text.startswith("The game couldn't start: JSONDecodeError:")
    assert f"The details are in:\n{log}" in text and text.endswith("The game will now close.")
    assert "Traceback (most recent call last)" in log.read_text(encoding="utf-8")
