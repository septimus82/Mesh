"""The replay tools' game: a real, hidden, silent GameWindow, and a recorder on the game's own event bus.

T3g-2: the episode and campaign replays used to run their own mock window with a second event bus (and a second quest
engine) that the game never uses, so a replay could pass while the game did something else. They now play the shipped
scenes in the shipped window: the events recorded are the ones on ``window.event_bus``, in the order the game sent them.

What a replay may record or hash is deterministic by construction: events (type, payload, a sequence the recorder
stamps), flags, quest state, behaviour ``saveable_state``, entity positions. Wall-clock fields (the bus' own
``timestamp``, a save file's ``meta.timestamp``) are never read.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

from engine.user_dir_guard import MARKER

if TYPE_CHECKING:
    from engine.game import GameWindow

# Most frames one "settle" runs (zero-time ticks) before the events it sets off must have stopped.
MAX_SETTLE_FRAMES = 64


# The per-user places a game window may write, each with its override (engine.user_dir_guard): file or folder.
_HOME_VARIABLES = (
    ("MESH_RUNTIME_SETTINGS_PATH", "runtime_settings.json"),
    ("MESH_USER_DIR", "user"),
    ("MESH_PROJECTS_DIR", "projects"),
    ("MESH_PROJECTS_PATH", "projects.json"),
    ("MESH_USER_DATA_HOME", "data_home"),
    ("MESH_SAVE_DIR", "saves"),
)


_HOMES: dict[int, _ReplayHome] = {}


class _ReplayHome:
    """A replay never writes a person's real folders: every per-user place the game would use that has no override
    points into one temporary folder for the life of the window (an override already set, by a test or a script, stays)."""

    def __init__(self) -> None:
        self.dir = ""
        self.set: list[str] = []
        self.automation = os.environ.get(MARKER)  # (a hidden window marks the process; the replay hands it back as found)

    def enter(self) -> None:
        missing = [(name, leaf) for name, leaf in _HOME_VARIABLES if not (os.environ.get(name) or "").strip()]
        if not missing:
            return
        self.dir = tempfile.mkdtemp(prefix="mesh_replay_home_")
        for name, leaf in missing:
            os.environ[name] = str(Path(self.dir) / leaf)
            self.set.append(name)

    def close(self) -> None:
        for name in self.set:
            os.environ.pop(name, None)
        self.set = []
        if self.automation is None:
            os.environ.pop(MARKER, None)
        else:
            os.environ[MARKER] = self.automation
        if self.dir.startswith(tempfile.gettempdir()) and Path(self.dir).name.startswith("mesh_replay_home_"):
            shutil.rmtree(self.dir, ignore_errors=True)  # (only the folder made above)
        self.dir = ""


def open_replay_window() -> GameWindow:
    """A hidden GameWindow that never activates, never plays a sound, and has no scene yet."""
    import engine.optional_arcade as optional_arcade  # first: DPI-unaware, as the engine runs
    from engine.config import EngineConfig
    from engine.game import GameWindow
    from tooling.hidden_windows import no_activate

    if not optional_arcade.has_arcade():
        raise RuntimeError("replays play the game in a hidden window: this needs arcade and a display (on Linux CI, xvfb-run)")
    home = _ReplayHome()  # (before no_activate: it marks the process as automated, and that is undone with the window)
    no_activate()
    arcade = optional_arcade.arcade
    shown = arcade.Window.__init__

    def hidden(instance: arcade.Window, *args: Any, **kwargs: Any) -> None:
        shown(instance, *args, **{**kwargs, "visible": False})

    cfg = EngineConfig(width=320, height=200, title="Replay", vsync=False, start_scene="", world_file=None,
                       main_menu_scene=None)
    home.enter()
    opened = False
    try:
        with patch.object(arcade.Window, "__init__", hidden):
            window = GameWindow(width=320, height=200, title=cfg.title, vsync=False, config=cfg)
        opened = True
    finally:
        if not opened:
            home.close()  # (the window never opened: nothing else will close the folder)
    _HOMES[id(window)] = home  # (closed with the window)
    window.audio.set_master_volume(0.0)
    window._allow_dispatch_event = True  # noqa: SLF001  # (a hidden window still runs its frame)
    return window


def close_replay_window(window: GameWindow) -> None:
    import engine.optional_arcade as optional_arcade

    home = _HOMES.pop(id(window), None)
    try:
        window.close()
    finally:
        close = getattr(optional_arcade.arcade, "close_window", None)
        if callable(close):
            close()
        if home is not None:
            home.close()


def canonical_value(value: Any, *, root: str = "") -> Any:
    """A JSON-safe, machine-independent copy of an event payload value."""
    if isinstance(value, dict):
        return {str(k): canonical_value(value[k], root=root) for k in sorted(value, key=str)}
    if isinstance(value, (list, tuple)):
        return [canonical_value(v, root=root) for v in value]
    if isinstance(value, bool) or value is None or isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        text = value.replace("\\", "/")
        return text[len(root):].lstrip("/") if root and text.startswith(root) else value
    ident = getattr(value, "mesh_id", None) or getattr(value, "mesh_name", None)
    return f"<{type(value).__name__}:{ident}>" if ident else f"<{type(value).__name__}>"


def hold_scene_changes(window: GameWindow) -> list[tuple[str, str | None]]:
    """Record the room changes the game asks for instead of following them (a replay covers its own room; the script
    loads the next one, as a campaign does). Returns the list the changes are appended to."""
    changes: list[tuple[str, str | None]] = []

    def record(scene_path: str, spawn_id: str | None = None, **_kw: Any) -> None:
        changes.append((scene_path, spawn_id))

    setattr(window, "queue_scene_change", record)
    return changes


class EventTap:
    """Every event on ``window.event_bus``, in order, with a sequence this recorder stamps (the engine has none)."""

    def __init__(self, window: GameWindow, *, root: Path) -> None:
        self.events: list[dict[str, Any]] = []
        self._root = str(root.resolve()).replace("\\", "/")
        window.event_bus.subscribe_all(self._on_event)

    def _on_event(self, event: Any) -> None:
        self.events.append({
            "event_type": str(event.type),
            "payload": canonical_value(dict(event.payload or {}), root=self._root),
            "sequence": len(self.events),
        })


class SaveSlots:
    """The game's own SaveManager on a private temp folder (never the player's saves)."""

    def __init__(self, window: GameWindow, tap: EventTap | None = None) -> None:
        from engine.save_manager import SaveManager

        self._tap = tap  # (given: loading a slot takes the event log back to where that save was made)
        self._marks: dict[str, int] = {}
        self._timings: list[dict[str, Any]] = []

        self.dir = Path(tempfile.mkdtemp(prefix="mesh_replay_saves_"))
        self.window = window
        self.manager = SaveManager(window, save_dir=str(self.dir))
        window.save_manager = self.manager

    def save(self, slot: str) -> bool:
        if self._tap is not None:
            self._marks[slot] = len(self._tap.events)
        flushes: list[float] = []
        flush = os.fsync

        def timed_flush(fd: Any) -> None:
            begun = time.perf_counter()
            try:
                flush(fd)
            finally:
                flushes.append((time.perf_counter() - begun) * 1000.0)

        with patch.object(os, "fsync", timed_flush):  # (the save's own flushes, unchanged: only timed)
            cpu, start = time.process_time(), time.perf_counter()
            saved = bool(self.manager.save_game(slot))
            ms = (time.perf_counter() - start) * 1000.0
            cpu_ms = (time.process_time() - cpu) * 1000.0
        self._timings.append({"slot": slot, "ms": round(ms, 3), "cpu_ms": round(cpu_ms, 3),
                              "wait_ms": round(max(0.0, ms - cpu_ms), 3), "flush_ms": round(sum(flushes), 3),
                              "flushes": len(flushes)})
        return saved

    def take_timings(self, tick: int) -> list[dict[str, Any]]:
        """How long each save since the last call held the game (report only, TD4 Q10): on the clock, in this process's
        CPU time, waiting (the difference), and in its disk flushes. ``tick``: the replay tick they ran in."""
        taken, self._timings = [{"tick": tick, **timing} for timing in self._timings], []
        return taken

    def load(self, slot: str) -> bool:
        """Continue from the slot: the production load, then the queued scene change one frame later."""
        from engine.scene_lifecycle_controller import handle_pending_scene_load

        if self._tap is not None and slot in self._marks:
            # The timeline the player keeps is the one the save came from: what happened after it is gone, as the old
            # harness' restore had it (and as the quests, flags and the world are). The load's own events follow.
            del self._tap.events[self._marks[slot]:]
        if not self.manager.load_game(slot):
            return False
        return bool(handle_pending_scene_load(self.window.scene_controller))

    def close(self) -> None:
        if self.dir.name.startswith("mesh_replay_saves_") and os.path.isdir(self.dir):  # (only the folder made above)
            shutil.rmtree(self.dir, ignore_errors=True)
