import argparse
import json
from pathlib import Path
from typing import Any, cast

from engine.paths import resolve_path
from engine.persistence_io import write_json_atomic
from engine.scene_loader import SceneLoader
from engine.scene_serializer import compact_scene_payload
from engine.swallowed_exceptions import _log_swallow
from engine.tilemap_edit import TilemapDims, ensure_tiles_array, fill_rect, get_layer_by_id
from engine.tooling_runtime.scene_tilemap import migrate_legacy_layers, resolve_dims, resolve_tile_size
from engine.tooling_runtime.stamp_report import StampReportError, compute_scene_stamp_report, stamp_entity_id
from mesh_cli.scene.tilemap import _tilemap_validate_scene_payload


def stamp_prefab_error(stamp: dict[str, Any], roots: list[Path] | None = None) -> str | None:
    """Why the stamp's entities can't be placed, or None: a prefab id not in ``assets/prefabs.json`` (found through
    ``roots``, a project's content roots; None: the current ones), an unreadable prefab list, a malformed entity. A stamp
    with no entities places no prefab: the list isn't read."""
    stamp_entities_value = stamp.get("entities", [])
    if stamp_entities_value is None:
        stamp_entities_value = []
    if not isinstance(stamp_entities_value, list):
        return "stamp.entities must be an array when provided"
    if not stamp_entities_value:
        return None

    prefabs_path = resolve_path("assets/prefabs.json", roots=roots)
    try:
        prefabs_payload = json.loads(prefabs_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:  # noqa: BLE001  # REASON: scene stamp command isolation
        _log_swallow("STMP-018", "prefabs JSON parse", once=True)
        return f"failed to read prefabs: {prefabs_path}: {exc}"
    if not isinstance(prefabs_payload, list):
        return f"prefabs payload must be a list: {prefabs_path}"
    known_prefabs: set[str] = {
        str(entry.get("id"))
        for entry in prefabs_payload
        if isinstance(entry, dict) and isinstance(entry.get("id"), str)
    }

    for idx, entry in enumerate(stamp_entities_value):
        if not isinstance(entry, dict):
            return f"stamp.entities[{idx}] must be an object"
        prefab_id = entry.get("prefab_id")
        if not isinstance(prefab_id, str) or not prefab_id.strip():
            return f"stamp.entities[{idx}].prefab_id must be a non-empty string"
        if prefab_id.strip() not in known_prefabs:
            return f"stamp.entities[{idx}] prefab_id not found: {prefab_id}"
    return None


def _handle_scene_stamp(args: argparse.Namespace) -> int:
    """Apply a stamp JSON: tile edits + optional prefab entity placements (idempotent)."""
    scene_path_display = str(getattr(args, "scene_path", "") or "").strip()
    if not scene_path_display:
        print("[Mesh][CLI] Error: missing scene_path")
        return 2

    stamp_path_raw = str(getattr(args, "stamp", "") or "").strip()
    if not stamp_path_raw:
        print("[Mesh][CLI] Error: missing --stamp")
        return 2

    origin_x = int(getattr(args, "x"))
    origin_y = int(getattr(args, "y"))

    resolved_scene = resolve_path(scene_path_display)
    if not resolved_scene.exists():
        print(f"[Mesh][CLI] Error: scene not found: {scene_path_display}")
        return 1

    resolved_stamp = resolve_path(stamp_path_raw)
    if not resolved_stamp.exists():
        print(f"[Mesh][CLI] Error: stamp not found: {stamp_path_raw}")
        return 1

    try:
        raw_scene = json.loads(resolved_scene.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:  # noqa: BLE001  # REASON: scene stamp command isolation
        _log_swallow("STMP-015", "apply scene JSON parse", once=True)
        print(f"[Mesh][CLI] Error: failed to parse scene JSON: {scene_path_display}: {exc}")
        return 1
    if not isinstance(raw_scene, dict):
        print(f"[Mesh][CLI] Error: scene JSON root must be an object: {scene_path_display}")
        return 1

    try:
        stamp = json.loads(resolved_stamp.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:  # noqa: BLE001  # REASON: scene stamp command isolation
        _log_swallow("STMP-016", "apply stamp JSON parse", once=True)
        print(f"[Mesh][CLI] Error: failed to parse stamp JSON: {stamp_path_raw}: {exc}")
        return 1
    if not isinstance(stamp, dict):
        print(f"[Mesh][CLI] Error: stamp JSON root must be an object: {stamp_path_raw}")
        return 1

    stamp_id = stamp.get("id")
    if not isinstance(stamp_id, str) or not stamp_id.strip():
        print("[Mesh][CLI] Error: stamp.id must be a non-empty string")
        return 1
    stamp_id = stamp_id.strip()

    try:
        stamp_w = int(stamp.get("width", 0))
        stamp_h = int(stamp.get("height", 0))
    except (TypeError, ValueError):  # noqa: BLE001  # REASON: scene stamp command isolation
        _log_swallow("STMP-017", "apply stamp width/height parse", once=True)
        stamp_w = 0
        stamp_h = 0
    if stamp_w <= 0 or stamp_h <= 0:
        print("[Mesh][CLI] Error: stamp.width/stamp.height must be positive integers")
        return 1

    id_prefix = str(getattr(args, "id_prefix", "") or "").strip() or stamp_id

    loader = SceneLoader()
    scene = loader.apply_scene_defaults(raw_scene)

    entities_value = scene.get("entities")
    if entities_value is None:
        entities: list[dict[str, Any]] = []
        scene["entities"] = entities
    elif isinstance(entities_value, list):
        if any(not isinstance(row, dict) for row in entities_value):
            print(f"[Mesh][CLI] Error: scene.entities entries must be objects: {scene_path_display}")
            return 1
        entities = cast(list[dict[str, Any]], entities_value)
    else:
        print(f"[Mesh][CLI] Error: scene.entities must be a list: {scene_path_display}")
        return 1

    tilemap = scene.get("tilemap")
    if not isinstance(tilemap, dict):
        print(f"[Mesh][CLI] Error: scene has no tilemap section: {scene_path_display}")
        return 1

    dims_raw = resolve_dims(
        scene_path_display=scene_path_display,
        scene_path=resolved_scene,
        tilemap=tilemap,
    )
    if dims_raw is None:
        return 1
    dims = TilemapDims(width=dims_raw[0], height=dims_raw[1])

    migrate_legacy_layers(tilemap)
    tile_layers = tilemap.get("tile_layers")
    if not isinstance(tile_layers, list):
        print(f"[Mesh][CLI] Error: tilemap.tile_layers must be a list: {scene_path_display}")
        return 1

    # Prefab existence: load once and check all entity prefabs before mutating. ``content_roots``: a project's own
    # (room scaffold: the world's project, #900 F2); else the current content roots.
    prefab_error = stamp_prefab_error(stamp, getattr(args, "content_roots", None))
    if prefab_error:
        print(f"[Mesh][CLI] Error: {prefab_error}")
        return 1
    stamp_entities_value = stamp.get("entities") or []

    tile_size = resolve_tile_size(scene_path=resolved_scene, tilemap=tilemap)

    changed = False

    stamp_tiles_value = stamp.get("tiles", [])
    if stamp_tiles_value is None:
        stamp_tiles_value = []
    if not isinstance(stamp_tiles_value, list):
        print("[Mesh][CLI] Error: stamp.tiles must be an array when provided")
        return 1

    tiles_cache: dict[str, list[int]] = {}
    for idx, entry in enumerate(stamp_tiles_value):
        if not isinstance(entry, dict):
            print(f"[Mesh][CLI] Error: stamp.tiles[{idx}] must be an object")
            return 1

        layer_id = entry.get("layer_id")
        if not isinstance(layer_id, str) or not layer_id.strip():
            print(f"[Mesh][CLI] Error: stamp.tiles[{idx}].layer_id must be a non-empty string")
            return 1
        layer_id = layer_id.strip()

        x_value = entry.get("x")
        y_value = entry.get("y")
        w_value = entry.get("w")
        h_value = entry.get("h")
        tile_value = entry.get("tile")
        if x_value is None or y_value is None or w_value is None or h_value is None or tile_value is None:
            print(f"[Mesh][CLI] Error: stamp.tiles[{idx}] x/y/w/h/tile must be integers")
            return 1
        try:
            rel_x = int(x_value)
            rel_y = int(y_value)
            w = int(w_value)
            h = int(h_value)
            tile = int(tile_value)
        except (TypeError, ValueError):  # noqa: BLE001  # REASON: scene stamp command isolation
            _log_swallow("STMP-019", "apply tile coords parse", once=True)
            print(f"[Mesh][CLI] Error: stamp.tiles[{idx}] x/y/w/h/tile must be integers")
            return 1

        if w <= 0 or h <= 0:
            print(f"[Mesh][CLI] Error: stamp.tiles[{idx}] w/h must be > 0")
            return 1
        if rel_x < 0 or rel_y < 0 or rel_x + w > stamp_w or rel_y + h > stamp_h:
            print(f"[Mesh][CLI] Error: stamp.tiles[{idx}] rect out of stamp bounds")
            return 1

        x0 = origin_x + rel_x
        y0 = origin_y + rel_y
        x1 = x0 + w - 1
        y1 = y0 + h - 1

        try:
            layer = get_layer_by_id(tile_layers, layer_id)
        except KeyError:
            print(f"[Mesh][CLI] Error: tile layer not found: {layer_id}")
            return 1

        if layer_id not in tiles_cache:
            tiles_cache[layer_id] = ensure_tiles_array(layer, dims=dims)
        try:
            if fill_rect(tiles_cache[layer_id], dims=dims, x0=x0, y0=y0, x1=x1, y1=y1, tile=tile):
                changed = True
        except (IndexError, ValueError) as exc:  # REASON: scene stamp command isolation
            _log_swallow("STMP-020", "fill_rect bounds", once=True)
            print(f"[Mesh][CLI] Error: stamp tile rect out of bounds for layer '{layer_id}': {exc}")
            return 1

    for idx, entry in enumerate(stamp_entities_value):
        if not isinstance(entry, dict):
            continue
        prefab_id = str(entry.get("prefab_id") or "").strip()
        id_suffix = entry.get("id_suffix")
        if not isinstance(id_suffix, str) or not id_suffix.strip():
            print(f"[Mesh][CLI] Error: stamp.entities[{idx}].id_suffix must be a non-empty string")
            return 1
        id_suffix = id_suffix.strip()
        x_value = entry.get("x")
        y_value = entry.get("y")
        if x_value is None or y_value is None:
            print(f"[Mesh][CLI] Error: stamp.entities[{idx}].x/y must be integers")
            return 1
        try:
            rel_x = int(x_value)
            rel_y = int(y_value)
        except (TypeError, ValueError):  # noqa: BLE001  # REASON: scene stamp command isolation
            _log_swallow("STMP-021", "apply entity coords parse", once=True)
            print(f"[Mesh][CLI] Error: stamp.entities[{idx}].x/y must be integers")
            return 1
        if rel_x < 0 or rel_y < 0 or rel_x >= stamp_w or rel_y >= stamp_h:
            print(f"[Mesh][CLI] Error: stamp.entities[{idx}] position out of stamp bounds")
            return 1

        entity_id = stamp_entity_id(
            scene_path_display,
            id_prefix=id_prefix,
            id_suffix=id_suffix,
            origin_x=origin_x,
            origin_y=origin_y,
        )

        if tile_size is not None:
            tw, th = tile_size
            desired_x = (origin_x + rel_x + 0.5) * float(tw)
            desired_y = (origin_y + rel_y + 0.5) * float(th)
        else:
            desired_x = float(origin_x + rel_x)
            desired_y = float(origin_y + rel_y)

        existing = next((e for e in entities if isinstance(e, dict) and e.get("id") == entity_id), None)
        if existing is None:
            entities.append(
                {
                    "id": entity_id,
                    "prefab_id": prefab_id,
                    "layer": "entities",
                    "x": float(desired_x),
                    "y": float(desired_y),
                }
            )
            changed = True
            continue

        if str(existing.get("prefab_id") or "") != prefab_id:
            print(
                f"[Mesh][CLI] Error: stamp entity id already exists with different prefab: {entity_id} "
                f"(expected {prefab_id}, got {existing.get('prefab_id')})",
            )
            return 1

        if float(existing.get("x", desired_x)) != float(desired_x):
            existing["x"] = float(desired_x)
            changed = True
        if float(existing.get("y", desired_y)) != float(desired_y):
            existing["y"] = float(desired_y)
            changed = True

    if not changed:
        return 0

    _normalized_scene_path, errors = _tilemap_validate_scene_payload(scene_path_display, resolved_scene, scene)
    if errors:
        for scene_id, layer_key, field, message in errors:
            layer_label = layer_key or "-"
            print(f"[Mesh][Tilemap] ERROR: {scene_id} :: {layer_label} :: {field} :: {message}")
        return 1

    report = loader.validate_scene(scene, strict=False)
    if not report.ok:
        print(f"[Mesh][CLI] Error: scene validation failed after stamp: {scene_path_display}")
        for msg in report.errors:
            print(f"[Mesh][CLI] ERROR: {msg}")
        return 1

    compacted = compact_scene_payload(scene)
    write_json_atomic(resolved_scene, compacted, indent=2, sort_keys=True, trailing_newline=True)
    return 0


def _handle_scene_stamp_report(args: argparse.Namespace) -> int:
    """Compute a dry-run report of what `scene stamp` would change (no writes)."""
    scene_path_display = str(getattr(args, "scene_path", "") or "").strip()
    if not scene_path_display:
        print("[Mesh][CLI] Error: missing scene_path")
        return 2

    stamp_path_raw = str(getattr(args, "stamp", "") or "").strip()
    if not stamp_path_raw:
        print("[Mesh][CLI] Error: missing --stamp")
        return 2

    origin_x = int(getattr(args, "x"))
    origin_y = int(getattr(args, "y"))

    format_value = str(getattr(args, "format", "json") or "json").strip().lower()
    if format_value not in {"json", "text"}:
        print("[Mesh][CLI] Error: invalid --format")
        return 2

    id_prefix = str(getattr(args, "id_prefix", "") or "").strip()
    try:
        resolved_scene = resolve_path(scene_path_display)
        if not resolved_scene.exists():
            print(f"[Mesh][CLI] Error: scene not found: {scene_path_display}")
            return 1

        resolved_stamp = resolve_path(stamp_path_raw)
        if not resolved_stamp.exists():
            print(f"[Mesh][CLI] Error: stamp not found: {stamp_path_raw}")
            return 1

        try:
            raw_scene = json.loads(resolved_scene.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:  # noqa: BLE001  # REASON: scene stamp command isolation
            _log_swallow("STMP-022", "report scene JSON parse", once=True)
            print(f"[Mesh][CLI] Error: failed to parse scene JSON: {scene_path_display}: {exc}")
            return 1
        if not isinstance(raw_scene, dict):
            print(f"[Mesh][CLI] Error: scene JSON root must be an object: {scene_path_display}")
            return 1

        try:
            stamp = json.loads(resolved_stamp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:  # noqa: BLE001  # REASON: scene stamp command isolation
            _log_swallow("STMP-023", "report stamp JSON parse", once=True)
            print(f"[Mesh][CLI] Error: failed to parse stamp JSON: {stamp_path_raw}: {exc}")
            return 1
        if not isinstance(stamp, dict):
            print(f"[Mesh][CLI] Error: stamp JSON root must be an object: {stamp_path_raw}")
            return 1

        raw_scene["_mesh_source_path"] = scene_path_display
        stamp["_mesh_source_path"] = stamp_path_raw

        payload = compute_scene_stamp_report(raw_scene, stamp, origin_x, origin_y, id_prefix)
    except StampReportError as exc:
        print(f"[Mesh][CLI] Error: {exc.message}")
        return exc.exit_code

    if format_value == "json":
        print(json.dumps(payload, indent=2, sort_keys=True))
        return 0

    print(
        f"stamp-report scene={payload['scene_path']} stamp={payload['stamp_path']} origin=({origin_x},{origin_y}) "
        f"tile_changes={len(payload['tile_changes'])} entity_changes={len(payload['entity_changes'])}",
    )
    for row in payload["tile_changes"]:
        print(
            f"tile {row['layer_id']} ({row['x']},{row['y']}) {row['before']}->{row['after']}",
        )
    for row in payload["entity_changes"]:
        print(
            f"entity {row['action']} {row['id']} prefab={row['prefab_id']} x={row['x']:.3f} y={row['y']:.3f}",
        )
    return 0
