"""How the tools that edit a scene's tilemap read it (``mesh scene stamp`` / ``tilemap ...``, and the stamp and brush
reports): the layers of the older ``tilemap.layers`` form, the grid's size and the tile size.

The size is the map file's when it has one, else the scene's own. (``mesh tilemap validate`` asks the other way round.)
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

from engine.swallowed_exceptions import _log_swallow


def _map_file(scene_path: Path, tilemap: dict) -> Path | None:
    """The map file the tilemap names: beside the scene, else in the current folder. None: it names none."""
    value = tilemap.get("resolved_path") or tilemap.get("path")
    if not isinstance(value, str) or not value.strip():
        return None
    path = Path(value.strip())
    if path.is_absolute():
        return path
    candidates = ((scene_path.parent / path).resolve(), (Path.cwd() / path).resolve())
    return next((c for c in candidates if c.exists()), candidates[-1])


def map_file_pair(scene_path: Path, tilemap: dict, width_key: str, height_key: str) -> tuple[int, int] | None:
    """Two numbers of the map file (its ``width``/``height`` or ``tilewidth``/``tileheight``). None: no map file, it
    can't be read (logged), or they aren't both above 0."""
    path = _map_file(scene_path, tilemap)
    if path is None:
        return None
    try:
        tiled = json.loads(path.read_text(encoding="utf-8"))
        width, height = int(tiled.get(width_key, 0)), int(tiled.get(height_key, 0))
    except FileNotFoundError:
        return None
    except Exception:  # noqa: BLE001  # REASON: an unreadable map file means the scene's own numbers are used, never a crash
        _log_swallow("SCTM-001", f"can't read {width_key}/{height_key} from the map file {path}")
        return None
    return (width, height) if width > 0 and height > 0 else None


def migrate_legacy_layers(tilemap: dict) -> None:
    """Give a tilemap without ``tile_layers`` one, made from the older ``layers`` (a name -> layer object, or a list)."""
    if "tile_layers" in tilemap:
        return
    legacy = tilemap.get("layers")
    entries: list[dict] = []
    if isinstance(legacy, dict):
        for name, cfg in legacy.items():
            if isinstance(name, str) and name.strip() and isinstance(cfg, dict):
                entries.append({"name": name.strip(), **cfg})
    elif isinstance(legacy, list):
        entries = [entry for entry in legacy if isinstance(entry, dict)]

    migrated: list[dict[str, Any]] = []
    for entry in entries:
        name = entry.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        migrated.append(
            {
                "id": name.strip(),
                "z": _legacy_z(entry.get("z", "background")),
                "parallax": float(entry.get("parallax", 1.0)),
                "draw": bool(entry.get("draw", True)),
                "collision": bool(entry.get("collision", False)),
            }
        )
    tilemap["tile_layers"] = migrated


def _legacy_z(value: Any) -> int:
    if isinstance(value, int):
        return int(value)
    return 100 if str(value or "").strip().lower() == "foreground" else -100


def resolve_dims(*, scene_path_display: str, scene_path: Path, tilemap: dict) -> tuple[int, int] | None:
    """The grid's size in tiles: the map file's, else ``tilemap.width``/``height``. None: neither says (printed)."""
    from_map = map_file_pair(scene_path, tilemap, "width", "height")
    if from_map is not None:
        return from_map
    try:
        width = int(cast(Any, tilemap.get("width")))
        height = int(cast(Any, tilemap.get("height")))
    except (TypeError, ValueError, OverflowError):
        print(f"[Mesh][CLI] Error: cannot determine tilemap dimensions for {scene_path_display}")
        print("[Mesh][CLI] Provide a valid tilemap.path (with width/height) or scene.tilemap.width/height.")
        return None
    if width <= 0 or height <= 0:
        print(f"[Mesh][CLI] Error: invalid tilemap.width/height for {scene_path_display}: {width}x{height}")
        return None
    return width, height


def resolve_tile_size(*, scene_path: Path, tilemap: dict) -> tuple[int, int] | None:
    """A tile's size in pixels: ``tilemap.tilewidth``/``tileheight``, else the map file's. None: neither says."""
    width, height = tilemap.get("tilewidth"), tilemap.get("tileheight")
    if isinstance(width, int) and isinstance(height, int) and width > 0 and height > 0:
        return int(width), int(height)
    return map_file_pair(scene_path, tilemap, "tilewidth", "tileheight")
