from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional


def choose_start_scene(world_scene: str | None, config_scene: str | None) -> str | None:
    """THE start-room rule (owner decision 2026-12-17, "world first, everywhere"): the world's start room when it names a
    real one, else ``config.start_scene``. Every engine path that starts a game and the export check call this (here, in
    a module with no engine imports, because the runtime-only entry may not import the runtime package). Studio's
    ``start_key`` ("world, else first room") is the authoring concept, not this; ``mesh_net`` keeps its own."""
    return world_scene or config_scene


def room_path(ref: str, named: Callable[[str], str | None] | None, is_there: Callable[[str], bool]) -> str:
    """THE room lookup: the path a room reference (a door's target, a menu's or script's room) loads. The world's name for
    a room (``named``: ``WorldController.get_scene_path``) comes first; then a bare name is ``scenes/<name>.json`` when that
    is there (``is_there``: under the project's content roots; some authored content used bare scene stems); else ``ref``
    is the path. Room changes use it (``scene_runtime.transitions``), and the rule that a plan may not change what a
    reference means (``engine.tooling.room_references``)."""
    ref = str(ref or "").strip()
    mapped = named(ref) if ref and named is not None else None
    if mapped:
        return str(mapped)
    if ref and "/" not in ref and "\\" not in ref and not ref.endswith(".json"):
        fallback = f"scenes/{ref}.json"
        if is_there(fallback):
            return fallback
    return ref


def real_start_scene(world: Any | None, is_real: Callable[[str], bool]) -> str | None:
    """The world's start room's path when ``is_real(path)`` says a room is there (the caller's test: it exists under the
    project's content roots), else None: no world, no start room named, or a room that isn't there."""
    if world is None:
        return None
    getter = getattr(world, "get_start_scene_key", None)
    start_key = getter() if callable(getter) else None
    path_getter = getattr(world, "get_scene_path", None)
    if not start_key or not callable(path_getter):
        return None
    try:
        path = str(path_getter(start_key) or "").strip() or None
    except (KeyError, AttributeError, TypeError, ValueError):  # (a world that can't answer names no start room: fall back)
        return None
    return path if path and is_real(path) else None


@dataclass
class WorldSceneDef:
    key: str
    path: str
    label: str = ""
    tags: List[str] = field(default_factory=list)


@dataclass
class WorldLink:
    from_key: str
    to_key: str
    via: str | None = None


class WorldController:
    """Lightweight world metadata: scenes, paths, and adjacency."""

    def __init__(self, world_data: Dict[str, Any]) -> None:
        self._id: str = str(world_data.get("id") or "main")
        self._scenes: Dict[str, WorldSceneDef] = {}
        self._links: List[WorldLink] = []
        self._neighbors: Dict[str, List[str]] = {}

        self._start_scene: str | None = world_data.get("start_scene") or world_data.get("initial_scene_key")
        self._start_spawn: str | None = world_data.get("start_spawn")

        self._load_scenes(world_data.get("scenes") or {})
        self._load_links(world_data.get("links") or [])
        if not self._start_scene:
            for key, scene in self._scenes.items():
                if "start" in scene.tags:
                    self._start_scene = key
                    break

    def _load_scenes(self, scenes_data: Any) -> None:
        if not isinstance(scenes_data, dict):
            return
        for key, raw in scenes_data.items():
            if not isinstance(raw, dict):
                continue
            path = raw.get("path")
            if not path:
                continue
            label = raw.get("label") or key
            tags = list(raw.get("tags") or [])
            self._scenes[key] = WorldSceneDef(
                key=key,
                path=str(path),
                label=str(label),
                tags=tags,
            )

    def _load_links(self, links_data: List[Dict[str, Any]]) -> None:
        for raw in links_data:
            if not isinstance(raw, dict):
                continue
            from_key = raw.get("from")
            to_key = raw.get("to")
            via = raw.get("via")
            if not from_key or not to_key:
                continue
            link = WorldLink(from_key=str(from_key), to_key=str(to_key), via=via)
            self._links.append(link)
            self._neighbors.setdefault(link.from_key, []).append(link.to_key)

    @property
    def id(self) -> str:
        return self._id

    def get_scene_def(self, key: str) -> Optional[WorldSceneDef]:
        return self._scenes.get(key)

    def get_scene_path(self, key: str) -> Optional[str]:
        scene = self.get_scene_def(key)
        return scene.path if scene is not None else None

    def get_scene_label(self, key: str) -> Optional[str]:
        scene = self.get_scene_def(key)
        return scene.label if scene is not None else None

    def get_neighbors(self, key: str) -> List[str]:
        return list(self._neighbors.get(key, []))

    def find_scene_key_by_path(self, path: str) -> Optional[str]:
        target = str(path or "").strip()
        if not target:
            return None
        for key, scene in self._scenes.items():
            if scene.path == target:
                return key
        return None

    def get_start_scene_key(self) -> Optional[str]:
        return self._start_scene

    def get_start_spawn(self) -> Optional[str]:
        return self._start_spawn

    def export_metadata(self) -> Dict[str, Any]:
        return {
            "id": self._id,
            "scene_keys": sorted(self._scenes.keys()),
            "start_scene": self._start_scene,
            "start_spawn": self._start_spawn,
        }
