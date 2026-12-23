"""THE rule for AI-safe plans about rooms: every reference that means a file before a plan means the same file after it.

A reference is whatever the game looks a room up by: a world's room name, a path, a bare name (a door's target, a save, a
script). A plan can only change what one means by naming a room in a world or by making a file, so comparing those two,
with the game's own lookup (``world_controller.room_path``), covers every reference there can be, not only the ones some
door uses today. A file the plan edits is still the same file.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Iterable

from engine import json_io
from engine.config import EngineConfig
from engine.paths import get_content_roots, project_root, resolve_path
from engine.world_controller import WorldController, choose_start_scene, real_start_scene, room_path

START = "the room the game starts in"
Ahead = Callable[[Path], "str | None"]  # (what a file will hold, if the plan would have written it by now)


def find_file(ref: str, ahead: Ahead | None) -> Path:
    """``resolve_path``, counting the files a look-ahead has not written yet as there."""
    found = resolve_path(ref)
    path = Path(ref.replace("\\", "/"))
    if ahead is not None and not path.is_absolute():
        for candidate in (root / path for root in get_content_roots()):  # (the first root that has it wins)
            if candidate == found and found.exists():
                return found
            if ahead(candidate) is not None:
                return candidate
    return found


class Rooms:
    """What the game would find by each reference with ``ahead`` on disk. ``name``: a file's one name
    (``BackupManager._one_name``). ``world``: the world file (default: the game's own)."""

    def __init__(self, ahead: Ahead, name: Callable[[Path], str], world: str | None = None) -> None:
        self._ahead, self._name = ahead, name
        try:
            config = json_io.read_object(project_root() / "config.json", repeated_ok=True)
        except (OSError, ValueError):  # (none, or one the game can't start with either)
            config = {}
        defaults = EngineConfig()
        self._config_start = str(config.get("start_scene", defaults.start_scene) or "") or None
        self.world_file = str(world or config.get("world_file", defaults.world_file) or "")
        self.names: dict[str, Any] = {}
        self._world: WorldController | None = None
        try:
            text = ahead(self._find(self.world_file)) if self.world_file else None
            data = json_io.loads_safe(text) if text is not None else json_io.read_object(self._find(self.world_file), repeated_ok=True)
            self.names, self._world = dict(data.get("scenes") or {}), WorldController(data)
        except (OSError, ValueError, TypeError):  # (no world, or one the game can't read)
            pass

    def _find(self, ref: str) -> Path:
        return find_file(ref, self._ahead)

    def _there(self, ref: str) -> bool:
        path = self._find(ref)
        return self._ahead(path) is not None or path.is_file()

    def file(self, ref: str) -> str | None:
        """The file ``ref`` loads, or None if there is none."""
        path = room_path(ref, self._world.get_scene_path if self._world else None, self._there)
        return self._name(self._find(path)) if path and self._there(path) else None

    def start(self) -> str | None:
        path = choose_start_scene(real_start_scene(self._world, self._there), self._config_start)
        return self.file(path) if path else None


def _as_the_roots_see(made: Iterable[str]) -> set[str]:
    """Every reference that could find one of these new files: its path from each content root it is in, and the bare name
    ``scenes/<name>.json`` also goes by."""
    refs = set()
    for path in ((Path.cwd() / name).resolve() for name in made):
        for root in (root.resolve() for root in get_content_roots()):
            if path.is_relative_to(root):
                ref = path.relative_to(root).as_posix()
                refs |= {ref, ref.removeprefix("scenes/").removesuffix(".json")}
    return refs


def changed_meaning(before: Rooms, after: Rooms, made: Iterable[str]) -> str | None:
    """Why a step of a plan isn't allowed, or None. ``made``: the files it makes, by their one name."""
    made = list(made)
    renamed = {name for name in after.names if after.names[name] != before.names.get(name)}
    new = {Path(name).name.lower() for name in made}
    # (a name whose path a new file could be found by: one that ends in the same file name)
    hidden = {name for name, entry in before.names.items()
              if isinstance(entry, dict) and Path(str(entry.get("path") or "")).name.lower() in new} if new else set()
    for ref in sorted(renamed | hidden | _as_the_roots_see(made)):
        was, now = before.file(ref), after.file(ref)
        if was is not None and now != was:
            return f"'{ref}' means {was} in the game now, and would mean {now or 'no file'}"
    if before.start() is not None and after.start() != before.start():
        return f"{START} is {before.start()} now, and would be {after.start() or 'none'}"
    for name in made:  # (and a new file is what its own path means)
        now = after.file(Path(name).as_posix())
        if now is not None and now != name:
            return f"'{Path(name).as_posix()}' means {now} in the game, so the new file there would never be loaded"
    return None
