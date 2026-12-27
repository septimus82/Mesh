"""A game started without a console (``pythonw main.py``, a shortcut or file association to pythonw, a frozen
``--windowed`` build) that can't start says so in a message box, instead of vanishing (TD2-S14, owner 2026-12-13).

With no console, ``sys.stdout`` and ``sys.stderr`` are None, so every line the game writes, the reason it couldn't start
included, goes nowhere. ``install_no_console_reporting`` (called by ``dpi_bootstrap.set_game_dpi_mode``, the first engine
call of a project's ``main.py``; by ``mesh play`` before it loads anything; and by ``load_config``, the first call of an old
``main.py``) does nothing when there is a console. Without one, it:

- writes the game's output to a log in Mesh's per-user folder (``user_dir_guard.user_data_dir()/logs/game-<folder>.log``,
  the launcher's own place; no config is needed, the config may be what failed);
- installs an excepthook. An uncaught error before the game loop starts (``load_config``, ``GameWindow(...)``) goes to
  the log with its traceback, and the box shows its one-line reason and the log;
- lets ``report_startup_failure`` show the same box for a start room that can't be entered (``first_room_failed``), and
  for arcade or pyglet that can't be loaded (``refuse_without_arcade``: with a console too, a line and status 1).

The box (``show_crash``, the launcher's and Studio's crash box too; here so that this module, which ``engine.config``
imports, never imports the launcher and its UI kit) is shown only for a failure before the game loop starts, and never
when: ``MESH_NO_ERROR_DIALOG=1``; an automated run (pytest, a hidden window: ``user_dir_guard.is_automation``); a
headless run; a server, net-host or client launch (``python -m mesh_net...``). After the player clicks OK the game
exits with status 1. Errors after the game loop starts, and recoverable gameplay errors (caught where they happen),
never show it."""

from __future__ import annotations

import ctypes
import functools
import os
import re
import sys
from pathlib import Path
from types import TracebackType
from typing import Any

from .user_dir_guard import RealUserDataError, is_automation, user_data_dir
from .version_info import log_about

NO_DIALOG = "MESH_NO_ERROR_DIALOG"
REASON_MAX = 300
_HEADLESS_VARS = ("MESH_HEADLESS", "PYGLET_HEADLESS", "ARCADE_HEADLESS")


def no_console() -> bool:
    """A Windows game with nowhere to write: pythonw, or a frozen ``--windowed`` build, sets ``sys.stderr`` to None."""
    return sys.platform == "win32" and sys.stderr is None


def install_no_console_reporting() -> None:
    """Without a console: the game's log, and the box for a failure before the game loop starts. Idempotent; does
    nothing with a console (every console, test and CI run), and once installed there is one: the log. Its state is
    what it sets: ``sys.stdout`` and ``sys.stderr`` (the log) and ``sys.excepthook``, which chains to the hook it
    replaced (a project's own: the partial's argument). With no place for the log (the per-user folder can't
    be made, or an automated run has no ``MESH_USER_DIR``) the game runs as before: no log, no box."""
    if not no_console():
        return
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(sys.argv[0] or "game").resolve().parent.name) or "game"
    try:
        log_path = fresh_log(user_data_dir() / "logs" / f"game-{name}.log")
        log = open(log_path, "w", encoding="utf-8", buffering=1)  # noqa: SIM115  # (the game's output, until it exits)
    except (OSError, RealUserDataError):  # (no log is no reason to stop a game that works: it runs as before)
        return
    sys.stdout = sys.stderr = log
    log_about()
    sys.excepthook = functools.partial(_uncaught, sys.excepthook)


def game_loop_started() -> None:
    """The game is running (``GameWindow.run``): from now on an error is not a startup failure, and shows no box (the
    excepthook it replaced again; the log stays)."""
    hook = sys.excepthook
    if isinstance(hook, functools.partial) and hook.func is _uncaught:
        sys.excepthook = hook.args[0]


def report_startup_failure(reason: str) -> None:
    """The game can't start, for ``reason`` (one line, already written to the log): the box, when it is allowed."""
    if not _installed() or not _box_allowed():
        return
    text = " ".join(str(reason).split())
    show_crash("The game", getattr(sys.stderr, "name", ""), reason=text if len(text) <= REASON_MAX else text[: REASON_MAX - 3] + "...")


def refuse_without_arcade() -> None:
    """A game is being started (its own window, ``mesh play``, ``GameWindow.run``) and arcade couldn't be loaded: say so
    and exit with status 1. The stand-in arcade is for tests and tools that open no window; on it a game would "run" and end
    at once without a word (#918)."""
    from engine.optional_arcade import ARCADE_PROBLEM  # noqa: PLC0415  # (only a start needs arcade)

    if not ARCADE_PROBLEM:
        return
    reason = f"The game couldn't start: arcade, which draws it, can't be loaded ({ARCADE_PROBLEM})"
    print(f"[Mesh] {reason}", file=sys.stderr)
    report_startup_failure(reason)
    raise SystemExit(1)


def fresh_log(path: Path) -> Path:
    """Make way for a new log at ``path``, keeping the last run's as ``<name>.previous.log``.

    A crash's log must survive the next launch, which is usually the first thing people try.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.replace(path.with_suffix(".previous.log"))
    except OSError:
        pass  # no earlier log (or it's still open somewhere): start fresh
    return path


def show_crash(what: str, log_path: Path | str, *, reason: str | None = None) -> None:
    """Tell the person, in a message box, that ``what`` stopped and where the details are.

    Without a console (pythonw) a crash otherwise just makes the window vanish. With ``reason`` (a game that couldn't
    start, engine.startup_errors) the box says why and that the game closes.
    """
    if sys.platform == "win32":
        if reason is None:
            text, title = f"{what} stopped because of an error.\n\nThe details are in:\n{log_path}", "Mesh Studio"
        else:
            text, title = f"{reason}\n\nThe details are in:\n{log_path}\n\nThe game will now close.", "Mesh"
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)  # MB_ICONERROR


def _uncaught(previous: Any, kind: type[BaseException], value: BaseException, tb: TracebackType | None) -> None:
    """The traceback into the log, the box, then ``previous``: the hook this one replaced, when a project set its own.
    The interpreter exits with status 1 after it."""
    sys.__excepthook__(kind, value, tb)
    if sys.stderr is not None:
        sys.stderr.flush()
    report_startup_failure(f"The game couldn't start: {kind.__name__}: {value}")
    if previous is not sys.__excepthook__:
        previous(kind, value, tb)


def _installed() -> bool:
    hook = sys.excepthook
    return isinstance(hook, functools.partial) and hook.func is _uncaught


def _box_allowed() -> bool:
    return not (os.environ.get(NO_DIALOG, "").strip() == "1" or is_automation() or _headless()
                or _net_launch())


def _headless() -> bool:
    if any(os.environ.get(name, "").strip() not in ("", "0") for name in _HEADLESS_VARS):
        return True
    options = getattr(sys.modules.get("pyglet"), "options", None)
    return bool(options.get("headless") if isinstance(options, dict) else getattr(options, "headless", False))


def _net_launch() -> bool:
    """A mesh_net server, host or client process (``python -m mesh_net.server`` and so on)."""
    spec = getattr(sys.modules.get("__main__"), "__spec__", None)
    return str(getattr(spec, "name", "") or "").startswith("mesh_net")
