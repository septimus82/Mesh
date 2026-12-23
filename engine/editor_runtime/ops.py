from __future__ import annotations

from typing import Any

from engine.swallowed_exceptions import _log_swallow

from .. import json_io
from ..logging_tools import get_logger
from ..scene_runtime.room_edits import has_room

logger = get_logger(__name__)


def nudge_selected(controller: Any, dx: float, dy: float) -> None:
    if not controller.active or not controller.selected_entity:
        return

    old_x = controller.selected_entity.center_x
    old_y = controller.selected_entity.center_y
    new_x = old_x + dx
    new_y = old_y + dy
    entity_name = getattr(controller.selected_entity, "mesh_name", "")

    # Use scene controller to apply mutation so it syncs with entity data
    controller.window.scene_controller.apply_entity_mutation(
        controller.selected_entity,
        x=new_x,
        y=new_y,
    )

    controller._push_command(
        {
            "type": "MoveEntity",
            "entity_name": entity_name,
            "before": {"x": old_x, "y": old_y},
            "after": {"x": new_x, "y": new_y},
        }
    )


def _save_room(controller: Any, path: str) -> str:
    """Write the room, and say what is wrong. Returns what to say when it all went well, "" when it didn't."""
    from ..game_runtime.scene_ops import ROOM_UNREADABLE, room_unreadable  # noqa: PLC0415  # (lazy: only when writing)
    from ..i18n import tr  # noqa: PLC0415
    from ..migrations import migrate_payload  # noqa: PLC0415
    from ..project_ownership import held_by  # noqa: PLC0415
    from ..schema_validation import not_in_the_format  # noqa: PLC0415
    from ..tooling_runtime.entity_persist import PersistResult, persist_scene_payload  # noqa: PLC0415

    window, scene_controller = controller.window, controller.window.scene_controller
    edits = scene_controller.open_edits
    room = edits.room(scene_controller) if edits is not None else scene_controller.get_authored_scene_payload()
    if room_unreadable(scene_controller):
        result = PersistResult(ok=False, path=path, wrote=False, errors=[ROOM_UNREADABLE])
    else:
        result = persist_scene_payload(path, room, held=held_by(window), allow_unloadable=True,
                                       before=controller.room_edits.file_before(path))
    if not result.ok:
        _say(controller, f"Room not saved: {'; '.join(result.errors)}", "error")
        return ""
    if result.errors:  # (its lights and background planes have fields the room format doesn't: saved, as ever)
        fields = not_in_the_format(migrate_payload("scene", room), "scene.schema.json")
        _say(controller, f"Room saved, but it won't open in the game until this is put right: {fields}", "warning")
    if unsaved := edits.unsaved if edits is not None else scene_controller.unsaved_edits:
        _say(controller, f"Room saved without these changes: {'; '.join(unsaved)}", "error")
        return ""
    return tr("UI_SCENE_SAVED") if result.wrote else "Nothing to save: the room is as its file has it"


def _say(controller: Any, text: str, severity: str) -> None:
    """Where the editor shows its messages (the game's own are not drawn while it is open), and in the log."""
    logger.warning("[Editor] %s", text)
    feedback = getattr(controller, "feedback", None)
    if feedback is not None:
        getattr(feedback, severity)(text, ttl=12.0)


def save_current_scene(controller: Any) -> None:
    if not controller.active:
        return

    path = controller.window.scene_controller.current_scene_path
    if not path:
        logger.info("[Editor] Error: No scene path to save to.")
        return

    from ..i18n import tr  # noqa: PLC0415

    said = tr("UI_SCENE_SAVED")
    try:
        if has_room(controller.window.scene_controller):  # (the room, and what was edited in it)
            said = _save_room(controller, path)
            if not said:
                return
        else:  # (a stand-in scene controller)
            json_io.write_json_atomic(path, controller.window.scene_controller.build_scene_snapshot())
        logger.info("[Editor] Scene saved to '%s'", path)
        mark_clean = getattr(controller, "_mark_clean", None)
        if callable(mark_clean):
            mark_clean()
        else:
            controller.scene_dirty = False
        try:
            hud = getattr(controller.window, "player_hud", None)
            enqueue = getattr(hud, "enqueue_toast", None) if hud is not None else None
            if callable(enqueue):
                enqueue(said, seconds=2.0)
            feedback = getattr(controller, "feedback", None)
            if feedback is not None:  # (the one that is drawn while the editor is open)
                feedback.info(said, ttl=2.0)
        except Exception:  # noqa: BLE001  # REASON: optional save toast notifications should not block a completed scene save
            _log_swallow("OPSX-001", "engine/editor_runtime/ops.py pass-only blanket swallow")
            pass
    except Exception as exc:  # noqa: BLE001  # REASON: scene save failures should log without crashing editor runtime commands
        _say(controller, f"Room not saved: {type(exc).__name__}: {exc}. In the console, scene save copy.json still saves a copy "
                         "of what runs", "error")


def toggle_palette(controller: Any) -> None:
    if not controller.active:
        return
    controller.palette_active = not controller.palette_active
    if controller.palette_active:
        inspector = getattr(controller, "inspector", None)
        if inspector is not None:
            inspector.set_inspector_active(False)
        controller.hierarchy_active = False
        controller.palette_filter_active = False
        refresh = getattr(controller, "_refresh_palette_list", None)
        if callable(refresh):
            refresh()
        logger.info("[Editor] Palette OPEN")
    else:
        controller.palette_filter_active = False
        logger.info("[Editor] Palette CLOSED")


def move_palette_selection(controller: Any, delta: int) -> None:
    if not controller.palette_active:
        return
    items = controller.prefab_palette
    getter = getattr(controller, "_get_palette_items", None)
    if callable(getter):
        items = getter()
    count = len(items)
    if count == 0:
        return
    controller.palette_index = (controller.palette_index + delta) % count


def select_palette_index(controller: Any, index: int) -> None:
    if not controller.palette_active:
        return
    items = controller.prefab_palette
    getter = getattr(controller, "_get_palette_items", None)
    if callable(getter):
        items = getter()
    if 0 <= index < len(items):
        controller.palette_index = index


def toggle_lights_tool(controller: Any) -> None:
    if not controller.active:
        return
    controller._toggle_lights_mode(not controller.lights_tool_active)


def toggle_occluder_tool(controller: Any) -> None:
    if not controller.active:
        return
    controller._toggle_occluder_mode(not controller.occluder_tool_active)


def place_entity_at_mouse(controller: Any, x: float, y: float) -> None:
    if not controller.active or not controller.palette_active:
        return

    items = controller.prefab_palette
    getter = getattr(controller, "_get_palette_items", None)
    if callable(getter):
        items = getter()
    if not (0 <= controller.palette_index < len(items)):
        return

    prefab = items[controller.palette_index]
    world_x, world_y = controller.window.screen_to_world(x, y)

    # Snap to grid
    grid = controller.grid_size
    snap_x = round(world_x / grid) * grid
    snap_y = round(world_y / grid) * grid

    entity_def = dict(prefab["entity"])
    entity_def["x"] = snap_x
    entity_def["y"] = snap_y

    # Ensure unique name
    base_name = entity_def.get("name", "Entity")
    existing_count = len(list(controller.window.scene_controller.all_sprites))
    entity_def["name"] = f"{base_name}_{existing_count + 1}"

    sprite = controller._create_entity_internal(entity_def)
    if sprite:
        logger.info("[Editor] Placed %s at (%s, %s)", prefab["display_name"], snap_x, snap_y)
        controller._push_command(
            {
                "type": "AddEntity",
                "entity_name": entity_def["name"],
                "data": entity_def,
            }
        )


def duplicate_selected(controller: Any) -> None:
    if not controller.active or not controller.selected_entity:
        return

    sprite = controller.selected_entity
    entity_data = getattr(sprite, "mesh_entity_data", None)
    if not isinstance(entity_data, dict):
        logger.info("[Editor] Cannot duplicate: missing entity data")
        return

    new_data = dict(entity_data)

    # Offset position
    new_data["x"] = float(new_data.get("x", 0)) + controller.grid_size
    new_data["y"] = float(new_data.get("y", 0)) - controller.grid_size

    # New name
    base_name = new_data.get("name", "Entity")
    new_data["name"] = f"{base_name}_copy"

    # Create
    new_sprite = controller._create_entity_internal(new_data)
    if new_sprite:
        controller.selected_entity = new_sprite  # Select the new one
        controller.shape.reset_zone_selection_state()
        controller.shape.sync_zone_selection_state(controller.selected_entity)
        logger.info("[Editor] Duplicated entity to %s", new_data["name"])
        controller._push_command(
            {
                "type": "AddEntity",
                "entity_name": new_data["name"],
                "data": new_data,
            }
        )


def delete_selected(controller: Any) -> None:
    if not controller.active or not controller.selected_entity:
        return

    sprite = controller.selected_entity
    name = getattr(sprite, "mesh_name", "<unnamed>")
    entity_data = getattr(sprite, "mesh_entity_data", {})

    controller._delete_entity_internal(sprite)
    logger.info("[Editor] Deleted entity: %s", name)

    controller._push_command(
        {
            "type": "DeleteEntity",
            "entity_name": name,
            "data": entity_data,
        }
    )


def undo_last(controller: Any) -> None:
    undo_ctrl = getattr(controller, "undo", None)
    if undo_ctrl is not None and hasattr(undo_ctrl, "undo"):
        undo_ctrl.undo()
        return
    if not controller.undo_stack:
        logger.info("[Editor] Nothing to undo.")
        return

    cmd = controller.undo_stack.pop()
    controller._revert_command(cmd)
    controller.redo_stack.append(cmd)
    logger.info("[Editor] Undid %s", cmd["type"])
    mark_dirty = getattr(controller, "_mark_dirty", None)
    if callable(mark_dirty):
        mark_dirty()
    else:
        controller.scene_dirty = True


def redo_last(controller: Any) -> None:
    undo_ctrl = getattr(controller, "undo", None)
    if undo_ctrl is not None and hasattr(undo_ctrl, "redo"):
        undo_ctrl.redo()
        return
    if not controller.redo_stack:
        logger.info("[Editor] Nothing to redo.")
        return

    cmd = controller.redo_stack.pop()
    controller._apply_command(cmd)
    controller.undo_stack.append(cmd)
    logger.info("[Editor] Redid %s", cmd["type"])
    mark_dirty = getattr(controller, "_mark_dirty", None)
    if callable(mark_dirty):
        mark_dirty()
    else:
        controller.scene_dirty = True
