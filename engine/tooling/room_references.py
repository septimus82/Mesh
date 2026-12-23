"""THE rule for AI-safe plans about rooms: every reference that finds a file before a plan finds the same file after it.

A reference is whatever the game looks a room up by: a world's room name, a path, a bare name (a door's target, a save, a
script). The game's lookup is ``world_controller.room_path`` (a name, else a path) and then the content roots. So a plan can
change what a reference finds in two ways only, and both are compared, which covers every reference there can be, however
it is spelled, not only the ones some door uses today: it names a room in a world, or it makes a file a path would find
first. A file the plan edits is still the same file. What can't be compared (a world or config.json that can't be read) is
an error, never "nothing changed".
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Iterable

from engine import json_io
from engine.config import EngineConfig
from engine.paths import get_content_roots, project_root, resolve_path
from engine.world_controller import WorldController, choose_start_scene, real_start_scene, room_path

RENAME = "use another name (for a wizard, another --name-prefix or --name)"
ROOTS = """put "." before the pack in config.json's content_roots, or make it in the project instead of in a pack"""
START = ("If that is the start room you want, make it in Mesh Studio, or apply the plan without --ai-safe: "
         "mesh apply-plan <plan file>")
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
    (``BackupManager._one_name``). ``world``: the world's data, for a world an action names (as the action reads it);
    default: the world the game loads, or none if there is no such file."""

    def __init__(self, ahead: Ahead, name: Callable[[Path], str], world: dict[str, Any] | None = None) -> None:
        self._ahead, self._name = ahead, name
        config_file = project_root() / "config.json"
        config = json_io.read_object(config_file, repeated_ok=True) if config_file.exists() else {}
        defaults = EngineConfig()
        self._config_start = str(config.get("start_scene", defaults.start_scene) or "") or None
        world_file = str(config.get("world_file", defaults.world_file) or "")
        if world is None and world_file and self.at(world_file) is not None:
            path = find_file(world_file, ahead)
            text = ahead(path)
            world = json_io.read_object(path, repeated_ok=True) if text is None else json_io.loads_safe(text)
        scenes = (world or {}).get("scenes")
        self.names: dict[str, Any] = scenes if isinstance(scenes, dict) else {}
        self._world = WorldController(world) if world is not None else None

    def at(self, path: str) -> str | None:
        """The file ``path`` finds in the content roots, whatever a world names by those letters; None if none."""
        found = find_file(path, self._ahead)
        return self._name(found) if self._ahead(found) is not None or found.is_file() else None

    def file(self, ref: str) -> str | None:
        """The file ``ref`` loads, or None if there is none."""
        path = room_path(ref, self._world.get_scene_path if self._world else None, lambda path: self.at(path) is not None)
        return self.at(path) if path else None

    def start(self) -> str | None:
        path = choose_start_scene(real_start_scene(self._world, lambda path: self.at(path) is not None), self._config_start)
        return self.file(path) if path else None


def changed_names(before: Rooms, after: Rooms) -> str | None:
    """Why a step that names a room in a world isn't allowed, or None."""
    for ref in sorted(name for name in after.names if after.names[name] != before.names.get(name)):
        was, now = before.file(ref), after.file(ref)
        if was is not None and now != was:
            return f"'{ref}' means {was} in the game now, and would mean {now or 'no file'}. {RENAME.capitalize()}"
    return _moved_start(before, after)


def changed_paths(before: Rooms, after: Rooms, made: Iterable[str], advice: str = RENAME) -> str | None:
    """Why a step that makes the files ``made`` (by their one name) isn't allowed, or None: each one's path from every
    content root it is in finds what it found before, if anything, and its own path never finds another file."""
    for name in made:
        path = (Path.cwd() / name).resolve()
        for root in (root.resolve() for root in get_content_roots()):
            if path.is_relative_to(root):
                ref = path.relative_to(root).as_posix()
                was, now = before.at(ref), after.at(ref)
                if was is not None and now != was:
                    return f"'{ref}' finds {was} now, and would find {now}. To avoid that, {advice}"
        own = Path(name).as_posix()
        if after.at(own) not in (None, name):
            return f"'{own}' finds {after.at(own)}, so the new file there would never be loaded. To avoid that, {advice}"
    return _moved_start(before, after)


def _moved_start(before: Rooms, after: Rooms) -> str | None:
    was, now = before.start(), after.start()
    return f"the room the game starts in is {was} now, and would be {now or 'none'}. {START}" if was is not None and now != was else None
