"""A game started without a console (``pythonw main.py``, a shortcut or file association to pythonw, a frozen
``--windowed`` build) that can't start says so in a message box, instead of vanishing (TD2-S14, owner 2026-12-13).

With no console, ``sys.stdout`` and ``sys.stderr`` are None, so every line the game writes, the reason it couldn't start
included, goes nowhere. ``install_no_console_reporting`` (called by ``load_config``, the first engine call every
project's ``main.py`` makes, old ones too) does nothing when there is a console. Without one, it:

- writes the game's output to a log in Mesh's per-user folder (``projects.user_data_dir()/logs/game-<folder>.log``,
  the launcher's own place; no config is needed, the config may be what failed);
- installs an excepthook. An uncaught error before the game loop starts (``load_config``, ``GameWindow(...)``) goes to
  the log with its traceback, and the box shows its one-line reason and the log;
- lets ``report_startup_failure`` show the same box for a start room that can't be entered (``first_room_failed``).

The box (``engine.launcher.show_crash``) is shown only for a failure before the game loop starts, and never when:
``MESH_NO_ERROR_DIALOG=1``; an automated run (pytest, a hidden window: ``user_dir_guard.is_automation``); a headless
run; a server, net-host or client launch (``python -m mesh_net...``). After the player clicks OK the game exits with
status 1. Errors after the game loop starts, and recoverable gameplay errors (caught where they happen), never show
it."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from types import TracebackType
from typing import TextIO

from .user_dir_guard import is_automation

NO_DIALOG = "MESH_NO_ERROR_DIALOG"
REASON_MAX = 300

_log: TextIO | None = None
_log_path: Path | None = None
_loop_started = False


def no_console() -> bool:
    """A Windows game with nowhere to write: pythonw, or a frozen ``--windowed`` build, sets ``sys.stderr`` to None."""
    return sys.platform == "win32" and sys.stderr is None


def install_no_console_reporting() -> None:
    """Without a console: the game's log, and the box for a failure before the game loop starts. Idempotent; does
    nothing with a console (every console, test and CI run)."""
    global _log, _log_path
    if _log is not None or not no_console():
        return
    from engine import projects  # noqa: PLC0415
    from engine.launcher import fresh_log  # noqa: PLC0415

    name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(sys.argv[0] or "game").resolve().parent.name) or "game"
    _log_path = fresh_log(projects.user_data_dir() / "logs" / f"game-{name}.log")
    _log = open(_log_path, "w", encoding="utf-8", buffering=1)  # noqa: SIM115  # (the game's output, until it exits)
    sys.stdout = sys.stderr = _log
    sys.excepthook = _uncaught


def game_loop_started() -> None:
    """The game is running (``GameWindow.run``): from now on an error is not a startup failure, and shows no box."""
    global _loop_started
    _loop_started = True


def report_startup_failure(reason: str) -> None:
    """The game can't start, for ``reason`` (one line, already written to the log): the box, when it is allowed."""
    if _log_path is None or not _box_allowed():
        return
    from engine.launcher import show_crash  # noqa: PLC0415

    text = " ".join(str(reason).split())
    show_crash("The game", _log_path, reason=text if len(text) <= REASON_MAX else text[: REASON_MAX - 3] + "...")


def _uncaught(kind: type[BaseException], value: BaseException, tb: TracebackType | None) -> None:
    sys.__excepthook__(kind, value, tb)  # the traceback, into the log
    if _log is not None:
        _log.flush()
    report_startup_failure(f"The game couldn't start: {kind.__name__}: {value}")


def _box_allowed() -> bool:
    return not (_loop_started or os.environ.get(NO_DIALOG, "").strip() == "1" or is_automation() or _headless()
                or _net_launch())


def _headless() -> bool:
    if any(os.environ.get(name, "").strip() not in ("", "0") for name in ("PYGLET_HEADLESS", "ARCADE_HEADLESS")):
        return True
    options = getattr(sys.modules.get("pyglet"), "options", None)
    return bool(options.get("headless") if isinstance(options, dict) else getattr(options, "headless", False))


def _net_launch() -> bool:
    """A mesh_net server, host or client process (``python -m mesh_net.server`` and so on)."""
    spec = getattr(sys.modules.get("__main__"), "__spec__", None)
    return str(getattr(spec, "name", "") or "").startswith("mesh_net")
