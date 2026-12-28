from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, Iterable

from ..hd2d.placement import PIXELS_PER_METRE
from ..hd2d.world import World, elevation_of, floor_near
from ..log_utils import get_logger
from ..physics_model import entity_aabb
from ..scene_index import SceneIndex
from .constants import SPAWN_ID_FIELD, SPAWN_POINT_TAG

logger = get_logger(__name__)


def find_spawn_marker(all_sprites: Iterable[Any], spawn_id: str) -> Any | None:
    target = str(spawn_id or "").strip().lower()
    if not target:
        return None
    for sprite in all_sprites:
        tag = getattr(sprite, "mesh_tag", None)
        if str(tag or "").strip().lower() != SPAWN_POINT_TAG:
            continue
        entity_data = getattr(sprite, "mesh_entity_data", {}) or {}
        marker_id = None
        if isinstance(entity_data, dict):
            marker_id = entity_data.get(SPAWN_ID_FIELD) or getattr(sprite, "mesh_name", None)
        else:
            marker_id = getattr(sprite, "mesh_name", None)
        if marker_id is None:
            continue
        if str(marker_id).strip().lower() == target:
            return sprite
    return None


def get_spawn(scene_data: Any, spawn_id: str | None) -> dict[str, Any] | None:
    spawns: dict[str, Any] = {}
    if isinstance(scene_data, dict):
        raw_spawns = scene_data.get("spawns")
        if isinstance(raw_spawns, dict):
            spawns = raw_spawns
    if not spawns:
        return None
    if spawn_id:
        candidate = spawns.get(spawn_id)
        if isinstance(candidate, dict):
            return candidate
    default_spawn = spawns.get("default")
    return default_spawn if isinstance(default_spawn, dict) else None


@dataclass(frozen=True)
class SpawnResolution:
    marker: Any | None
    spawn: dict[str, Any] | None
    resolved: str


def resolve_spawn_target(
    spawn_id: str,
    *,
    all_sprites: Iterable[Any],
    scene_index: SceneIndex,
    scene_data: Any,
) -> SpawnResolution:
    """Resolve a requested spawn target in strict priority order.

    Order:
      marker -> id -> zone_id -> mesh_name -> spawns dict fallback
    """
    marker = find_spawn_marker(all_sprites, spawn_id)
    if marker is not None:
        return SpawnResolution(marker=marker, spawn=None, resolved="marker")

    marker = scene_index.get_by_id(spawn_id)
    if marker is not None:
        return SpawnResolution(marker=marker, spawn=None, resolved="id")

    marker = scene_index.get_by_zone_id(spawn_id)
    if marker is not None:
        return SpawnResolution(marker=marker, spawn=None, resolved="zone_id")

    marker = scene_index.get_first_by_mesh_name(spawn_id)
    if marker is not None:
        return SpawnResolution(marker=marker, spawn=None, resolved="mesh_name")

    spawn = get_spawn(scene_data, spawn_id)
    if spawn is not None:
        return SpawnResolution(marker=None, spawn=spawn, resolved="spawns")

    return SpawnResolution(marker=None, spawn=None, resolved="none")


def authored_spot(scene_data: Any, spawn_id: str) -> dict[str, Any] | None:
    """The room's file's own object of that id, zone id or name, when it is not in the room now (it waits for its flag
    ("Show when", ``require_flags``): the arrival is where it is placed, not the room's start)."""
    entities = scene_data.get("entities") if isinstance(scene_data, dict) else None
    wanted = str(spawn_id or "").strip().lower()
    for entity in entities if isinstance(entities, list) else ():  # (the marker rule's own: its spawn_id, in any case; Studio's)
        if (isinstance(entity, dict) and wanted and str(entity.get("spawn_id") or "").strip().lower() == wanted
                and isinstance(entity.get("x"), (int, float)) and isinstance(entity.get("y"), (int, float))):
            return entity
    for key in ("id", "zone_id", "mesh_name", "name"):
        for entity in entities if isinstance(entities, list) else ():
            if (isinstance(entity, dict) and entity.get(key) == spawn_id
                    and isinstance(entity.get("x"), (int, float)) and isinstance(entity.get("y"), (int, float))):
                return entity
    return None


def apply_pending_spawn_point(controller: Any) -> None:
    spawn_id = controller.window.get_next_spawn_point()
    if not spawn_id:
        return

    marker = find_spawn_marker(controller.all_sprites, spawn_id)
    spot: dict[str, Any] | None = None
    if marker is None:
        # Prefer deterministic indexed lookups before legacy full scans.
        idx = controller._ensure_scene_index()
        resolution = resolve_spawn_target(
            spawn_id,
            all_sprites=(),
            scene_index=idx,
            scene_data=controller.loaded_scene_data,
        )
        marker = resolution.marker
        spawn = resolution.spawn
        if marker is None and spawn is None:
            spot = authored_spot(controller.loaded_scene_data, spawn_id)  # (one that waits for its flag isn't in the room)
    else:
        spawn = None

    player = controller._find_player_sprite()
    if marker is None and spawn is None and spot is None:
        if player is not None:  # (asked of this room: never another's, entered later. A room without a player, a cutscene's
            controller.window._consume_next_spawn_point()  # say, lies on the way: the spot is the next one's)
        controller.window.console_log(f"Spawn point '{spawn_id}' not found in this scene")
        return

    if player is None:
        controller.window.console_log("Spawn point requested but no player sprite is available")
        return

    controller.window._consume_next_spawn_point()
    if spot is not None:
        controller.apply_entity_mutation(player, x=spot["x"], y=spot["y"])
        arrive(controller, player, spot)
    elif marker is not None:
        controller.apply_entity_mutation(player, x=marker.center_x, y=marker.center_y)
        arrive(controller, player, getattr(marker, "mesh_entity_data", None))
    else:  # (apply_spawn arrives too)
        controller.apply_spawn(spawn_id)
    # Arriving through a door stops the player: otherwise the key still held from
    # walking into the door carries them straight into the next door, and back.
    release_all = getattr(getattr(controller.window, "input", None), "release_all", None)
    if callable(release_all):
        release_all()
    controller.window.console_log(f"Moved player to spawn '{spawn_id}'")


def arrive(controller: Any, player: Any, spot: Any) -> None:
    """E18: the player just moved to an arrival spot (``spot``: its entity data, a spawn_point marker's or a ``spawns``
    entry) stands on the floor there and faces the way it says.

    In an HD-2D room (``window.hd2d_world``) its elevation becomes the floor under its feet nearest the spot's saved
    elevation (floor_near, door_level's rule): Studio saves an arrival spot at 0, so one on a terrace lands on the
    terrace, the only floor there; under an open deck it takes the floor nearest what the spot saved (before E18 it
    kept the room's saved player's elevation: inside a terrace, stuck). A 2D room: unchanged. ``facing`` (optional:
    PlayerController.face) turns it; absent, its facing is left as it was."""
    data = getattr(player, "mesh_entity_data", None)
    spot = spot if isinstance(spot, dict) else {}
    world = getattr(controller.window, "hd2d_world", None)
    if isinstance(world, World) and isinstance(data, dict):
        feet = entity_aabb(player)  # (where World.move stands it)
        z = floor_near(world, feet.x, feet.y, elevation_of(SimpleNamespace(mesh_entity_data=spot)))
        data["elevation"] = round(z * PIXELS_PER_METRE, 3)
    facing = spot.get("facing")
    if facing is not None:
        turn(player, facing)


def turn(player: Any, facing: Any) -> None:
    """Turn ``player`` to ``facing``: its PlayerController.face (an arrival spot's facing, a loaded save's). A player
    without one gets ``mesh_entity_data["facing"]`` written as it is, as before E18."""
    face = next((f for b in getattr(player, "mesh_behaviours_runtime", None) or ()
                 if callable(f := getattr(b, "face", None))), None)
    if face is None:
        data = getattr(player, "mesh_entity_data", None)
        if isinstance(data, dict):
            data["facing"] = facing
    elif not face(facing):
        logger.warning("facing %r not applied (a PlayerController takes up/down/left/right or an 8-way diagonal)",
                       facing)
