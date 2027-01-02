"""Validated operations on Mesh project documents (scenes and the world file).

This is the one mutation layer for authored content: the Studio editor calls it,
and the AI/CLI layers are meant to call it too. Every operation is pure: it takes
documents, returns new documents, and never touches disk or a running game. An
operation that would leave a scene with new validation errors raises OpError
instead, with a message fit to show a user.
"""

from __future__ import annotations

import copy
import json
import math
import posixpath
import re
from typing import Any, Collection, Iterable

from engine import project_context
from engine.behaviours import load_builtin_behaviours
from engine.behaviours.dialogue import Dialogue, parse_counter_amounts
from engine.behaviours.registry import get_behaviour_info, list_behaviours
from engine.entity_naming import game_name
from engine.inventory import parse_item_specs
from engine.json_io import copy_json
from engine.log_utils import get_logger
from engine.pathfinding.nav_grid import NavGrid, build_nav_grid_from_scene_payload
from engine.physics_model import Aabb
from engine.physics_runtime import footprint
from engine.player_identity import is_player_payload, primary_player_payload

# The op contract (T3c S1) lives in engine.project_ops_base. engine.project_ops is the permanent op namespace: it
# re-exports every name there as the same object, for callers and for this module's own ops.
from engine.project_ops_base import _LOADER as _LOADER
from engine.project_ops_base import _PLAYERS as _PLAYERS
from engine.project_ops_base import _RETIRED as _RETIRED
from engine.project_ops_base import _ROOM as _ROOM
from engine.project_ops_base import _SCOPE as _SCOPE
from engine.project_ops_base import _UNSET as _UNSET
from engine.project_ops_base import PLAYER_PREFAB as PLAYER_PREFAB
from engine.project_ops_base import ROOM_PLAYER_FIELDS as ROOM_PLAYER_FIELDS
from engine.project_ops_base import Doc as Doc
from engine.project_ops_base import OpError as OpError
from engine.project_ops_base import _behaviour_config as _behaviour_config
from engine.project_ops_base import _checked as _checked
from engine.project_ops_base import _drop_behaviour as _drop_behaviour
from engine.project_ops_base import _format_id_number as _format_id_number
from engine.project_ops_base import _had as _had
from engine.project_ops_base import _merge_objects as _merge_objects
from engine.project_ops_base import _null_inside as _null_inside
from engine.project_ops_base import _number as _number
from engine.project_ops_base import _put_move as _put_move
from engine.project_ops_base import _put_show_when as _put_show_when
from engine.project_ops_base import _retired_here as _retired_here
from engine.project_ops_base import _sanitize_entity_id_token as _sanitize_entity_id_token
from engine.project_ops_base import _schema_problem as _schema_problem
from engine.project_ops_base import both as both
from engine.project_ops_base import both_names as both_names
from engine.project_ops_base import build_prefab_entity_definition as build_prefab_entity_definition
from engine.project_ops_base import entities as entities
from engine.project_ops_base import entity_behaviours as entity_behaviours
from engine.project_ops_base import entity_ref as entity_ref
from engine.project_ops_base import find_by_ref as find_by_ref
from engine.project_ops_base import find_entity as find_entity
from engine.project_ops_base import in_project as in_project
from engine.project_ops_base import in_room as in_room
from engine.project_ops_base import make_entity_id as make_entity_id
from engine.project_ops_base import retired_ids as retired_ids
from engine.project_ops_base import room_player as room_player
from engine.project_ops_base import scene_errors as scene_errors
from engine.project_ops_base import scoped_id as scoped_id
from engine.project_ops_base import show_when as show_when
from engine.project_ops_base import slug as slug
from engine.project_ops_base import start_room as start_room
from engine.project_ops_base import thin_player as thin_player
from engine.project_ops_base import unique_entity_id as unique_entity_id
from engine.project_ops_base import way_out_of_a_shared_id as way_out_of_a_shared_id
from engine.project_ops_base import world_rooms as world_rooms

# The data documents' ops (the items: engine.project_ops_data) live there; re-exported here as the same objects,
# permanently.
from engine.project_ops_data import CARRY as CARRY
from engine.project_ops_data import ITEM_SETTINGS as ITEM_SETTINGS
from engine.project_ops_data import USES as USES
from engine.project_ops_data import add_item_to as add_item_to
from engine.project_ops_data import carry_of as carry_of
from engine.project_ops_data import find_item as find_item
from engine.project_ops_data import item_uses as item_uses
from engine.project_ops_data import item_view as item_view
from engine.project_ops_data import item_warnings as item_warnings
from engine.project_ops_data import remove_item_from as remove_item_from
from engine.project_ops_data import set_item_in as set_item_in
from engine.project_ops_data import setting_in_file as setting_in_file
from engine.project_ops_data import use_of as use_of

# The room's 2D environment ops (T3c S2) live in engine.project_ops_environment; re-exported here as the same
# objects, permanently.
from engine.project_ops_environment import _PLAIN_WEATHER as _PLAIN_WEATHER
from engine.project_ops_environment import AMBIENT_PRESETS as AMBIENT_PRESETS
from engine.project_ops_environment import FLICKER_DEFAULTS as FLICKER_DEFAULTS
from engine.project_ops_environment import LIGHT_COLOURS as LIGHT_COLOURS
from engine.project_ops_environment import RAIN_STRENGTHS as RAIN_STRENGTHS
from engine.project_ops_environment import SHADOW_QUALITY as SHADOW_QUALITY
from engine.project_ops_environment import SHADOW_SOFTNESS as SHADOW_SOFTNESS
from engine.project_ops_environment import WEATHER_KINDS as WEATHER_KINDS
from engine.project_ops_environment import WEATHER_STRENGTHS as WEATHER_STRENGTHS
from engine.project_ops_environment import _check_behaviour_config as _check_behaviour_config
from engine.project_ops_environment import _colour as _colour
from engine.project_ops_environment import _custom_from as _custom_from
from engine.project_ops_environment import _light as _light
from engine.project_ops_environment import _particles_of as _particles_of
from engine.project_ops_environment import _settings_of as _settings_of
from engine.project_ops_environment import _sound_path as _sound_path
from engine.project_ops_environment import _sync_water_solid as _sync_water_solid
from engine.project_ops_environment import _water_blocks as _water_blocks
from engine.project_ops_environment import add_light as add_light
from engine.project_ops_environment import campfire_of as campfire_of
from engine.project_ops_environment import duplicate_light as duplicate_light
from engine.project_ops_environment import flicker_name as flicker_name
from engine.project_ops_environment import indoor_weather as indoor_weather
from engine.project_ops_environment import lights as lights
from engine.project_ops_environment import rain_strength as rain_strength
from engine.project_ops_environment import remove_light as remove_light
from engine.project_ops_environment import remove_water as remove_water
from engine.project_ops_environment import rgb as rgb
from engine.project_ops_environment import set_campfire as set_campfire
from engine.project_ops_environment import set_light as set_light
from engine.project_ops_environment import set_particles as set_particles
from engine.project_ops_environment import set_rain as set_rain
from engine.project_ops_environment import set_room_lighting as set_room_lighting
from engine.project_ops_environment import set_sound_emitter as set_sound_emitter
from engine.project_ops_environment import set_water as set_water
from engine.project_ops_environment import set_water_reflections as set_water_reflections
from engine.project_ops_environment import set_weather as set_weather
from engine.project_ops_environment import set_weather_exposure as set_weather_exposure
from engine.project_ops_environment import set_weather_sounds as set_weather_sounds
from engine.project_ops_environment import set_wet_ground as set_wet_ground
from engine.project_ops_environment import set_wind as set_wind
from engine.project_ops_environment import sound_emitter_of as sound_emitter_of
from engine.project_ops_environment import water_of as water_of
from engine.project_ops_environment import weather_of as weather_of
from engine.project_ops_environment import weather_sounds_of as weather_sounds_of

# The room's settings.hd2d ops (T3c S3) live in engine.project_ops_hd2d; re-exported here as the same objects,
# permanently.
from engine.project_ops_hd2d import _DRAWN as _DRAWN
from engine.project_ops_hd2d import _MODELS_READ as _MODELS_READ
from engine.project_ops_hd2d import _RIVER_LOOK as _RIVER_LOOK
from engine.project_ops_hd2d import CAMERA_PRESETS as CAMERA_PRESETS
from engine.project_ops_hd2d import GROUND_REACH_M as GROUND_REACH_M
from engine.project_ops_hd2d import INDOOR_PITCH as INDOOR_PITCH
from engine.project_ops_hd2d import PX_PER_M as PX_PER_M
from engine.project_ops_hd2d import STROKE_DABS as STROKE_DABS
from engine.project_ops_hd2d import SUN_PRESETS as SUN_PRESETS
from engine.project_ops_hd2d import _checked_structures as _checked_structures
from engine.project_ops_hd2d import _drawn_triangles as _drawn_triangles
from engine.project_ops_hd2d import _fall_start as _fall_start
from engine.project_ops_hd2d import _ground_footprint as _ground_footprint
from engine.project_ops_hd2d import _ground_heights as _ground_heights
from engine.project_ops_hd2d import _ground_terrain_without as _ground_terrain_without
from engine.project_ops_hd2d import _hd2d_block as _hd2d_block
from engine.project_ops_hd2d import _model_read as _model_read
from engine.project_ops_hd2d import _out_of_place as _out_of_place
from engine.project_ops_hd2d import _parsed_ground as _parsed_ground
from engine.project_ops_hd2d import _parsed_rivers as _parsed_rivers
from engine.project_ops_hd2d import _scatter_rules as _scatter_rules
from engine.project_ops_hd2d import _structure_number as _structure_number
from engine.project_ops_hd2d import _sun_angles as _sun_angles
from engine.project_ops_hd2d import _with_rivers as _with_rivers
from engine.project_ops_hd2d import add_river as add_river
from engine.project_ops_hd2d import anchoring_ids as anchoring_ids
from engine.project_ops_hd2d import anchoring_structure_ids as anchoring_structure_ids
from engine.project_ops_hd2d import bloom_of as bloom_of
from engine.project_ops_hd2d import body_scale_of as body_scale_of
from engine.project_ops_hd2d import carve_river_bed as carve_river_bed
from engine.project_ops_hd2d import clear_scatter as clear_scatter
from engine.project_ops_hd2d import clear_scatter_in_rivers as clear_scatter_in_rivers
from engine.project_ops_hd2d import clear_terrain_paint as clear_terrain_paint
from engine.project_ops_hd2d import depth_of_field_of as depth_of_field_of
from engine.project_ops_hd2d import find_entity_or_none as find_entity_or_none
from engine.project_ops_hd2d import find_structure as find_structure
from engine.project_ops_hd2d import flatten_all_terrain as flatten_all_terrain
from engine.project_ops_hd2d import haze_of as haze_of
from engine.project_ops_hd2d import hd2d_camera_of as hd2d_camera_of
from engine.project_ops_hd2d import hd2d_sun_of as hd2d_sun_of
from engine.project_ops_hd2d import left_out_of_place as left_out_of_place
from engine.project_ops_hd2d import paint_terrain_stroke as paint_terrain_stroke
from engine.project_ops_hd2d import place_structure as place_structure
from engine.project_ops_hd2d import post_of as post_of
from engine.project_ops_hd2d import remove_river as remove_river
from engine.project_ops_hd2d import remove_structure as remove_structure
from engine.project_ops_hd2d import remove_waterfall as remove_waterfall
from engine.project_ops_hd2d import rivers as rivers
from engine.project_ops_hd2d import scatter_context as scatter_context
from engine.project_ops_hd2d import scatter_obstructions as scatter_obstructions
from engine.project_ops_hd2d import scatter_report as scatter_report
from engine.project_ops_hd2d import scatter_stroke as scatter_stroke
from engine.project_ops_hd2d import sculpt_terrain as sculpt_terrain
from engine.project_ops_hd2d import sculpt_terrain_stroke as sculpt_terrain_stroke
from engine.project_ops_hd2d import set_body_scale as set_body_scale
from engine.project_ops_hd2d import set_depth_of_field as set_depth_of_field
from engine.project_ops_hd2d import set_hd2d_backdrop as set_hd2d_backdrop
from engine.project_ops_hd2d import set_hd2d_bloom as set_hd2d_bloom
from engine.project_ops_hd2d import set_hd2d_camera as set_hd2d_camera
from engine.project_ops_hd2d import set_hd2d_haze as set_hd2d_haze
from engine.project_ops_hd2d import set_hd2d_post as set_hd2d_post
from engine.project_ops_hd2d import set_hd2d_shadows as set_hd2d_shadows
from engine.project_ops_hd2d import set_hd2d_sun as set_hd2d_sun
from engine.project_ops_hd2d import set_motion as set_motion
from engine.project_ops_hd2d import set_river as set_river
from engine.project_ops_hd2d import set_scatter as set_scatter
from engine.project_ops_hd2d import set_structure as set_structure
from engine.project_ops_hd2d import set_terrain_edges as set_terrain_edges
from engine.project_ops_hd2d import set_terrain_paint as set_terrain_paint
from engine.project_ops_hd2d import set_waterfall as set_waterfall
from engine.project_ops_hd2d import settle_on_ground as settle_on_ground
from engine.project_ops_hd2d import structures as structures
from engine.project_ops_hd2d import terrain_anchoring as terrain_anchoring
from engine.project_ops_hd2d import unique_river_id as unique_river_id
from engine.project_ops_hd2d import unique_structure_id as unique_structure_id

# The quests file's ops (engine.project_ops_quests), likewise.
from engine.project_ops_quests import QUEST_SETTINGS as QUEST_SETTINGS
from engine.project_ops_quests import STARTS as STARTS
from engine.project_ops_quests import add_quest_to as add_quest_to
from engine.project_ops_quests import answers_of as answers_of
from engine.project_ops_quests import behaviour_flags as behaviour_flags
from engine.project_ops_quests import deep_merge as deep_merge
from engine.project_ops_quests import done_of as done_of
from engine.project_ops_quests import event_uses as event_uses
from engine.project_ops_quests import find_quest as find_quest
from engine.project_ops_quests import free_id as free_id
from engine.project_ops_quests import is_link as is_link
from engine.project_ops_quests import link_quest_in as link_quest_in
from engine.project_ops_quests import linked_answers as linked_answers
from engine.project_ops_quests import links_of as links_of
from engine.project_ops_quests import listened_answers as listened_answers
from engine.project_ops_quests import missing_quest_warnings as missing_quest_warnings
from engine.project_ops_quests import quest_item_uses as quest_item_uses
from engine.project_ops_quests import quest_uses as quest_uses
from engine.project_ops_quests import quest_view as quest_view
from engine.project_ops_quests import quest_warnings as quest_warnings
from engine.project_ops_quests import quests_listening as quests_listening
from engine.project_ops_quests import quests_of as quests_of
from engine.project_ops_quests import remove_quest_from as remove_quest_from
from engine.project_ops_quests import set_quest_in as set_quest_in
from engine.project_ops_quests import set_step_done_in as set_step_done_in
from engine.project_ops_quests import start_of as start_of
from engine.project_ops_quests import steps_gone as steps_gone
from engine.project_ops_quests import trigger_of as trigger_of
from engine.project_ops_quests import unlink_in as unlink_in
from engine.project_ops_templates import MISSING as MISSING
from engine.project_ops_templates import PLACE_KEYS as PLACE_KEYS
from engine.project_ops_templates import PLACE_WHOLE as PLACE_WHOLE
from engine.project_ops_templates import NothingToTake as NothingToTake
from engine.project_ops_templates import Plan as Plan
from engine.project_ops_templates import Setting as Setting
from engine.project_ops_templates import Spot as Spot
from engine.project_ops_templates import _apply_to_scene as _apply_to_scene
from engine.project_ops_templates import add_template_to as add_template_to
from engine.project_ops_templates import apply_settings as apply_settings
from engine.project_ops_templates import changed_rows as changed_rows
from engine.project_ops_templates import check_entry as check_entry
from engine.project_ops_templates import differences as differences
from engine.project_ops_templates import find_template as find_template
from engine.project_ops_templates import no_params as no_params
from engine.project_ops_templates import no_twins as no_twins
from engine.project_ops_templates import owns as owns
from engine.project_ops_templates import place_words as place_words
from engine.project_ops_templates import plan_update as plan_update
from engine.project_ops_templates import remove_from as remove_from
from engine.project_ops_templates import rename_in as rename_in
from engine.project_ops_templates import replace_entry as replace_entry
from engine.project_ops_templates import resolved as resolved
from engine.project_ops_templates import settings_of as settings_of
from engine.project_ops_templates import template_entity_after as template_entity_after
from engine.project_ops_templates import template_summary as template_summary
from engine.project_ops_templates import template_uses as template_uses
from engine.project_ops_templates import template_view as template_view
from engine.project_ops_templates import templates_of as templates_of
from engine.project_ops_templates import without_links as without_links
from engine.tilemap_edit import TilemapDims, ensure_tiles_array, get_layer_by_id, set_tile
from engine.tilemap_flood_fill import flood_fill_indices

_LOG = get_logger(__name__)

# The flags a conversation's setting names, by the game's own reader, to show them (``flag_names`` checks what is written).
flags_of = Dialogue._normalize_flag_list

DOOR_SPRITE = "assets/sprites/door.png"

# Maps use the engine's existing tilemap format: the scene's inline ``tile_layers`` hold
# the painted tiles (they override the map file's layers), and a small Tiled-format map
# file next to the room supplies the size and the tileset. Tile ids are Tiled gids
# (first gid 1); 0 is an empty cell.
TILESET_SOURCE = "assets/tilesets/starter.json"
TILE_SIZE = 32
GROUND, WALLS, OVERHEAD = "ground", "walls", "overhead"
# (id, z, collision). WALLS is the collision layer: anything painted there blocks. OVERHEAD
# has z >= 0, so the runtime draws it after characters (roofs, treetops); it never blocks.
MAP_LAYERS = ((GROUND, -20, False), (WALLS, -10, True), (OVERHEAD, 10, False))
STARTER_GRASS, STARTER_FLOOR, STARTER_WALL = 1, 5, 9  # gids in the starter tileset
# Arrival spot relative to its door: far enough that a 64px player doesn't touch a
# walk-in door (which would send them straight back).
ARRIVAL_OFFSET = (0.0, -96.0)


# --- id collection (#462 R3; the id scoping itself is engine.project_ops_base's) ----------------


def scoped_ids(room_key: str, scene: Doc) -> set[str]:
    """The ids of the structures, rivers and conversation lines in a room, each as ``scoped_id`` (Mesh Studio keeps
    every one it has seen this session, with the objects' ids: ``Project.ids_seen``)."""
    found = {scoped_id("structure", room_key, str(s["id"])) for s in structures(scene)
             if isinstance(s, dict) and s.get("id")}
    found.update(scoped_id("river", room_key, str(r["id"])) for r in rivers(scene) if r.get("id"))
    for entity in entities(scene):
        nodes = (_dialogue_doc(entity) or {}).get("nodes")
        if isinstance(nodes, dict) and entity.get("id"):
            found.update(scoped_id("line", room_key, str(entity["id"]), str(node)) for node in nodes)
    return found


def player_line_ids(definition: Doc | None) -> set[str]:
    """The shared player's conversation lines, as Mesh Studio keeps them (#462 R3): its conversation is one in every
    room (rooms hold only a reference to the player; the definition holds what it says), so its lines are scoped to
    the project, ``"player-line", id``, not to a room and object as another conversation's are."""
    nodes = (_dialogue_doc(definition) or {}).get("nodes") if isinstance(definition, dict) else None
    return {_SCOPE.join(("player-line", str(node))) for node in nodes} if isinstance(nodes, dict) else set()


def _lines_had(entity_id: str) -> set[str]:
    """The line ids ``entity_id``'s conversation had this session: the shared player's in any room, another object's
    in this room; none, outside Mesh Studio's edits."""
    if _ROOM.get() is None or not entity_id:
        return set()
    if entity_id in _PLAYERS.get():
        return _had("player-line" + _SCOPE)
    return _retired_here("line", entity_id)


# --- entities -------------------------------------------------------------------------------


def ensure_entity_ids(scene: Doc, scene_key: str) -> Doc:
    """Give every entity a stable id (older scenes may lack them); editing needs one."""
    out = copy.deepcopy(scene)
    for entity in entities(out):
        if not entity.get("id"):
            base = make_entity_id(scene_key, str(entity.get("name") or "object"), entity.get("x", 0), entity.get("y", 0))
            entity["id"] = unique_entity_id(out, base)
    return out


ELEVATION_LIMITS = (-4000, 4000)  # px an object may stand above (or, in a hollow, below) the room's ground: one limit for every place


def place_prefab(scene: Doc, scene_key: str, prefab: Doc, x: float, y: float, elevation: float = 0.0) -> tuple[Doc, str]:
    """A new object of a project object type (prefab), at ``(x, y)``; returns its id. In an HD-2D room
    ``elevation`` (px) puts it on a floor that far up (a platform 2 m up is 64): it stands on that floor."""
    prefab_id = str(prefab.get("id") or "object")
    out = copy.deepcopy(scene)
    entity_id = unique_entity_id(out, make_entity_id(scene_key, prefab_id, x, y))
    entity = build_prefab_entity_definition(prefab, prefab_id, x, y, out, entity_id=entity_id)
    talk, held = _dialogue_doc(entity), prefab.get("entity")
    if talk is not None and isinstance(held, dict) and held.get("name") and talk.get("speaker") == held["name"]:
        talk["speaker"] = entity["name"]  # (it speaks for itself, "Person_1" too: a name given later is followed then)
    if prefab.get("id") and prefab_id != PLAYER_PREFAB:
        entity["placed_from"] = prefab_id  # (a note of where it came from, no live link: ``engine.project_ops_templates``)
    if elevation:
        height = _number(elevation, "The height (elevation)", *ELEVATION_LIMITS)
        if height:
            entity["elevation"] = round(height, 2)
    out.setdefault("entities", []).append(entity)
    return _checked(scene, out), entity_id


def paste_entity(scene: Doc, scene_key: str, entity: Doc, x: float, y: float,
                 elevation: float | None = None, listened: Iterable[str] = ()) -> tuple[Doc, str]:
    """A copy of ``entity`` (from this or another room) at ``(x, y)``, with a fresh id and name. ``elevation`` (px; an
    HD-2D room): the floor it stands on, instead of the one it was copied from; None keeps the copy's own.
    ``listened``: answer ids a quest listens to (given by the project); the copy's answers don't take those. A renamed
    original's kept name goes to the copy only if nobody in this room has it (a cut and paste moves somebody; a copy is found
    by its own name)."""
    if is_player_payload(entity):
        raise OpError("A room has one player; the player can't be copied.")
    if entity.get("spawn_id") or entity.get("tag") == "spawn_point":
        raise OpError("Arrival spots belong to their door; copy the door instead.")
    out = copy.deepcopy(scene)
    pasted = copy.deepcopy(entity)
    base = str(entity.get("name") or "Object")
    names, n, name = {e.get(key) for e in entities(out) for key in ("name", "mesh_name")}, 2, base
    while name in names:
        name, n = f"{base} {n}", n + 1
    if pasted.get("mesh_name") in {game_name(_with_template(e)) for e in entities(out)}:
        pasted.pop("mesh_name", None)  # (a copy is found by its own name, not by the one the original was renamed from)
    pasted.update(name=name, x=round(float(x), 2), y=round(float(y), 2))
    talk = _dialogue_doc(pasted)
    if talk is not None and talk.get("speaker") == entity.get("name"):  # (who spoke for themselves does so under the new name, as after a rename)
        talk["speaker"] = name
    heard = set(listened)
    for answer in answers_of(pasted):  # (the copy doesn't take an id a quest listens to: that quest stays with the original)
        if answer.get("id") in heard:
            answer.pop("id", None)
    if elevation is not None:
        pasted.pop("elevation", None)
        if elevation:
            pasted["elevation"] = round(_number(elevation, "The height (elevation)", *ELEVATION_LIMITS), 2)
    pasted["id"] = unique_entity_id(out, make_entity_id(scene_key, slug(base), x, y))
    out.setdefault("entities", []).append(pasted)
    return _checked(scene, out), pasted["id"]


def set_entity_fields(scene: Doc, entity_id: str, **fields: Any) -> Doc:
    """Set top-level fields of an object (sprite, sprite_sheet, solid, scale...); None removes one.

    The scene schema checks the result, so an unknown field or a wrong type is refused.
    """
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    for name, value in fields.items():
        if name in ("id", "behaviours", "behaviour_config"):
            raise OpError(f"'{name}' has its own operations.")
        if value is None:
            entity.pop(name, None)
        else:
            entity[name] = copy.deepcopy(value)
    return _checked(scene, out)


def give_entity_new_id(scene: Doc, scene_key: str, index: int) -> Doc:
    """Give the object at ``index`` in the room's list of objects (the first is 0) an id of its own, when another object has
    the same id (an older room): the way out of a shared id, since every other change by that id is refused. Nothing else
    about the object changes."""
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(entities(scene)):
        raise OpError(f"index must be the place of an object in this room, 0 to {len(entities(scene)) - 1}.")
    out = copy.deepcopy(scene)
    entity = entities(out)[index]
    old = entity.get("id")
    if not old or sum(1 for e in entities(out) if e.get("id") == old) < 2:
        raise OpError(f"The object at {index} has an id of its own already ('{old}'): nothing to change.")
    entity["id"] = unique_entity_id(out, make_entity_id(scene_key, str(entity.get("name") or "object"), entity.get("x", 0),
                                                         entity.get("y", 0)))
    return out


def remove_entity(scene: Doc, entity_id: str) -> Doc:
    """Delete an object from the room."""
    find_entity(scene, entity_id)
    out = copy.deepcopy(scene)
    out["entities"] = [e for e in entities(out) if e.get("id") != entity_id]
    return out


def move_entity(scene: Doc, entity_id: str, x: float, y: float) -> Doc:
    """Move an object to ``(x, y)`` (world pixels; y points up)."""
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    entity["x"], entity["y"] = round(float(x), 2), round(float(y), 2)
    return _checked(scene, out)


NAME_LIMIT = 80


def _with_template(entity: Doc) -> Doc:
    from engine.prefabs import with_prefab  # noqa: PLC0415

    found: Doc = with_prefab(entity)
    return found


def game_name_of(scene: Doc, entity_id: str) -> str:
    """What the game finds the object by now (its template's values included)."""
    return game_name(_with_template(find_entity(scene, entity_id)))


def rename_entity(scene: Doc, entity_id: str, name: str, used_by: Collection[str] = ()) -> Doc:
    """Rename an object: the name Studio and the game show. If anything uses the name the game finds it by, or the new name
    already means something else (``used_by``: the places, from ``Project.rename_users``) the old name is kept as its
    ``mesh_name``, so that goes on working; else both change, as they always did. One already kept stays kept, and is
    dropped when the name is its own again. A speaker who used the old name follows."""
    name = str(name).strip()
    if not name:
        raise OpError("A name can't be empty.")
    if "\n" in name or "\r" in name:
        raise OpError("A name is one line.")
    if len(name) > NAME_LIMIT:
        raise OpError(f"A name is at most {NAME_LIMIT} letters ({len(name)} given).")
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    taken = next((e for e in entities(out) if e is not entity and e.get("id") == name), None)
    if taken is not None:  # (an id is always found first: a name that is another's id would point tools at it, not here)
        raise OpError(f"'{name}' is the id of another object (called '{taken.get('name')}'): a tool that is given "
                      f"'{name}' would reach that object, not this one. Choose another name.")
    old = entity.get("name")
    was = game_name(_with_template(entity))  # (what the game finds it by now)
    entity["name"] = name
    if entity.get("mesh_name"):
        if entity["mesh_name"] == name:
            del entity["mesh_name"]
    elif used_by and was != name:
        entity["mesh_name"] = was
    # A person called "Elder" should introduce themselves as Elder, unless the
    # speaker was deliberately set to something else.
    dialogue = _dialogue_doc(entity)
    if dialogue is not None and dialogue.get("speaker") in (None, "", old):
        dialogue["speaker"] = name
    return _checked(scene, out)


# --- behaviours -----------------------------------------------------------------------------


def behaviour_catalog() -> list[Doc]:
    """Every registered behaviour with its editable fields, for an "Add Behaviour" picker."""
    load_builtin_behaviours()
    return [
        {"name": info.name, "description": info.description, "fields": list(info.config_fields)}
        for info in sorted(list_behaviours(), key=lambda i: i.name)
    ]


def _fields(behaviour: str) -> dict[str, Doc]:
    load_builtin_behaviours()
    info = get_behaviour_info(behaviour)
    if info is None:
        raise OpError(f"Unknown behaviour '{behaviour}'.")
    return {f["name"]: f for f in info.config_fields}


# Settings a behaviour works out itself when they are not set, so add_behaviour never writes their defaults (#651):
# Health starts full (hp), the player's Health and Combat take max_hp and damage from the player's stats.
# A ParticleEmitter's angle_deg: set, it aims the emitter (unset sprays every way).
DERIVED_WHEN_UNSET: dict[str, frozenset[str]] = {"Health": frozenset({"hp", "max_hp"}), "Combat": frozenset({"damage"}),
                                                 "ParticleEmitter": frozenset({"angle_deg"})}


def _behaviours_it_has(entity: Doc) -> list[Any]:
    """A copy of the behaviours the game gives ``entity`` (``prefabs.value_to_edit``: an object that only names its prefab
    has the prefab's), to change and set on it: adding one to such an object keeps the prefab's."""
    from engine.prefabs import value_to_edit  # noqa: PLC0415

    has = value_to_edit(entity, "behaviours")
    return has if isinstance(has, list) else []


def add_behaviour(scene: Doc, entity_id: str, behaviour: str) -> Doc:
    """Give an object a behaviour (see list_behaviours), with that behaviour's default settings (but none of
    DERIVED_WHEN_UNSET's: those stay unset until the creator sets them)."""
    fields = _fields(behaviour)
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    has = _behaviours_it_has(entity)  # (what the game gives it: its prefab's included, which are kept)
    if behaviour in entity_behaviours({"behaviours": has}):
        raise OpError(f"This object already has {behaviour}.")
    entity["behaviours"] = [*has, behaviour]
    config = entity.setdefault("behaviour_config", {}).setdefault(behaviour, {})
    derived = DERIVED_WHEN_UNSET.get(behaviour, frozenset())
    for name, spec in fields.items():
        if name not in config and name not in entity and name not in derived and spec.get("default") is not None:
            config[name] = copy.deepcopy(spec["default"])
    return _checked(scene, out)


def remove_behaviour(scene: Doc, entity_id: str, behaviour: str) -> Doc:
    """Take a behaviour (and its settings) off an object."""
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    has = _behaviours_it_has(entity)
    if behaviour not in entity_behaviours({"behaviours": has}):
        raise OpError(f"This object doesn't have {behaviour}.")
    entity["behaviours"] = [b for b in has if (b if isinstance(b, str) else b.get("type")) != behaviour]
    (entity.get("behaviour_config") or {}).pop(behaviour, None)
    return out


def coerce_field(spec: Doc, value: Any) -> Any:
    kind = spec.get("type")
    try:
        if kind == "bool":
            return value if isinstance(value, bool) else str(value).strip().lower() in {"1", "true", "yes", "on"}
        if kind == "int":
            return int(float(value))
        if kind == "float":
            return float(value)
        if kind == "string":
            return str(value)
        if kind == "array" and isinstance(value, str):
            text = value.strip()
            if text.startswith(("[", "{")):  # structured (JSON) text
                return json.loads(text)
            if is_point_list(spec):
                return points_from_text(text)
            return [part.strip() for part in text.split(",") if part.strip()]  # "a, b" -> ["a", "b"]
    except (TypeError, ValueError) as exc:
        raise OpError(f"'{spec.get('name')}' needs a {kind}, not '{value}'.") from exc
    return value


def is_point_list(spec: Doc) -> bool:
    """A setting that is a list of {x, y} points (patrol waypoints and the like)."""
    return spec.get("type") == "array" and "{x,y}" in str(spec.get("description", "")).replace(" ", "")


def points_from_text(text: str) -> list[Doc]:
    """``"100,200; 300,200"`` -> ``[{"x": 100, "y": 200}, {"x": 300, "y": 200}]`` (any separators between numbers)."""
    numbers = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", text)]
    if len(numbers) % 2:
        raise OpError("Write points as x,y pairs, like: 100,200; 300,200")
    return [{"x": numbers[i], "y": numbers[i + 1]} for i in range(0, len(numbers), 2)]


def points_text(value: Any) -> str:
    return "; ".join(f"{p.get('x', 0):g},{p.get('y', 0):g}" for p in value or [] if isinstance(p, dict))


def set_behaviour_param(scene: Doc, entity_id: str, behaviour: str, param: str, value: Any) -> Doc:
    """Set one setting of one of the object's behaviours (checked against the behaviour's fields). The value
    REPLACES the setting as a whole, an object too (to change one key of an object setting and keep the rest, use
    set_behaviour_params, which merges objects)."""
    fields = _fields(behaviour)
    if param not in fields:
        raise OpError(f"{behaviour} has no setting called '{param}'.")
    from engine.prefabs import config_to_edit  # noqa: PLC0415

    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    if behaviour not in entity_behaviours({"behaviours": _behaviours_it_has(entity)}):
        raise OpError(f"This object doesn't have {behaviour}.")
    with _check_behaviour_config(entity, behaviour, param):  # an environment behaviour's settings, as the game reads them
        config = config_to_edit(entity, behaviour)  # (what it has, its prefab's included: the other settings are kept)
        config[param] = coerce_field(fields[param], value)
        if not isinstance(entity.get("behaviour_config"), dict):
            entity["behaviour_config"] = {}
        entity["behaviour_config"][behaviour] = config
        if (behaviour, param) == ("Dialogue", "dialogue"):
            entity.pop("dialogue", None)  # (a conversation kept on the object itself: this one is the game's now)
    return _checked(scene, out)


def set_behaviour_params(scene: Doc, entity_id: str, behaviour: str, params: Doc) -> Doc:
    """Give an object a behaviour if it lacks it, then change the settings in ``params``: one change, alone or in a
    batch, in Studio or in the files. An object value is MERGED into the setting's current object, at every depth (so a
    patch like {"dialogue": {"speaker": "Captain"}} keeps the rest of the conversation); a list or a plain value
    replaces the setting. To replace a whole object setting, use set_behaviour_param."""
    if not isinstance(params, dict):
        raise OpError("params must be an object of settings, like {\"max_hp\": 9}.")
    from engine.prefabs import config_to_edit, with_prefab  # noqa: PLC0415

    for param, value in params.items():
        if _null_inside(value):  # (a null would be written as a value, not remove anything: no silent meaning)
            raise OpError(f"'{param}' has a null inside it, and a patch can't remove a line that way. To take something "
                          "out, give the whole setting again without it (set_behaviour_param).")
    out = scene
    if behaviour not in entity_behaviours({"behaviours": _behaviours_it_has(find_entity(scene, entity_id))}):
        out = add_behaviour(out, entity_id, behaviour)
    for param, value in params.items():
        entity = find_entity(out, entity_id)
        config = config_to_edit(entity, behaviour)
        # (what the game has: the behaviour's own setting, else the object's field of that name: a conversation kept on
        # the object itself, as build_behaviour_config_map reads it)
        current = config[param] if param in config else with_prefab(entity).get(param)
        if isinstance(value, dict) and isinstance(current, dict):
            value = _merge_objects(current, value)
        out = set_behaviour_param(out, entity_id, behaviour, str(param), value)
    return out


# --- dialogue -------------------------------------------------------------------------------


def _dialogue_doc(entity: Doc) -> Doc | None:
    config = (entity.get("behaviour_config") or {}).get("Dialogue")
    if not isinstance(config, dict):
        return None
    dialogue = config.get("dialogue")
    return dialogue if isinstance(dialogue, dict) else None


def dialogue_text(entity: Doc) -> str:
    """The first thing a person says (the dialogue's start node)."""
    dialogue = _dialogue_doc(entity) or {}
    raw = dialogue.get("nodes")
    nodes: Doc = raw if isinstance(raw, dict) else {}
    node = nodes.get(str(dialogue.get("start") or "root")) or {}
    if isinstance(node, dict) and node.get("text") is not None:
        return str(node["text"])
    config = (entity.get("behaviour_config") or {}).get("Dialogue")
    lines = config.get("dialogue_lines") if isinstance(config, dict) else None
    return "\n".join(str(line) for line in lines) if isinstance(lines, list) else ""


def set_dialogue_text(scene: Doc, entity_id: str, text: str) -> Doc:
    """Set what the object says first (its conversation's opening line), creating the conversation if needed."""
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    _keep_unreadable(entity)
    config = _behaviour_config(entity, "Dialogue", create=True)  # (what the game has: prefab's and own words kept)
    assert config is not None
    dialogue: Doc | None = config.get("dialogue") if isinstance(config.get("dialogue"), dict) else None
    if dialogue is None:
        dialogue = config["dialogue"] = {"speaker": entity.get("name") or "", "start": "root", "nodes": {}}
    start = str(dialogue.setdefault("start", "root"))
    nodes = dialogue["nodes"] = dialogue.get("nodes") or {}  # (an empty list is no lines; anything else was refused above)
    if start not in nodes and start in _lines_had(str(entity_id)):  # (#462 R3: a line made, not one back)
        start = dialogue["start"] = _new_line_id(nodes, str(entity_id))
    if start in nodes:
        _node(nodes, start)  # (a line that is no line is refused, not replaced)
    nodes.setdefault(start, {})["text"] = str(text)
    _take_old_lines(config)  # the node graph is now the source of truth
    return _checked(scene, out)


# --- rooms and doors ------------------------------------------------------------------------


def set_start_room(world: Doc, key: Any) -> Doc:
    """The room a new game starts in (Milestone 23D): the world's ``start_scene`` set to ``key``, one of its rooms
    (``world_rooms``' keys). Nothing else changes: the rooms keep their order, keys and files, and a save made in a
    game goes on loading the room it was made in."""
    listed = world.get("scenes")
    scenes: Doc = listed if isinstance(listed, dict) else {}
    if not isinstance(key, str) or not isinstance(scenes.get(key), dict) or not scenes[key].get("path"):
        rooms = ", ".join(k for k, _l, path in world_rooms(world) if path)  # (a room without a file isn't one to start in)
        raise OpError(f"There's no room {key!r} in this world (its rooms: {rooms}).")
    out = copy.deepcopy(world)
    out["start_scene"] = key
    return out


def relabel_room(world: Doc, key: Any, label: Any) -> Doc:
    """The world with room ``key`` called ``label``: one line of at most ``NAME_LIMIT`` letters that no other room has
    (capitals don't tell two apart). The key, the file and what points at either never change."""
    listed = world.get("scenes")
    if not isinstance(key, str) or not isinstance(listed, dict) or not isinstance(listed.get(key), dict):
        raise OpError(f"There's no room {key!r} in this world (its rooms: {', '.join(k for k, _l, _p in world_rooms(world))}).")
    text = str(label).strip()
    if not text or "\n" in text or "\r" in text or len(text) > NAME_LIMIT:
        raise OpError(f"A room's name is one line of 1 to {NAME_LIMIT} letters.")
    same = next((lab for k, lab, _p in world_rooms(world) if k != key and lab.casefold() == text.casefold()), None)
    if same is not None:
        raise OpError(f"Another room is already called '{same}'. Choose another name.")
    out = copy.deepcopy(world)
    out["scenes"][key]["label"] = text
    return out


# --- a room's music (Milestone 23D; M21A's semantics: docs/audio.md) ------------------------------------------------

MUSIC_MODES = ("continue", "silence", "track")


def room_music(scene: Doc) -> Doc:
    """The room's music as Studio shows it: ``mode`` "continue" (no ``settings.music``: the music playing carries
    on, a track or silence), "silence" (``"music": null`` or ``""``: it stops, or fades out) or "track" (``path``: that
    file plays, or carries on if it is already playing); "continue" also for a setting the game ignores (``error``)."""
    raw = scene.get("settings")
    settings: Doc = raw if isinstance(raw, dict) else {}
    if "music" not in settings:
        return {"mode": "continue", "path": ""}
    music = settings["music"]
    if music is None or music == "":
        return {"mode": "silence", "path": ""}
    if isinstance(music, str):
        return {"mode": "track", "path": music}
    return {"mode": "continue", "path": "", "error": f"its music setting {music!r} isn't a file: the game ignores it"}


def set_room_music(scene: Doc, mode: Any, path: Any = "") -> Doc:
    """The room's music as it is entered: ``mode`` "continue" (the ``music`` setting taken away: the music playing
    carries on), "silence" (``"music": null``) or "track" with ``path``, a project file (.wav, .ogg or .mp3, relative
    to the project, forward slashes). The same file as the room before keeps playing on entry, uninterrupted."""
    from engine.sound_emitters import SOUND_FILES  # noqa: PLC0415

    if mode not in MUSIC_MODES:
        raise OpError(f"A room's music is one of {', '.join(MUSIC_MODES)} (got {mode!r}).")
    out = copy.deepcopy(scene)
    settings = out.get("settings")
    if settings is not None and not isinstance(settings, dict):
        raise OpError("This room's settings aren't readable.")
    if mode == "track":
        rel = str(path or "").strip().replace(chr(92), "/")
        if not rel:
            raise OpError("Choose the track this room plays.")
        if rel.startswith("/") or ":" in rel or ".." in rel.split("/"):
            raise OpError(f"A room's music is a file inside the project, e.g. assets/music/theme.ogg (got {path!r}).")
        if posixpath.splitext(rel)[1].lower() not in SOUND_FILES:
            raise OpError(f"A room's music is a .wav, .ogg or .mp3 file (got {path!r}).")
        out.setdefault("settings", {})["music"] = rel
    elif mode == "silence":
        out.setdefault("settings", {})["music"] = None
    elif settings:
        settings.pop("music", None)
    return _checked(scene, out)


def new_room(world: Doc, label: str, scenes_dir: str, player_template: Doc | None,
             retired: Collection[str] = ()) -> tuple[Doc, Doc, str, str]:
    """Create a room document and register it. Returns ``(world, scene, key, path)``. Its key is none of the world's
    and none of ``retired`` (keys a room had before, which an undo could bring back or a stale proposal still name:
    #462 S4), so a new room is never mistaken for an earlier one with the same name."""
    label = str(label).strip()
    if not label:
        raise OpError("A room needs a name.")
    existing = world.get("scenes") or {}
    if any(str(v.get("label", "")).lower() == label.lower() for v in existing.values() if isinstance(v, dict)):
        raise OpError(f"There is already a room called '{label}'.")
    key, n = slug(label), 2
    while key in existing or key in retired:
        key, n = f"{slug(label)}_{n}", n + 1
    path = f"{scenes_dir.rstrip('/')}/{key}.json"
    scene: Doc = {"name": label, "schema_version": 1, "version": 1, "entities": []}
    if player_template is not None:
        player = copy.deepcopy(player_template)
        player["x"], player["y"] = 128.0, 128.0
        player["id"] = make_entity_id(key, "player", 128, 128)
        scene["entities"].append(player)
    out = copy.deepcopy(world)
    out.setdefault("scenes", {})[key] = {"label": label, "path": path, "tags": []}
    return out, _checked({"entities": []}, scene), key, path


def link_rooms(
    scene_a: Doc, key_a: str, label_a: str, at_a: tuple[float, float],
    scene_b: Doc, key_b: str, label_b: str, at_b: tuple[float, float] | None,
    player: Doc | None = None, elevation_a: float = 0.0, arrival_a: tuple[float, float] | None = None,
) -> tuple[Doc, Doc]:
    """Add a walk-in door in each room leading to the other, each with an arrival spot beside it where ``player``
    (the game's player definition; by default each room's own player object) stands clear of walls. ``elevation_a``
    (px; an HD-2D room): the floor the first door and its arrival spot stand on; ``arrival_a``: where whoever
    comes back arrives there instead of the usual spot (Studio asks the floor for one). ``at_b`` None: the door in the
    other room goes where the player can stand and walk to, near where its player starts (``_door_spot``)."""
    if key_a == key_b:
        raise OpError("A door has to lead to a different room.")
    if at_b is None:
        at_b = _door_spot(scene_b, label_b, player)
    out_a, out_b = copy.deepcopy(scene_a), copy.deepcopy(scene_b)
    into_a, into_b = _free_spawn_id(out_a, f"from_{key_b}"), _free_spawn_id(out_b, f"from_{key_a}")  # (a pair of its own)
    _add_door(out_a, key_a, at_a, to_key=key_b, to_label=label_b, arrive_as=into_a, leads_to=into_b, player=player,
              elevation=elevation_a, arrival=arrival_a)
    _add_door(out_b, key_b, at_b, to_key=key_a, to_label=label_a, arrive_as=into_b, leads_to=into_a, player=player)
    return _checked(scene_a, out_a), _checked(scene_b, out_b)


def _free_spawn_id(scene: Doc, base: str) -> str:
    """``base`` (``from_<room>``), or ``base_2``, ``base_3``...: the first name no arrival spot of the room has (nor a
    start spawn, nor an object by that name: the game finds a spot by either), so a door is never sent to another
    door's spot, a deleted door's leftover or one a creator named. The game compares names without regard to case."""
    taken = {str(k).strip().lower() for k in (scene.get("spawns") or {})}
    for e in entities(scene):
        if e.get("tag") == "spawn_point":
            taken.update(str(v).strip().lower() for v in (e.get("spawn_id"), e.get("name")) if v)
    name, n = base, 2
    while name.lower() in taken:
        name, n = f"{base}_{n}", n + 1
    return name


def _add_door(scene: Doc, key: str, at: tuple[float, float], *, to_key: str, to_label: str, arrive_as: str,
              leads_to: str, player: Doc | None = None, elevation: float = 0.0,
              arrival: tuple[float, float] | None = None) -> None:
    x, y = float(at[0]), float(at[1])
    spawn_into_target = leads_to
    door = {
        "id": unique_entity_id(scene, make_entity_id(key, f"door_to_{to_key}", x, y)),
        "name": f"Door to {to_label}",
        "tag": "door",
        "x": x,
        "y": y,
        "sprite": DOOR_SPRITE,
        "behaviours": ["SceneTransition"],
        "behaviour_config": {
            "SceneTransition": {
                "target_scene": to_key,
                "spawn_id": spawn_into_target,
                "trigger_on_touch": True,
                "target_tag": "player",
                "allow_interact": False,
            }
        },
    }
    scene.setdefault("entities", []).append(door)
    world = _hd2d_world(scene) if arrival is None and elevation else None  # (no window: the room's own collision world)
    if world is not None:  # (a door on a floor, with no arrival given: one on that floor, as Studio's is)
        arrival = _floor_arrival(world, scene, player, (x, y), float(elevation))
    ax, ay = arrival if arrival is not None else _arrival_spot(scene, x, y, player)
    spot = {
        "id": unique_entity_id(scene, make_entity_id(key, f"arrival_{to_key}", ax, ay)),
        "name": f"Arrival from {to_label}",
        "tag": "spawn_point",
        "spawn_id": arrive_as,
        "x": ax,
        "y": ay,
    }
    if elevation:  # (a floor above the ground: the door stands on it, and so does whoever arrives)
        door["elevation"] = spot["elevation"] = round(_number(elevation, "The height (elevation)", *ELEVATION_LIMITS), 2)
    scene["entities"].append(spot)


def _hd2d_world(scene: Doc) -> Any:
    """The collision world of an HD-2D room (``engine.hd2d.world.build_world``: no window, no GL), the way the game builds
    it, from the project being edited; None for a 2D room, a room with nothing to collide with, or one whose settings or
    models can't be read (then nothing is asked of it)."""
    from engine.hd2d.glb import GlbError  # noqa: PLC0415
    from engine.hd2d.settings import Hd2dSettingsError, load_hd2d  # noqa: PLC0415
    from engine.hd2d.world import build_world  # noqa: PLC0415
    from engine.paths import resolve_path  # noqa: PLC0415

    settings = scene.get("settings")
    raw = settings.get("hd2d") if isinstance(settings, dict) else None
    if not isinstance(settings, dict) or not isinstance(raw, dict):
        return None
    root = project_context.editing_root()
    wide, deep = settings.get("world_width"), settings.get("world_height")
    size = (float(wide), float(deep)) if isinstance(wide, (int, float)) and isinstance(deep, (int, float)) else None
    try:
        parsed = load_hd2d(raw, map_size_px=size)
        world = build_world(parsed, entities(scene), lambda rel: root / rel if root is not None else resolve_path(rel))[0]
    except (Hd2dSettingsError, GlbError, OSError, ValueError):
        return None
    return world


def _arrival_spot(scene: Doc, x: float, y: float, player: Doc | None = None) -> tuple[float, float]:
    """Where a player coming through the door appears: the nearest spot on the map where the player's collider
    is clear of walls and solid objects, below the door first, then above, right and left, 96 px away and then a
    tile further each time (a door near the bottom edge put arrivals in the void; one above a wall put them in it,
    stuck). With no clear spot, the first on the map at 96 px, with a warning. Rooms without a map keep below."""
    info = map_info(scene)
    if info is None:
        return x + ARRIVAL_OFFSET[0], y + ARRIVAL_OFFSET[1]
    box = player_box(player or primary_player_payload(entities(scene)))
    grid = build_nav_grid_from_scene_payload(scene)  # (once: up to 24 spots are tried)
    world = _hd2d_world(scene)  # (an HD-2D room's structures, water and ground too: likewise once)
    clear, first = _arrival_search(scene, info, box, grid, world, x, y)
    if clear is not None:
        return clear
    _LOG.warning("No clear arrival spot near the door at (%s, %s): the player may arrive in a wall.", x, y)
    return first or (x + ARRIVAL_OFFSET[0], y + ARRIVAL_OFFSET[1])


def _arrival_search(scene: Doc, info: Doc, box: tuple[float, float, float, float], grid: NavGrid | None, world: Any,
                    x: float, y: float) -> tuple[tuple[float, float] | None, tuple[float, float] | None]:
    """``(the nearest clear arrival spot, the first spot on the map at 96 px)`` for a door at ``(x, y)``: below it first, then
    above, right and left, 96 px away and then a tile further each time."""
    w, h = info["width"] * info["tilewidth"], info["height"] * info["tileheight"]
    margin = max(info["tilewidth"], info["tileheight"])  # keep clear of the border walls
    first: tuple[float, float] | None = None
    for ring in range(6):
        d = -ARRIVAL_OFFSET[1] + ring * margin
        for dx, dy in ((0.0, -d), (0.0, d), (d, 0.0), (-d, 0.0)):
            ax, ay = x + dx, y + dy
            if not (margin <= ax <= w - margin and margin <= ay <= h - margin):
                continue
            first = first or ((ax, ay) if ring == 0 else None)
            if _clear_for(scene, box, ax, ay, grid, world):
                return (ax, ay), first
    return None, first


def _door_spot(scene: Doc, label: str, player: Doc | None = None) -> tuple[float, float]:
    """Where a door goes in a room when nobody said where: the usual guess (beside its player's start, 128 px right and 96
    up; 256, 224 with no player) when the player can stand there and its arrival spot is clear (whether or not the player
    can walk there now: a cell, a boat or a lever may open the way later), or else the nearest spot to it, a tile at a
    time, with the same two things, that the player can also walk to from where it starts (a spot is not refused for
    being out of reach if that could not be told, or if none is within reach). A room's void and walls are never good.
    A spot within 64 px of a door, an arrival spot or the player's start (or whose arrival spot is that near a door) is
    passed over, unless nothing else is left. A room without a map keeps the guess. OpError when no spot within ten tiles holds the player, rather than a door
    in the void."""
    start_player = primary_player_payload(entities(scene))
    guess = (float(start_player["x"]) + 128.0, float(start_player["y"]) + 96.0) if start_player else (256.0, 224.0)
    info = map_info(scene)
    if info is None:
        return guess
    w, h = info["width"] * info["tilewidth"], info["height"] * info["tileheight"]
    margin = max(info["tilewidth"], info["tileheight"])
    box = player_box(player or start_player)
    grid = build_nav_grid_from_scene_payload(scene)
    world = _hd2d_world(scene)
    walk = _Walk(scene, box, grid, world, (float(start_player["x"]), float(start_player["y"]))) if start_player else None
    unreached: tuple[float, float] | None = None  # (the nearest good spot that can't be walked to)
    crowded: tuple[float, float] | None = None  # (the nearest spot on top of a door, arrival spot or the start: the last resort)
    taken = [(float(e["x"]), float(e["y"])) for e in entities(scene) if e.get("tag") in ("door", "spawn_point") and "x" in e and "y" in e]
    taken += [(float(start_player["x"]), float(start_player["y"]))] if start_player else []

    doors = [(float(e["x"]), float(e["y"])) for e in entities(scene) if e.get("tag") == "door" and "x" in e and "y" in e]

    def near(x: float, y: float, among: list[tuple[float, float]]) -> bool:
        return any(abs(x - tx) < 64.0 and abs(y - ty) < 64.0 for tx, ty in among)
    reach = 10  # tiles around the guess that are looked at
    offsets = sorted(((i, j) for i in range(-reach, reach + 1) for j in range(-reach, reach + 1)), key=lambda o: o[0] ** 2 + o[1] ** 2)
    for i, j in offsets:
        x, y = guess[0] + i * margin, guess[1] + j * margin
        if not (margin <= x <= w - margin and margin <= y <= h - margin) or not _clear_for(scene, box, x, y, grid, world):
            continue
        spot, _first = _arrival_search(scene, info, box, grid, world, x, y)
        if spot is None:
            continue
        if near(x, y, taken) or near(*spot, doors):  # (people arriving by another door would stand in this one's doorway)
            crowded = crowded or (x, y)
            continue
        if (i, j) == (0, 0) or walk is None:  # (the usual guess stands where it is good)
            return x, y
        reached = [walk.reaches(x, y), walk.reaches(*spot)]
        if False not in reached:
            return x, y
        unreached = unreached or (x, y)
    if unreached is not None:
        return unreached
    if crowded is not None:
        return crowded
    raise OpError(f"There is no clear spot in {label} for a door (the room's floor is blocked or too small). Make room, or add "
                  f"the door from {label}.")


class _Walk:
    """The spots of a room the player can walk to from its start, a tile at a time, found as asked (not all at once)."""

    LIMIT = 1500  # tiles looked at before giving up (then a spot is neither reached nor refused: not told)

    def __init__(self, scene: Doc, box: tuple[float, float, float, float], grid: NavGrid | None, world: Any,
                 start: tuple[float, float]) -> None:
        self.scene, self.box, self.grid, self.world, self.start = scene, box, grid, world, start
        self.step = 32.0
        self.seen: set[tuple[int, int]] = {(0, 0)}
        self.queue: list[tuple[int, int]] = [(0, 0)]
        self.head = 0

    def _at(self, cell: tuple[int, int]) -> tuple[float, float]:
        return self.start[0] + cell[0] * self.step, self.start[1] + cell[1] * self.step

    def _free(self, x: float, y: float) -> bool:
        return _clear_for(self.scene, self.box, x, y, self.grid, self.world)

    def reaches(self, x: float, y: float) -> bool | None:
        """True: the player can walk there. False: it can't (every tile it can reach was looked at). None: not told (the
        limit was reached first)."""
        goal = (round((x - self.start[0]) / self.step), round((y - self.start[1]) / self.step))
        while goal not in self.seen and self.head < len(self.queue) and len(self.seen) < self.LIMIT:
            cx, cy = self.queue[self.head]
            self.head += 1
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nxt = (cx + dx, cy + dy)
                if nxt in self.seen:
                    continue
                here, there = self._at((cx, cy)), self._at(nxt)
                if self._free(*there) and self._free((here[0] + there[0]) / 2, (here[1] + there[1]) / 2):
                    self.seen.add(nxt)
                    self.queue.append(nxt)
        return True if goal in self.seen else (False if self.head >= len(self.queue) else None)


def player_box(player: Doc | None) -> tuple[float, float, float, float]:
    """The player's collider as the game builds it, ``(w, h, offset_x, offset_y)`` from its centre: an automatic
    footprint is the feet of its picture, whose size is its Animator's starting frame times ``scale`` (the game's
    sprite), or 32x32 when the document doesn't say (a plain picture: its file isn't read here)."""
    player = player or {}
    animator: Doc = (player.get("behaviour_config") or {}).get("Animator") or {}
    raw = animator.get("animations")
    clips: Doc = raw if isinstance(raw, dict) else {}
    clip = (clips.get(str(animator.get("animation_state"))) or clips.get(str(animator.get("idle_clip")))
            or next(iter(clips.values()), None))
    try:
        scale = float(player.get("scale") or 1.0)
        size = (float(clip["frame_width"]) * scale, float(clip["frame_height"]) * scale) if clip else None
    except (KeyError, TypeError, ValueError):
        size = None
    return _collider_box(collider_of(player, size), size)


def _collider_box(c: Doc, size: tuple[float, float] | None) -> tuple[float, float, float, float]:
    if c["kind"] == "box":
        return c["w"], c["h"], c["offset_x"], c["offset_y"]
    if c["kind"] == "circle":
        return 2 * c["r"], 2 * c["r"], c["offset_x"], c["offset_y"]
    pw, ph = size or (32.0, 32.0)
    return pw, ph, 0.0, 0.0


def _clear_for(scene: Doc, box: tuple[float, float, float, float], x: float, y: float, grid: NavGrid | None,
               world: Any = None) -> bool:
    """Whether a collider ``box`` (as player_box gives it) standing at ``x, y`` overlaps no wall tile of ``grid`` (the
    room's, build_nav_grid_from_scene_payload) and no solid object (the game's strict overlap: touching is clear).
    Only the room's in-scene wall tiles and solid objects count, not an external map file's tiles. In an HD-2D room
    (``world``: ``_hd2d_world``) the player must also be able to stand there, by its structures, ground and water, and walk
    away from it (not shut in by a wall)."""
    me = Aabb(x + box[2], y + box[3], box[0], box[1])
    if grid is not None:
        tw, th = grid.tile_w, grid.tile_h
        for col in range(int(me.left // tw), math.ceil(me.right / tw)):
            for up in range(int(me.bottom // th), math.ceil(me.top / th)):  # rows counted from the bottom
                cell = (col, grid.height - 1 - up)
                if grid.in_bounds(cell) and grid.to_index(cell) in grid.blocked:
                    return False
    for e in entities(scene):
        if e.get("solid") and not is_player_payload(e):
            # ponytail: a solid object's plain picture counts as 32x32 (its file isn't read here)
            ow, oh, ox, oy = _collider_box(collider_of(e), None)
            if me.intersection(Aabb(float(e.get("x", 0)) + ox, float(e.get("y", 0)) + oy, ow, oh)):
                return False
    return world is None or _can_walk_from(world, (x + box[2]) / PX_PER_M, (y + box[3]) / PX_PER_M)


def _can_walk_from(world: Any, x: float, y: float) -> bool:
    """Whether a character's feet, centred at ``(x, y)`` m, can stand on some floor there (the ground, a terrace's top, a
    deck) and walk half a metre in some direction from it (the room's own collision world)."""
    from engine.hd2d.world import NAV_HALF  # noqa: PLC0415

    for z in sorted((h for h, _surface in world.heights_at(x, y)), key=abs):  # (the ground, a terrace's top, a deck)
        stood = world.stand(x, y, z, *NAV_HALF)
        if stood is not None and any(world.stand(x + dx, y + dy, stood[0], *NAV_HALF) is not None
                                     for dx, dy in ((0.5, 0.0), (-0.5, 0.0), (0.0, 0.5), (0.0, -0.5))):
            return True
    return False


def _floor_arrival(world: Any, scene: Doc, player: Doc | None, at: tuple[float, float], elevation: float,
                   lift: float | None = None) -> tuple[float, float]:
    """Where whoever comes back through a door standing ``elevation`` px up on a floor of ``world`` arrives: the first
    spot 96 px below, above, right, left of it where a floor at that height holds the player's feet and nothing solid is
    in the way, else the door's own spot with the feet on it. ``lift``: how far (px) the feet are below the player's
    centre (default: its collider's)."""
    from engine.hd2d.world import NAV_HALF  # noqa: PLC0415

    box = player_box(player or primary_player_payload(entities(scene)))
    lift = -box[3] if lift is None else lift
    grid = build_nav_grid_from_scene_payload(scene)
    for dx, dy in ((0.0, -96.0), (0.0, 96.0), (96.0, 0.0), (-96.0, 0.0)):
        x, y = at[0] + dx, at[1] + dy
        stood = None if world is None else world.stand(x / PX_PER_M, (y - lift) / PX_PER_M, elevation / PX_PER_M, *NAV_HALF)
        if stood is not None and _clear_for(scene, box, x, y, grid):  # (a floor within a step of the door's counts)
            return (x, y)
    return (at[0], at[1] + lift)  # (the click proved the feet can stand on ``at``)

# --- maps -----------------------------------------------------------------------------------


def map_info(scene: Doc) -> Doc | None:
    """``{width, height, tilewidth, tileheight, layers: {id: tiles}}`` for a room with a map."""
    tilemap = scene.get("tilemap")
    if not isinstance(tilemap, dict) or not isinstance(tilemap.get("tile_layers"), list):
        return None
    layers = {str(layer.get("id")): list(layer.get("tiles") or []) for layer in tilemap["tile_layers"] if isinstance(layer, dict)}
    return {
        "width": int(tilemap["width"]), "height": int(tilemap["height"]),
        "tilewidth": int(tilemap["tilewidth"]), "tileheight": int(tilemap["tileheight"]), "layers": layers,
    }


def map_file_paths(scene_path: str) -> tuple[str, str]:
    """``(project-relative, scene-relative)`` path of a room's map file: ``<pack>/maps/<room>.json``."""
    scene_path = scene_path.replace("\\", "/")
    scene_dir = posixpath.dirname(scene_path)
    name = posixpath.splitext(posixpath.basename(scene_path))[0]
    project_rel = posixpath.join(posixpath.dirname(scene_dir), "maps", f"{name}.json")
    return project_rel, posixpath.relpath(project_rel, scene_dir)


def map_skeleton(map_project_path: str, width: int, height: int, tile: int = TILE_SIZE,
                 tilesets: list[tuple[str, int]] | None = None) -> Doc:
    """The Tiled-format map file for a room: size, tilesets and empty layers (tiles live in the scene).

    ``tilesets`` is ``[(project-relative tileset file, firstgid)]``; the starter tileset by default.
    """
    here = posixpath.dirname(map_project_path)
    return {
        "type": "map", "orientation": "orthogonal", "renderorder": "right-down", "infinite": False,
        "width": width, "height": height, "tilewidth": tile, "tileheight": tile,
        "tilesets": [{"firstgid": gid, "source": posixpath.relpath(src, here)}
                     for src, gid in (tilesets or [(TILESET_SOURCE, 1)])],
        "layers": [
            {"name": name, "type": "tilelayer", "width": width, "height": height, "x": 0, "y": 0,
             "opacity": 1, "visible": True, "data": [0] * (width * height)}
            for name, _z, _collision in MAP_LAYERS
        ],
    }


def add_map(scene: Doc, scene_path: str, *, width: int, height: int, ground: int = 0, border: int = 0,
            tilesets: list[tuple[str, int]] | None = None) -> tuple[Doc, str, Doc]:
    """Give a room a map. Returns ``(scene, map file path, map file document)``."""
    if map_info(scene) is not None:
        raise OpError("This room already has a map.")
    if width < 4 or height < 4 or width > 256 or height > 256:
        raise OpError("A map must be between 4 and 256 tiles on each side.")
    project_rel, scene_rel = map_file_paths(scene_path)
    walls = [0] * (width * height)
    if border:
        for col in range(width):
            walls[col] = walls[(height - 1) * width + col] = border
        for row in range(height):
            walls[row * width] = walls[row * width + width - 1] = border
    tiles = {GROUND: [ground] * (width * height), WALLS: walls, OVERHEAD: [0] * (width * height)}
    out = copy.deepcopy(scene)
    out["tilemap"] = {
        "path": scene_rel, "width": width, "height": height, "tilewidth": TILE_SIZE, "tileheight": TILE_SIZE,
        "collision_layer_id": WALLS,
        "tile_layers": [
            {"id": name, "z": z, "draw": True, "collision": collision, "tiles": tiles[name]}
            for name, z, collision in MAP_LAYERS
        ],
    }
    return _checked(scene, out), project_rel, map_skeleton(project_rel, width, height, tilesets=tilesets)


def resize_map(scene: Doc, width: int, height: int) -> Doc:
    """The room with its map resized; rows and columns are added or cut at the top and right.

    Everything already painted, and every object, keeps its place in the world (the
    world's origin is the map's bottom-left corner).
    """
    if not (4 <= int(width) <= 256 and 4 <= int(height) <= 256):
        raise OpError("A map must be between 4 and 256 tiles on each side.")
    out = copy.deepcopy(scene)
    tilemap = out.get("tilemap")
    if not isinstance(tilemap, dict) or not isinstance(tilemap.get("tile_layers"), list):
        raise OpError("This room has no map yet.")
    old_w, old_h, new_w, new_h = int(tilemap["width"]), int(tilemap["height"]), int(width), int(height)
    shift = new_h - old_h  # rows gained (or lost) at the top
    for layer in tilemap["tile_layers"]:
        old = list(layer.get("tiles") or [0] * (old_w * old_h))
        new = [0] * (new_w * new_h)
        for row in range(old_h):
            if 0 <= row + shift < new_h:
                for col in range(min(old_w, new_w)):
                    new[(row + shift) * new_w + col] = old[row * old_w + col] if row * old_w + col < len(old) else 0
        layer["tiles"] = new
    tilemap["width"], tilemap["height"] = new_w, new_h
    return _checked(scene, out)


def map_size_for(scene: Doc, minimum: tuple[int, int] = (24, 16)) -> tuple[int, int]:
    """A map size (in tiles) that covers every object in the room, with a margin."""
    xs = [float(e.get("x", 0)) for e in entities(scene)] or [0.0]
    ys = [float(e.get("y", 0)) for e in entities(scene)] or [0.0]
    width = max(minimum[0], int(max(xs) // TILE_SIZE) + 4)
    height = max(minimum[1], int(max(ys) // TILE_SIZE) + 4)
    return width, height


def cell_at(info: Doc, x: float, y: float) -> tuple[int, int] | None:
    """The ``(col, row)`` under a world point, or None outside the map. Row 0 is the top row."""
    col = int(x // info["tilewidth"])
    row = int((info["height"] * info["tileheight"] - y) // info["tileheight"])
    if 0 <= col < info["width"] and 0 <= row < info["height"]:
        return col, row
    return None


def cell_center(info: Doc, col: int, row: int) -> tuple[float, float]:
    return ((col + 0.5) * info["tilewidth"], info["height"] * info["tileheight"] - (row + 0.5) * info["tileheight"])


def _map_layer(out: Doc, layer: str) -> tuple[list[int], TilemapDims]:
    tilemap = out.get("tilemap")
    if not isinstance(tilemap, dict) or not isinstance(tilemap.get("tile_layers"), list):
        raise OpError("This room has no map yet.")
    dims = TilemapDims(int(tilemap["width"]), int(tilemap["height"]))
    known = {name: (z, collision) for name, z, collision in MAP_LAYERS}
    if layer in known and not any(isinstance(e, dict) and e.get("id") == layer for e in tilemap["tile_layers"]):
        z, collision = known[layer]  # e.g. OVERHEAD on a map made before that layer existed
        tilemap["tile_layers"].append({"id": layer, "z": z, "draw": True, "collision": collision,
                                       "tiles": [0] * (dims.width * dims.height)})
    try:
        return ensure_tiles_array(get_layer_by_id(tilemap["tile_layers"], layer), dims=dims), dims
    except KeyError as exc:
        raise OpError(f"This map has no '{layer}' layer.") from exc


def paint_tiles(scene: Doc, layer: str, cells: Iterable[tuple[int, int]], tile: int | list[list[int]],
                anchor: tuple[int, int] = (0, 0)) -> Doc:
    """Set ``cells`` on ``layer`` to ``tile`` (0 clears them). Cells outside the map are ignored.

    ``tile`` may be a stamp, rows of gids: each cell then gets the stamp tile at its offset
    from ``anchor``, repeating, so any shape painted with a stamp tiles it seamlessly.
    """
    stamp = tile if isinstance(tile, list) else [[int(tile)]]
    out = copy.deepcopy(scene)
    tiles, dims = _map_layer(out, layer)
    for col, row in cells:
        if 0 <= col < dims.width and 0 <= row < dims.height:
            line = stamp[(row - anchor[1]) % len(stamp)]
            set_tile(tiles, dims=dims, x=col, y=row, tile=int(line[(col - anchor[0]) % len(line)]))
    return _checked(scene, out)


def rect_cells(a: tuple[int, int], b: tuple[int, int]) -> list[tuple[int, int]]:
    """Every cell of the rectangle with corners ``a`` and ``b`` (inclusive), row by row."""
    (c0, c1), (r0, r1) = sorted((a[0], b[0])), sorted((a[1], b[1]))
    return [(c, r) for r in range(r0, r1 + 1) for c in range(c0, c1 + 1)]


def fill_cells(scene: Doc, layer: str, start: tuple[int, int]) -> list[tuple[int, int]]:
    """The area a fill at ``start`` covers: connected cells holding the same tile on ``layer``.

    On the ground layer the fill also stops at walls, so filling a walled room's floor
    stays inside the room, as it looks on screen.
    """
    info = map_info(scene)
    if info is None:
        raise OpError("This room has no map yet.")
    width, height = info["width"], info["height"]
    if not (0 <= start[0] < width and 0 <= start[1] < height):
        return []
    empty = [0] * (width * height)
    tiles = info["layers"].get(layer) or empty
    walls = info["layers"].get(WALLS) or empty
    # On the ground layer a cell's key also says whether a wall stands on it.
    keys = [tile * 2 + (bool(wall) if layer == GROUND else 0) for tile, wall in zip(tiles, walls)]
    col, row = start
    found = flood_fill_indices(keys, width, height, col, row, keys[row * width + col], max_tiles=width * height)
    return [(i % width, i // width) for i in sorted(found)]


# --- tilesets (Tiled tileset files that the map files reference) ---------------------------


def tileset_document(name: str, image_file: str, image_width: int, image_height: int, tile: int = TILE_SIZE) -> Doc:
    """A Tiled tileset file for an image of ``tile``-sized tiles next to it."""
    columns, rows = image_width // tile, image_height // tile
    if columns < 1 or rows < 1:
        raise OpError(f"The image is smaller than one {tile} px tile.")
    return {"type": "tileset", "name": name, "image": image_file, "imagewidth": image_width,
            "imageheight": image_height, "tilewidth": tile, "tileheight": tile, "columns": columns,
            "tilecount": columns * rows, "margin": 0, "spacing": 0}


def map_tilesets(map_doc: Doc, map_project_path: str) -> list[tuple[str, int]]:
    """``[(project-relative tileset file, firstgid)]`` a map file references, in order."""
    here = posixpath.dirname(map_project_path)
    return [(posixpath.normpath(posixpath.join(here, str(e["source"]))), int(e.get("firstgid", 1)))
            for e in map_doc.get("tilesets") or [] if isinstance(e, dict) and e.get("source")]


def with_tileset(map_doc: Doc, map_project_path: str, tileset_project_path: str, tile_counts: dict[str, int]) -> Doc:
    """``map_doc`` also referencing a tileset, after the ones it has, so existing tile ids keep their meaning.

    ``tile_counts`` maps a project-relative tileset file to its tile count.
    """
    current = map_tilesets(map_doc, map_project_path)
    out = copy.deepcopy(map_doc)
    if any(src == posixpath.normpath(tileset_project_path) for src, _ in current):
        return out
    next_gid = max([gid + int(tile_counts.get(src, 0)) for src, gid in current] or [1])
    out["tilesets"] = list(out.get("tilesets") or []) + [
        {"firstgid": next_gid, "source": posixpath.relpath(tileset_project_path, posixpath.dirname(map_project_path))}]
    return out


# =============================================================================================
# Visual event authoring (Milestone 5): pictures, animation, collision, conversations,
# conditions and trigger zones. Each maps a plain idea ("Show when", "Requires flag") onto
# the runtime's existing data: Animator clips, the Dialogue graph, ConditionalActivator,
# PictureByFlags, components.collider and TriggerVolume.
# =============================================================================================


# --- the room-name card (on entering the room) ---------------------------------------------------

def set_room_name_card(scene: Doc, enabled: Any = None, text: Any = "") -> Doc:
    """The room-name card on entering this room (``settings.room_name_card``): ``enabled`` true shows it here (with
    ``text``, else the room's world label or file name), false never here, None (the default) as the project config
    ``room_name_card`` says. Its other settings in the room (seconds_in, hold, seconds_out, first_visit_only) are kept
    while it stays on."""
    from engine.room_name_card import KEY, CardError, check  # noqa: PLC0415

    if enabled is not None and not isinstance(enabled, bool):
        raise OpError(f"enabled must be true, false or null (got {enabled!r})")
    if not isinstance(text, str):
        raise OpError(f"text must be a string (got {text!r})")
    if text.strip() and enabled is not True:
        raise OpError("A room's card text needs enabled true.")
    out = copy.deepcopy(scene)
    settings = out.get("settings")
    if settings is not None and not isinstance(settings, dict):
        raise OpError("This room's settings aren't readable.")
    if enabled is None:
        if settings:
            settings.pop(KEY, None)
        return _checked(scene, out)
    card: Any = False
    if enabled:
        old = (settings or {}).get(KEY)
        card = {k: v for k, v in (old if isinstance(old, dict) else {}).items() if k != "text"}
        if text.strip():
            card["text"] = text.strip()
        card = card or True
    try:
        check(card, room=True)
    except CardError as exc:
        raise OpError(str(exc)) from exc
    out.setdefault("settings", {})[KEY] = card
    return _checked(scene, out)


# --- how a door shows (Milestone 12.2) ------------------------------------------------------------
# One door behaviour (SceneTransition); three ways to show it. A door picture; an invisible passage (an area the
# player walks into, outlined only in Studio); or an area over a door, stairs or opening painted on the map. The
# hidden styles keep the picture (hidden: picture_hidden) so choosing "door" again brings it back.
DOOR_STYLES = ("door", "passage", "map_art")
DOOR_STYLE_AREA = {"passage": (64.0, 64.0), "map_art": (32.0, 32.0)}  # a new area's size: a walkway, one tile


def door_style(entity: Doc) -> str:
    """How the door shows: "door" (its picture), "passage" or "map_art"."""
    style = entity.get("door_style")
    return style if style in DOOR_STYLES else "door"


def door_settings(entity: Doc) -> Doc:
    """A door's style, its area (when it has one), and how the player goes through: walking in, pressing E."""
    config = (entity.get("behaviour_config") or {}).get("SceneTransition") or {}
    return {"style": door_style(entity), "width": float(config.get("area_width") or 0),
            "height": float(config.get("area_height") or 0),
            "touch": bool(config.get("trigger_on_touch", False)), "interact": bool(config.get("allow_interact", True))}


def set_door(scene: Doc, entity_id: str, *, style: Any = _UNSET, width: Any = _UNSET, height: Any = _UNSET,
             touch: Any = _UNSET, interact: Any = _UNSET) -> Doc:
    """Change how a door shows and works. ``style``: "door" (a picture; the starter door if it has none),
    "passage" or "map_art" (the picture hidden, an area instead). ``width``/``height``: the area (px).
    ``touch``: walking into it goes through; ``interact``: pressing E beside it does. One of them stays on."""
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    config = _behaviour_config(entity, "SceneTransition", create=False)
    if config is None:
        raise OpError("That object isn't a door (it has no SceneTransition).")
    if style is not _UNSET:
        if style not in DOOR_STYLES:
            raise OpError(f"A door shows as one of: {', '.join(DOOR_STYLES)}.")
        if style == "door":
            entity.pop("door_style", None)
            entity.pop("picture_hidden", None)
            entity.setdefault("sprite", DOOR_SPRITE)
            config.pop("area_width", None)
            config.pop("area_height", None)
        else:
            entity["door_style"], entity["picture_hidden"] = style, True
            if not config.get("area_width") or not config.get("area_height"):
                config["area_width"], config["area_height"] = DOOR_STYLE_AREA[style]
    for key, value in (("area_width", width), ("area_height", height)):
        if value is not _UNSET:
            if door_style(entity) == "door":
                raise OpError("A door picture is its own area; choose Invisible passage or Map artwork to size one.")
            config[key] = round(_number(value, "The area's size", 8, 2048), 1)
    if touch is not _UNSET:
        config["trigger_on_touch"] = bool(touch)
    if interact is not _UNSET:
        config["allow_interact"] = bool(interact)
    if not config.get("trigger_on_touch") and not config.get("allow_interact", True):
        raise OpError("A door needs a way through: walking into it, pressing E, or both.")
    return _checked(scene, out)
_FLAG_NAME = re.compile(r"^[A-Za-z0-9_.:-]+$")
DIRECTIONS = ("down", "left", "right", "up")


def _unique_name(scene: Doc, base: str) -> str:
    names, n, name = {e.get(key) for e in entities(scene) for key in ("name", "mesh_name")}, 2, base
    while name in names:
        name, n = f"{base} {n}", n + 1
    return name


def flag_names(value: Any) -> list[str]:
    """Flag names from a list or comma-separated text, checked: ``"has_shovel, dug"``."""
    if value and not isinstance(value, (str, list, tuple, set, frozenset, dict)):
        raise OpError(f"Flags are names, like has_shovel, not {value!r}.")
    items = value.split(",") if isinstance(value, str) else list(value or [])
    names = [str(item).strip() for item in items if str(item).strip()]
    for name in names:
        if not _FLAG_NAME.match(name):
            raise OpError(f"'{name}' can't be a flag name: use letters, digits and _ (like has_shovel).")
    return list(dict.fromkeys(names))


def counter_steps(value: Any) -> dict[str, float]:
    """Counter changes from ``{"name": n}`` or text like ``"graves_opened, gold+5"`` (+1 if no number)."""
    if isinstance(value, dict):
        items = [(str(k), v) for k, v in value.items()]
    elif value and not isinstance(value, (str, list, tuple)):
        raise OpError(f"Counter changes are written like fame, or fame+2, not {value!r}.")
    else:
        items = []
        for part in (value.split(",") if isinstance(value, str) else value or []):
            if not str(part).strip():
                continue  # (an emptied box, a comma at the end: no change there)
            match = re.match(r"^\s*([A-Za-z0-9_.:-]+?)\s*(?:([+-])\s*(\d+(?:\.\d+)?))?\s*$", str(part))
            if not match:
                raise OpError(f"'{str(part).strip()}' isn't a counter change: write a name, or name+2.")
            amount = float(match.group(3) or 1) * (-1 if match.group(2) == "-" else 1)
            items.append((match.group(1), amount))
    out: dict[str, float] = {}
    for name, amount in items:
        flag_names([name])
        try:
            out[name] = float(amount)
        except (TypeError, ValueError) as exc:
            raise OpError(f"The change to '{name}' must be a number.") from exc
    return out


# --- objects and pictures ---------------------------------------------------------------------


def place_blank(scene: Doc, scene_key: str, name: str, x: float, y: float) -> tuple[Doc, str]:
    """A new object with no picture or behaviours yet: a shovel, a grave, a trigger zone..."""
    out = copy.deepcopy(scene)
    label = _unique_name(out, str(name).strip() or "Object")
    entity_id = unique_entity_id(out, make_entity_id(scene_key, slug(label), x, y))
    out.setdefault("entities", []).append({"id": entity_id, "name": label, "x": round(float(x), 2), "y": round(float(y), 2)})
    return _checked(scene, out), entity_id


def set_picture(scene: Doc, entity_id: str, sprite: str | None, *, follow: bool = False) -> Doc:
    """Give an object a picture (a project-relative image path), or take it away (None).

    Animation settings are never dropped here: taking the picture away and choosing it again
    gets the animation back. The frame-list animation (``animations``/``sprite_sheet``) always
    cuts its frames from the current picture. ``follow=True`` also moves Animator clips that
    used the old picture onto the new one: right when the new sheet has the same frame layout.
    When it doesn't, see ``animation_fit`` and ``reset_animation``.
    """
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    old, new = entity.get("sprite"), str(sprite).strip() if sprite else None
    if new:
        entity["sprite"] = new
    else:
        entity.pop("sprite", None)
    if follow and new and old and new != old:
        for clip in ((entity.get("behaviour_config") or {}).get("Animator") or {}).get("animations", {}).values():
            if isinstance(clip, dict) and clip.get("sheet") == old:
                clip["sheet"] = new
    return _checked(scene, out)


def animation_fit(entity: Doc, image_size: Any) -> str | None:
    """Why the object's animation doesn't fit its picture (``image_size`` is (w, h) or None), else None.

    Pure: the caller measures the image. Checks the frame-list animation's grid against the
    picture, and Animator clips that cut frames from a different picture.
    """
    sprite = entity.get("sprite")
    sheet = entity.get("sprite_sheet") if isinstance(entity.get("sprite_sheet"), dict) else None
    if sheet and entity.get("animations") and image_size and sprite:
        need_w = int(sheet.get("frame_width") or 0) * int(sheet.get("columns") or 1)
        need_h = int(sheet.get("frame_height") or 0) * int(sheet.get("rows") or 1)
        if need_w > image_size[0] or need_h > image_size[1]:
            return (f"Its animation expects a {need_w}x{need_h} sheet of {sheet.get('frame_width')}x"
                    f"{sheet.get('frame_height')} frames; this picture is {image_size[0]}x{image_size[1]}.")
    others = sorted({str(c.get("sheet")) for c in animation_clips(entity).values()
                     if isinstance(c, dict) and c.get("sheet") and c.get("sheet") != sprite})
    if others:
        return f"Its animation still shows frames from {', '.join(others)}."
    return None


def animation_use_picture(scene: Doc, entity_id: str) -> Doc:
    """Point every Animator clip at the object's current picture (same frames, new art)."""
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    if not entity.get("sprite"):
        raise OpError("Give the object a picture first.")
    for clip in ((entity.get("behaviour_config") or {}).get("Animator") or {}).get("animations", {}).values():
        if isinstance(clip, dict):
            clip["sheet"] = entity["sprite"]
    return _checked(scene, out)


def reset_animation(scene: Doc, entity_id: str) -> Doc:
    """Remove all animation from an object (both kinds), so its picture shows as it is."""
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    entity.pop("animations", None)
    entity.pop("sprite_sheet", None)
    _drop_behaviour(entity, "Animator")
    return _checked(scene, out)


def set_look(scene: Doc, entity_id: str, *, scale: Any = _UNSET, flip_x: Any = _UNSET) -> Doc:
    """Set an object's size (scale) and whether its picture is mirrored."""
    fields: dict[str, Any] = {}
    if scale is not _UNSET:
        fields["scale"] = round(_number(scale, "The size", 0.1, 10), 3)
    if flip_x is not _UNSET:
        fields["flip_x"] = True if flip_x else None
    return set_entity_fields(scene, entity_id, **fields)


CHARACTER_TAGS = ("player", "npc")  # cast shadows from lamps unless told not to (light_compositor.CHARACTER_TAGS)


def casts_shadow(entity: Doc, scene: Doc | None = None) -> bool:
    """Whether the object casts a shadow from the light: its own setting, else, from a 2D room's lamps, yes for players
    and NPCs, and from the sun of an HD-2D room (``scene``) yes for everything."""
    from engine.sprite_shadow_model import cast_shadow_setting  # noqa: PLC0415

    setting = cast_shadow_setting(entity)
    if setting is not None:
        return setting
    return isinstance(((scene or {}).get("settings") or {}).get("hd2d"), dict) or entity.get("tag") in CHARACTER_TAGS


def has_ground_shadow(entity: Doc) -> bool:
    """Whether the object has the small shadow under it: its own setting, else the default for what it is
    (yes for things on the floor; no for doors, passages, arrival spots and hidden pictures)."""
    from engine.sprite_shadow_model import ground_shadow_default  # noqa: PLC0415

    value = entity.get("shadow_enabled")
    return bool(value) if isinstance(value, bool) else ground_shadow_default(entity)


def set_shadows(scene: Doc, entity_id: str, *, ground: Any = _UNSET, cast: Any = _UNSET, height: Any = _UNSET,
                strength: Any = _UNSET, length: Any = _UNSET) -> Doc:
    """An object's shadows: ``ground`` (the small shadow under its feet) and ``cast`` (its shadow from lamps; in an HD-2D
    room, from the sun).

    ``height`` (px; None: from the picture), ``strength`` (0-1, how much of a lamp's light it blocks) and
    ``length`` (a multiplier) tune the shadow from lamps. Settings left at their defaults are not stored.
    """
    from engine.prefabs import with_prefab  # noqa: PLC0415

    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    if ground is not _UNSET:
        entity.pop("shadow_enabled", None)
        if ground is not None and bool(ground) != has_ground_shadow(with_prefab(entity)):
            entity["shadow_enabled"] = bool(ground)  # only what differs from what it has without its own value is stored
    lamp_edit = any(arg is not _UNSET for arg in (cast, height, strength, length))  # (else its template's is not copied in)
    wanted = bool(cast) if cast is not _UNSET else casts_shadow(with_prefab(entity), out)  # (what the game must read back)
    value = (with_prefab(entity) if lamp_edit else entity).get("cast_shadow")  # (an edit starts from what it has now)
    settings: Doc = dict(value) if isinstance(value, dict) else ({"enabled": value} if isinstance(value, bool) else {})
    if cast is not _UNSET:
        settings["enabled"] = bool(cast)
    if height is not _UNSET:
        settings["height"] = None if height in (None, "") else round(_number(height, "The height", 4, 1000), 1)
    if strength is not _UNSET:
        settings["strength"] = round(_number(strength, "The strength", 0, 1), 2)
    if length is not _UNSET:
        settings["length"] = round(_number(length, "The length", 0.2, 3), 2)
    default_cast = casts_shadow(with_prefab({k: v for k, v in entity.items() if k != "cast_shadow"}), out)
    if settings.get("enabled") == default_cast:
        settings.pop("enabled")
    for key, default in (("height", None), ("strength", 0.85), ("length", 1.0)):
        if key in settings and settings[key] == default:
            settings.pop(key)
    entity.pop("cast_shadow", None)
    if settings:
        entity["cast_shadow"] = settings
    if casts_shadow(with_prefab(entity), out) != wanted:  # (an own value replaces its template's whole: say it)
        entity["cast_shadow"] = {**settings, "enabled": wanted}
    return _checked(scene, out)


# --- collision --------------------------------------------------------------------------------

COLLIDER_SHAPES = ("picture", "box", "circle")


def collider_of(entity: Doc, size: tuple[float, float] | None = None) -> Doc:
    """``{"kind": "picture"}``, or a box ``{w, h, offset_x, offset_y}`` or circle ``{r, ...}``.

    An automatic footprint (``auto``) has its numbers for ``size``, the picture's size as shown (32x32 if
    not given), and keeps ``auto: True``.
    """
    raw = (entity.get("components") or {}).get("collider") if isinstance(entity.get("components"), dict) else None
    if not isinstance(raw, dict) or raw.get("kind") not in ("box", "circle"):
        return {"kind": "picture"}
    if raw.get("kind") == "box" and raw.get("auto"):
        box = footprint(*(size or (32.0, 32.0)))  # (on its feet line, if it has one: physics_model.feet_line)
        box["offset_y"] += float(entity.get("feet_up") or 0.0) * float(entity.get("scale") or 1.0)
        return {"kind": "box", "auto": True, **box}
    out: Doc = {"kind": raw["kind"], "offset_x": float(raw.get("offset_x", raw.get("ox", 0)) or 0),
                "offset_y": float(raw.get("offset_y", raw.get("oy", 0)) or 0)}
    if raw["kind"] == "box":
        out.update(w=float(raw.get("w", raw.get("width", 32)) or 32), h=float(raw.get("h", raw.get("height", 32)) or 32))
    else:
        out["r"] = float(raw.get("r", raw.get("radius", 16)) or 16)
    return out


def set_collider(scene: Doc, entity_id: str, kind: str, *, w: Any = 32, h: Any = 16, r: Any = 12,
                 offset_x: Any = 0, offset_y: Any = 0, auto: bool = False) -> Doc:
    """How the object collides: its whole ``picture``, a ``box`` footprint or a ``circle``.

    Footprints let a tall object block where it stands (a tree's trunk, not its canopy). ``auto`` makes a box
    the feet of whatever picture the object has, at whatever size (characters start this way).
    """
    if kind not in COLLIDER_SHAPES:
        raise OpError(f"A collider is one of: {', '.join(COLLIDER_SHAPES)}.")
    entity = find_entity(scene, entity_id)
    components = dict(entity.get("components") or {}) if isinstance(entity.get("components"), dict) else {}
    if kind == "picture":
        components.pop("collider", None)
    elif kind == "box" and auto:
        components["collider"] = {"kind": "box", "auto": True}
    else:
        collider: Doc = {"kind": kind, "offset_x": round(_number(offset_x, "The offset", -4096, 4096), 2),
                         "offset_y": round(_number(offset_y, "The offset", -4096, 4096), 2)}
        if kind == "box":
            collider.update(w=round(_number(w, "The width", 1, 4096), 2), h=round(_number(h, "The height", 1, 4096), 2))
        else:
            collider["r"] = round(_number(r, "The radius", 1, 2048), 2)
        components["collider"] = collider
    return set_entity_fields(scene, entity_id, components=components or None)


def set_solid(scene: Doc, entity_id: str, solid: bool) -> Doc:
    """Whether the object blocks movement (it can still be talked to either way)."""
    return set_entity_fields(scene, entity_id, solid=True if solid else None)


# --- animation (the Animator behaviour) -------------------------------------------------------


def animation_clips(entity: Doc) -> Doc:
    config = (entity.get("behaviour_config") or {}).get("Animator")
    clips = config.get("animations") if isinstance(config, dict) else None
    return copy.deepcopy(clips) if isinstance(clips, dict) else {}


def clip_spec(sheet: str, frame_width: Any, frame_height: Any, columns: int, row: Any, first: Any, count: Any,
              fps: Any, *, flip_x: bool = False, sheet_rows: int | None = None) -> Doc:
    """An Animator clip: ``count`` frames from ``row`` (0 = top), starting at column ``first``."""
    if not str(sheet or "").strip():
        raise OpError("Choose the image the frames come from.")
    fw, fh = int(_number(frame_width, "The frame width", 1, 4096)), int(_number(frame_height, "The frame height", 1, 4096))
    row_n, first_n = int(_number(row, "The row", 0, 4096)), int(_number(first, "The first frame", 0, 4096))
    count_n = int(_number(count, "The number of frames", 1, 4096))
    if sheet_rows is not None and row_n >= sheet_rows:
        raise OpError(f"The image has {sheet_rows} row(s) of frames: rows 0 to {sheet_rows - 1}.")
    if columns >= 1 and first_n + count_n > columns:
        raise OpError(f"That row has {columns} frames: frames {first_n + 1}-{first_n + count_n} don't fit.")
    spec: Doc = {"sheet": str(sheet), "frame_width": fw, "frame_height": fh,
                 "start": row_n * max(1, columns) + first_n, "frames": count_n, "fps": _number(fps, "The speed", 0.1, 120)}
    if flip_x:
        spec["flip_x"] = True
    return spec


def clip_position(clip: Doc, columns: int) -> tuple[int, int]:
    """``(row, first column)`` of a clip's first frame."""
    return divmod(int(clip.get("start", 0) or 0), max(1, int(columns)))


def character_clips(sheet: str, frame_width: Any, frame_height: Any, columns: int, rows: dict[str, Any], *,
                    walk_first: Any = 0, walk_count: Any = 3, idle_first: Any = 0, idle_count: Any = 1,
                    walk_fps: Any = 8, idle_fps: Any = 2, sheet_rows: int | None = None) -> Doc:
    """Idle and walk clips for each of the four directions, from one row per direction.

    A direction without a row (usually ``left``) mirrors ``right``.
    """
    clips: Doc = {}
    for direction in DIRECTIONS:
        row, flip = rows.get(direction), False
        if row in (None, "") and direction == "left":
            row, flip = rows.get("right"), True
        if row in (None, ""):
            raise OpError(f"Which row of frames walks {direction}?")
        clips[f"walk_{direction}"] = clip_spec(sheet, frame_width, frame_height, columns, row, walk_first, walk_count,
                                               walk_fps, flip_x=flip, sheet_rows=sheet_rows)
        clips[f"idle_{direction}"] = clip_spec(sheet, frame_width, frame_height, columns, row, idle_first, idle_count,
                                               idle_fps, flip_x=flip, sheet_rows=sheet_rows)
    return clips


def set_animation(scene: Doc, entity_id: str, clips: Doc) -> Doc:
    """Replace the object's Animator clips (adding the Animator; no clips removes it).

    With idle_ and walk_ clips for all four directions the Animator turns to face the way the
    object moves. A character that turns eight ways and still has clips for a diagonal keeps doing so.
    The older frame-list animation (entity ``animations``) is dropped: two animation systems on one
    object fight over its picture.
    """
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    entity.pop("animations", None)
    if not clips:
        _drop_behaviour(entity, "Animator")
        return _checked(scene, out)
    config = _behaviour_config(entity, "Animator", create=True)
    assert config is not None
    config["animations"] = copy.deepcopy(clips)
    diagonals = {f"{kind}_{side}" for kind in ("idle", "walk") for side in ("up_left", "up_right", "down_left", "down_right")}
    if config.get("directional_mode") == "8-way" and diagonals & clips.keys():
        if config.get("animation_state") not in clips:
            config["animation_state"] = next(iter(clips))
    elif all(f"{kind}_{d}" in clips for kind in ("idle", "walk") for d in DIRECTIONS):
        facing = config.get("facing_default") if config.get("facing_default") in DIRECTIONS else "down"
        config.update(directional_mode="4-way", enable_auto_state=True, idle_clip="idle_down", walk_clip="walk_down",
                      facing_default=facing, animation_state=f"idle_{facing}", speed_threshold=5.0)
    else:
        config["directional_mode"] = "none"
        if config.get("animation_state") not in clips:
            config["animation_state"] = next(iter(clips))
    return _checked(scene, out)


def set_clip(scene: Doc, entity_id: str, name: str, spec: Doc | None) -> Doc:
    """Add or replace one clip (None removes it)."""
    name = str(name).strip()
    if not name:
        raise OpError("A clip needs a name, like walk_left.")
    clips = animation_clips(find_entity(scene, entity_id))
    if spec is None:
        clips.pop(name, None)
    else:
        clips[name] = copy.deepcopy(spec)
    return set_animation(scene, entity_id, clips)


# --- conversations (the Dialogue behaviour's graph) -------------------------------------------


def conversation(entity: Doc) -> Doc:
    """An object's conversation, ready to show: lines, start rules and options. Whatever the file holds, what comes out
    has the kinds a reader expects (a flag list is a list of names, a counter change a number...), read as the game reads
    it. What it can't read is left out here, stays in the room, and is named: ``odd`` maps a line's id to the settings of
    it (``(line, choice index)`` to those of a choice, None to the conversation's own) made in the file in another way; ``unreadable``: the whole
    conversation is (nothing of it is edited then); ``odd_lines``: how many lines are no lines. ``starts`` is as the room
    has it (an entry may be anything), [] for no list."""
    config = (entity.get("behaviour_config") or {}).get("Dialogue")
    unreadable = bool(config) and not isinstance(config, dict)
    config = config if isinstance(config, dict) else {}
    raw_graph = config.get("dialogue")
    graph: Doc = raw_graph if isinstance(raw_graph, dict) else {}
    raw_nodes, raw_starts, lines = graph.get("nodes"), graph.get("starts"), config.get("dialogue_lines")
    odd: dict[Any, list[str]] = {}
    nodes = {node_id: _line_view(node_id, node, odd) for node_id, node in raw_nodes.items() if isinstance(node, dict)} \
        if isinstance(raw_nodes, dict) else {}
    whole = {"Openings": raw_starts, "Requires flags (Conditions)": config.get("require_flags"),
             "Not if flags (Conditions)": config.get("forbid_flags"), "Old lines": lines}
    odd[None] = [label for label, value in whole.items() if value and not isinstance(value, (list, str) if "flags" in label else list)]
    start = graph.get("start")
    return {"speaker": str(graph.get("speaker") or entity.get("name") or ""),
            "start": start if isinstance(start, str) and start in nodes else next(iter(nodes), None),
            "nodes": nodes, "starts": copy.deepcopy(raw_starts) if isinstance(raw_starts, list) else [],
            "require_flags": flags_of(config.get("require_flags")), "forbid_flags": flags_of(config.get("forbid_flags")),
            "auto_start": bool(config.get("auto_start")), "once": bool(config.get("once", True)), "odd": odd,
            "odd_lines": len(raw_nodes) - len(nodes) if isinstance(raw_nodes, dict) else 0,
            "unreadable": unreadable or any(value and not isinstance(value, dict) for value in (raw_graph, raw_nodes)),
            "legacy_lines": [x for x in lines if isinstance(x, str)] if isinstance(lines, list) and not nodes else []}


_CHOICE_FLAGS = {"require_flags": "Requires flags", "forbid_flags": "Not if flags", "clear_flags": "Clears flags"}


def _text_of(value: Any) -> str:
    return value if isinstance(value, str) else "" if value is None else str(value)


def _line_view(node_id: str, node: Doc, odd: dict[Any, list[str]]) -> Doc:
    """A conversation's line as ``conversation`` shows it; what is of no use to a reader is noted in ``odd``."""
    out = {**copy.deepcopy(node), **{key: _text_of(node[key]) for key in ("text", "speaker", "next") if key in node}}
    choices = node.get("choices")
    if choices and not isinstance(choices, list):
        odd[node_id] = ["Choices"]
    if "choices" in node:
        out["choices"] = [_choice_view((node_id, i), choice, odd) for i, choice in enumerate(choices)] \
            if isinstance(choices, list) else []
    return out


def _choice_view(at: tuple[str, int], choice: Any, odd: dict[Any, list[str]]) -> Doc:
    if isinstance(choice, str):
        return {"text": choice}
    if not isinstance(choice, dict):
        odd[at] = ["Choice"]
        return {"text": "(made in the file)"}
    out = {**copy.deepcopy(choice), **{key: _text_of(choice[key]) for key in ("text", "next") if key in choice}}
    wrong = [label for key, label in _CHOICE_FLAGS.items() if choice.get(key) and not isinstance(choice[key], (str, list))]
    out.update({key: flags_of(choice[key]) for key in _CHOICE_FLAGS if key in choice})
    flags, steps = choice.get("set_flags"), choice.get("inc_counters")
    if flags is not None and not isinstance(flags, dict):
        out["set_flags"] = {}
        wrong.append("Sets flags")
    if steps is not None:
        out["inc_counters"] = {k: v for k, v in steps.items() if _is_amount(v)} if isinstance(steps, dict) else {}
        if not isinstance(steps, dict) or len(out["inc_counters"]) < len(steps):
            wrong.append("Counts up")
    if wrong:
        odd[at] = wrong
    return out


def _is_amount(value: Any) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError, OverflowError):
        return False


def _keep_unreadable(entity: Doc) -> None:
    """Refuse an edit that would put a new conversation in place of one Mesh can't read."""
    if conversation(entity)["unreadable"]:
        raise OpError("This conversation is made in the file in a way Mesh can't change without losing it, so nothing was "
                      "changed.")


def _take_old_lines(config: Doc) -> Any:
    """The old one-list ``dialogue_lines``, taken out of ``config`` (the lines are the source of truth now); what is no
    list of words is kept there as it is."""
    lines = config.get("dialogue_lines")
    if not lines or (isinstance(lines, list) and all(isinstance(x, (str, int, float)) for x in lines)):
        config.pop("dialogue_lines", None)
    return lines


def _graph(entity: Doc) -> tuple[Doc, Doc, Doc]:
    """``(Dialogue config, graph, nodes)`` for editing, creating the Dialogue if needed.

    Old one-list ``dialogue_lines`` become a chain of lines, so nothing typed before is lost.
    """
    _keep_unreadable(entity)
    fresh = "Dialogue" not in entity_behaviours(entity)
    config = _behaviour_config(entity, "Dialogue", create=True)
    assert config is not None
    if fresh:
        config["once"] = False  # a conversation you can have again; "Only once" turns this on
    graph = config.get("dialogue")
    if not isinstance(graph, dict):
        graph = config["dialogue"] = {"speaker": entity.get("name") or "", "nodes": {}}
    nodes = graph.get("nodes")
    if not isinstance(nodes, dict):
        nodes = graph["nodes"] = {}
    lines = _take_old_lines(config)
    if not nodes and isinstance(lines, list):
        previous = None
        for text in [str(x) for x in lines if isinstance(x, (str, int, float)) and str(x).strip()]:
            node_id = _new_line_id(nodes, str(entity.get("id") or ""))
            nodes[node_id] = {"text": text}
            if previous:
                nodes[previous]["next"] = node_id
            previous = node_id
    if nodes and not (isinstance(graph.get("start"), str) and graph["start"] in nodes):
        graph["start"] = next(iter(nodes))
    return config, graph, nodes


def line_order(nodes: Doc) -> list[str]:
    """A conversation's lines in the order they were written: "root" (the first line Studio writes) first, then
    ``line_2``, ``line_3`` ... by their number, then any other names alphabetically. Saving writes a conversation's
    lines sorted by name (``json_io.dumps_stable``), so the order they were added in isn't kept in the file; this is the
    same before and after saving, so Studio's line numbers mean the same lines after a room is reopened (Watchfire R4).
    The name itself breaks any tie (``line_02`` before ``line_2``): the order never depends on the file's."""
    def key(node_id: str) -> tuple[int, int, str]:
        number = _line_number(node_id)
        return (0, 0, node_id) if node_id == "root" else (1, number, node_id) if number is not None else (2, 0, node_id)

    return sorted(nodes, key=key)


def _line_number(node_id: str) -> int | None:
    numbered = re.fullmatch(r"line_(\d+)", node_id)
    return int(numbered.group(1)) if numbered else None


def _new_line_id(nodes: Doc, entity_id: str = "") -> str:
    """The next line's id: numbered after every ``line_N`` there and every one its conversation (``entity_id``'s) had
    this session (#462 R3: deleting the last line and adding one used to give the new line the deleted one's id, and a
    proposal about the deleted line then changed the new one), and after the line count (``line_2`` after ``root``).
    Outside Mesh Studio's edits, after the lines there, as always."""
    had = _lines_had(entity_id)
    n = max([len(nodes)] + [k for k in map(_line_number, [*nodes, *had]) if k is not None]) + 1
    while f"line_{n}" in nodes or f"line_{n}" in had:
        n += 1
    return f"line_{n}"


def _node(nodes: Doc, node_id: str) -> Doc:
    node = nodes.get(node_id)
    if not isinstance(node, dict):
        raise OpError(f"This conversation has no line '{node_id}'.")
    return node


def _target(nodes: Doc, value: Any) -> str | None:
    target = str(value or "").strip()
    if target and target not in nodes:
        raise OpError(f"This conversation has no line '{target}' to go to.")
    return target or None


def add_line(scene: Doc, entity_id: str, *, after: str | None = None, text: str = "...",
             speaker: str | None = None, link: bool = True) -> tuple[Doc, str]:
    """A new line, after ``after`` (spliced into its flow) or at the end of the conversation.

    At the end, the last line runs on into it when it can (no next line, no choices); ``link=False`` adds
    it on its own instead, for an opening or a choice to lead to later.
    """
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    _config, graph, nodes = _graph(entity)
    node_id = _new_line_id(nodes, str(entity_id))
    node: Doc = {"text": str(text).strip() or "..."}
    if speaker:
        node["speaker"] = str(speaker)
    if after:
        before = _node(nodes, after)
        if before.get("next"):
            node["next"] = before["next"]
        before["next"] = node_id
    elif nodes and link:
        last = line_order(nodes)[-1]  # (the last line as numbered, not the last one in the file)
        if isinstance(nodes[last], dict) and not nodes[last].get("next") and not nodes[last].get("choices"):
            nodes[last]["next"] = node_id
    nodes[node_id] = node
    graph.setdefault("start", node_id)
    return _checked(scene, out), node_id


def set_line(scene: Doc, entity_id: str, node_id: str, *, text: Any = _UNSET, speaker: Any = _UNSET,
             next_line: Any = _UNSET) -> Doc:
    """Edit a conversation line: its words, speaker, and the line that follows (empty: the conversation ends)."""
    out = copy.deepcopy(scene)
    _config, _graph_doc, nodes = _graph(find_entity(out, entity_id))
    node = _node(nodes, node_id)
    if text is not _UNSET:
        if not str(text).strip():
            raise OpError("A line needs some words.")
        node["text"] = str(text).strip()
    if speaker is not _UNSET:
        if str(speaker or "").strip():
            node["speaker"] = str(speaker).strip()
        else:
            node.pop("speaker", None)
    if next_line is not _UNSET:
        target = _target(nodes, next_line)
        if target == node_id:
            raise OpError("A line can't lead to itself.")
        if target:
            node["next"] = target
        else:
            node.pop("next", None)
    return _checked(scene, out)


def remove_line(scene: Doc, entity_id: str, node_id: str) -> Doc:
    """Delete a line; whatever led to it now leads where it led (or ends)."""
    out = copy.deepcopy(scene)
    _config, graph, nodes = _graph(find_entity(out, entity_id))
    removed = _node(nodes, node_id)
    if len(nodes) == 1:
        raise OpError("A conversation needs at least one line. Remove the Dialogue behaviour to remove it.")
    follow = removed.get("next") if removed.get("next") != node_id else None
    del nodes[node_id]
    for node in nodes.values():
        if not isinstance(node, dict):
            continue  # (no line: kept as it is)
        if node.get("next") == node_id:
            if follow:
                node["next"] = follow
            else:
                node.pop("next", None)
        for choice in node["choices"] if isinstance(node.get("choices"), list) else ():
            if isinstance(choice, dict) and choice.get("next") == node_id:
                choice.pop("next", None)
    if isinstance(graph.get("starts") or [], list):  # (what is no opening is kept as it is)
        graph["starts"] = [rule for rule in graph.get("starts") or []
                           if not (isinstance(rule, dict) and rule.get("node") == node_id)]
        if not graph["starts"]:
            graph.pop("starts")
    if graph.get("start") == node_id:
        graph["start"] = follow if isinstance(follow, str) and follow in nodes else line_order(nodes)[0]
    return _checked(scene, out)


def add_choice(scene: Doc, entity_id: str, node_id: str, text: str = "Choice") -> Doc:
    """Add a choice to a conversation line (choices replace the line's 'then' link)."""
    out = copy.deepcopy(scene)
    _config, _graph_doc, nodes = _graph(find_entity(out, entity_id))
    node = _node(nodes, node_id)
    if node.get("choices") and not isinstance(node["choices"], list):
        raise OpError("This line's choices are made in the file in a way Mesh can't change, so nothing was changed.")
    node.pop("next", None)  # with choices, each choice says where the conversation goes
    node["choices"] = [*(node.get("choices") or [])]
    node["choices"].append({"text": str(text).strip() or "Choice"})
    return _checked(scene, out)


def set_choice(scene: Doc, entity_id: str, node_id: str, index: int, *, text: Any = _UNSET, next_line: Any = _UNSET,
               require_flags: Any = _UNSET, forbid_flags: Any = _UNSET, set_flags: Any = _UNSET,
               clear_flags: Any = _UNSET, add_counters: Any = _UNSET, once: Any = _UNSET,
               require_counters: Any = _UNSET, give_item: Any = _UNSET, take_item: Any = _UNSET,
               require_items: Any = _UNSET, hide_when_unmet: Any = _UNSET) -> Doc:
    """Edit a choice: its words, where it leads, what it needs and what it changes.

    ``require_counters`` is ``{"gold": 50}``; ``give_item`` / ``take_item`` / ``require_items`` are an item id,
    ``{"id": "rope", "count": 2}`` or a list of these (what else such an object holds is kept, and so is an entry of a
    list, or in place of one, that the answer already has and the game can't read). Empty (or None) removes any of them."""
    out = copy.deepcopy(scene)
    _config, _graph_doc, nodes = _graph(find_entity(out, entity_id))
    choices = _node(nodes, node_id).get("choices")
    choices = choices if isinstance(choices, list) else []
    if not 0 <= index < len(choices):
        raise OpError("That choice isn't there any more.")
    choice = choices[index] if isinstance(choices[index], dict) else {"text": str(choices[index])}
    choices[index] = choice
    if text is not _UNSET:
        if not str(text).strip():
            raise OpError("A choice needs some words.")
        choice["text"] = str(text).strip()
    if next_line is not _UNSET:
        target = _target(nodes, next_line)
        if target:
            choice["next"] = target
        else:
            choice.pop("next", None)
    for key, value in (("require_flags", require_flags), ("forbid_flags", forbid_flags), ("clear_flags", clear_flags)):
        if value is not _UNSET:
            names = flag_names(value)
            if names:
                choice[key] = names
            else:
                choice.pop(key, None)
    if set_flags is not _UNSET:
        names = flag_names(set_flags)
        if names:
            choice["set_flags"] = {name: True for name in names}
        else:
            choice.pop("set_flags", None)
    if add_counters is not _UNSET:
        steps = counter_steps(add_counters)
        if steps:
            choice["inc_counters"] = steps
        else:
            choice.pop("inc_counters", None)
    if once is not _UNSET:
        if once:
            choice["once"] = True
        else:
            choice.pop("once", None)
    if hide_when_unmet is not _UNSET:
        if hide_when_unmet:
            choice["when_unmet"] = "hide"
        else:
            choice.pop("when_unmet", None)
    if require_counters is not _UNSET:
        try:  # (the game's and the scene validator's own rule)
            amounts = parse_counter_amounts(require_counters or None)
        except ValueError as exc:
            raise OpError(f"require_counters: {exc}") from exc
        if amounts:
            choice["require_counters"] = amounts
        else:
            choice.pop("require_counters", None)
    for key, value in (("give_item", give_item), ("take_item", take_item), ("require_items", require_items)):
        if value is not _UNSET:
            entries = [_item_entry(key, entry, choice.get(key)) for entry in
                       (value if isinstance(value, list) else [value] if value else [])]
            if entries:
                choice[key] = entries
            else:
                choice.pop(key, None)
    return _checked(scene, out)


def _choice_at(scene: Doc, entity_id: str, node_id: str, index: int) -> tuple[str | None, bool, str]:
    """``(id, whether it is "Choice once", its words)`` of a conversation line's answer ``index`` (the id None: it has none),
    read without changing the room."""
    _config, _graph_doc, nodes = _graph(find_entity(copy.deepcopy(scene), entity_id))
    choices = _node(nodes, node_id).get("choices") or []
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(choices):
        raise OpError("That choice isn't there any more.")
    choice = choices[index] if isinstance(choices[index], dict) else {"text": str(choices[index])}
    own = choice.get("id")
    return (own.strip() if isinstance(own, str) and own.strip() else None), bool(choice.get("once")), str(choice.get("text") or "")


def _link_choice(scene: Doc, entity_id: str, node_id: str, index: int, *, choice_id: str) -> Doc:
    """An answer made to be listened to by a quest (``Project.link_answer``): it gets ``choice_id`` (first in it). Nothing
    else of it changes: the quest sets the flags, not the answer."""
    out = copy.deepcopy(scene)
    _config, _graph_doc, nodes = _graph(find_entity(out, entity_id))
    choices = _node(nodes, node_id).get("choices") or []
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(choices):
        raise OpError("That choice isn't there any more.")
    choice = choices[index] if isinstance(choices[index], dict) else {"text": str(choices[index])}
    choices[index] = {"id": choice_id, **{k: v for k, v in choice.items() if k != "id"}}
    return _checked(scene, out)


def _item_entry(key: str, entry: Any, had: Any) -> Any:
    """One item an answer names, as the room keeps it."""
    try:
        [(item, count)] = parse_item_specs([entry])
    except ValueError as exc:
        if entry in (had if isinstance(had, list) else [had]):
            return copy.deepcopy(entry)
        raise OpError(f"{key}: {exc}") from exc
    if isinstance(entry, dict) and set(entry) - {"id", "count"}:
        return {**copy.deepcopy(entry), "id": item, "count": count}
    return item if count == 1 else {"id": item, "count": count}


def remove_choice(scene: Doc, entity_id: str, node_id: str, index: int) -> Doc:
    """Remove a conversation line's choice ``index`` (0 is the first)."""
    out = copy.deepcopy(scene)
    _config, _graph_doc, nodes = _graph(find_entity(out, entity_id))
    node = _node(nodes, node_id)
    choices = node["choices"] if isinstance(node.get("choices"), list) else []
    if not 0 <= index < len(choices):
        raise OpError("That choice isn't there any more.")
    del choices[index]
    if not choices:
        node.pop("choices", None)
    return _checked(scene, out)


def set_conversation(scene: Doc, entity_id: str, *, speaker: Any = _UNSET, start: Any = _UNSET, once: Any = _UNSET,
                     auto_start: Any = _UNSET, require_flags: Any = _UNSET, forbid_flags: Any = _UNSET) -> Doc:
    """Conversation-wide options: who speaks, the first line, and when it can happen at all."""
    out = copy.deepcopy(scene)
    config, graph, nodes = _graph(find_entity(out, entity_id))
    if speaker is not _UNSET:
        graph["speaker"] = str(speaker or "").strip()
    if start is not _UNSET:
        target = _target(nodes, start)
        if not target:
            raise OpError("Choose the line the conversation starts with.")
        graph["start"] = target
    if once is not _UNSET:
        config["once"] = bool(once)
        graph.pop("once", None)  # (the game would read that one first)
    if auto_start is not _UNSET:
        config["auto_start"] = bool(auto_start)
    for key, value in (("require_flags", require_flags), ("forbid_flags", forbid_flags)):
        if value is not _UNSET:
            config[key] = flag_names(value)
    return _checked(scene, out)


def set_start_rules(scene: Doc, entity_id: str, rules: list[Doc]) -> Doc:
    """Opening lines by flags, first match wins: ``[{node, require_flags, forbid_flags}]``. An entry the conversation
    already has, whatever it is, stays as it is."""
    out = copy.deepcopy(scene)
    _config, graph, nodes = _graph(find_entity(out, entity_id))
    had = graph.get("starts")
    if had and not isinstance(had, list):
        raise OpError("This conversation's openings are made in the file in a way Mesh can't change, so nothing was changed.")
    clean = []
    for rule in rules:
        if rule in (had or []):
            clean.append(copy.deepcopy(rule))
            continue
        if not isinstance(rule, dict):
            raise OpError(f"An opening is an object with the line it starts with, not {rule!r}.")
        target = _target(nodes, rule.get("node"))
        if not target:
            raise OpError("Each opening needs the line it starts with.")
        clean.append({"node": target, "require_flags": flag_names(rule.get("require_flags")),
                      "forbid_flags": flag_names(rule.get("forbid_flags"))})
    if clean:
        graph["starts"] = clean
    else:
        graph.pop("starts", None)
    return _checked(scene, out)


# --- conditions and changing state ------------------------------------------------------------


def set_show_when(scene: Doc, entity_id: str, require: Any, forbid: Any) -> Doc:
    """Show the object only while flags allow (hidden objects don't block and can't be used)."""
    need, never = flag_names(require), flag_names(forbid)
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    if not need and not never:
        _drop_behaviour(entity, "ConditionalActivator")
    else:
        config = _behaviour_config(entity, "ConditionalActivator", create=True)
        assert config is not None
        config.update(require_flags=need, forbid_flags=never)
        config.pop("flags", None)
    return _checked(scene, out)


def picture_rules(entity: Doc) -> list[Doc]:
    config = (entity.get("behaviour_config") or {}).get("PictureByFlags")
    rules = config.get("pictures") if isinstance(config, dict) else None
    return copy.deepcopy(rules) if isinstance(rules, list) else []


def set_picture_rules(scene: Doc, entity_id: str, rules: list[Doc]) -> Doc:
    """Pictures the object switches to while flags allow: ``[{sprite, require_flags, forbid_flags}]``. An entry the
    object already has, whatever it is, stays as it is."""
    clean = []
    had = picture_rules(find_entity(scene, entity_id))
    for rule in rules:
        if rule in had:
            clean.append(copy.deepcopy(rule))
            continue
        if not isinstance(rule, dict):
            raise OpError(f"A picture change is an object with a picture, not {rule!r}.")
        sprite = str(rule.get("sprite") or "").strip()
        if not sprite:
            raise OpError("Each picture change needs a picture.")
        clean.append({"sprite": sprite, "require_flags": flag_names(rule.get("require_flags")),
                      "forbid_flags": flag_names(rule.get("forbid_flags"))})
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    if not clean:
        _drop_behaviour(entity, "PictureByFlags")
    else:
        config = _behaviour_config(entity, "PictureByFlags", create=True)
        assert config is not None
        config["pictures"] = clean
    return _checked(scene, out)


# --- trigger zones ----------------------------------------------------------------------------


def zone_event(entity_id: str) -> str:
    return f"zone_entered:{entity_id}"


def trigger_zone(entity: Doc) -> Doc | None:
    """The object's enter-zone trigger: size, once, and what entering does; None if it has none."""
    if "TriggerVolume" not in entity_behaviours(entity):
        return None
    configs = entity.get("behaviour_config") or {}
    volume = configs.get("TriggerVolume") or {}
    event = zone_event(str(entity.get("id")))
    dialogue = configs.get("Dialogue") or {}
    state = configs.get("SetGameStateOnEvent") or {}
    sets = list((state.get("set_flags") or {}).keys()) if state.get("event_type") == event else []
    return {"width": float(volume.get("width", 64) or 64), "height": float(volume.get("height", 64) or 64),
            "once": bool(volume.get("one_shot", False)), "set_flags": sets,
            "start_conversation": "Dialogue" in entity_behaviours(entity) and dialogue.get("start_event") == event}


def set_trigger_zone(scene: Doc, entity_id: str, *, width: Any, height: Any, once: bool = True,
                     start_conversation: bool = False, set_flags: Any = ()) -> Doc:
    """Make the object a zone the player walks into: it can start the object's conversation
    and set flags. Uses TriggerVolume (it announces the entry), Dialogue's start_event and
    SetGameStateOnEvent; nothing new runs."""
    w, h = _number(width, "The zone's width", 4, 8192), _number(height, "The zone's height", 4, 8192)
    flags = flag_names(set_flags)
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    event = zone_event(entity_id)
    state = (entity.get("behaviour_config") or {}).get("SetGameStateOnEvent")
    if "SetGameStateOnEvent" in entity_behaviours(entity) and isinstance(state, dict) and state.get("event_type") not in (None, "", event):
        raise OpError("This object already changes flags on another event; use a separate object for the zone.")
    volume = _behaviour_config(entity, "TriggerVolume", create=True)
    assert volume is not None
    volume.update(volume_type="rect", width=round(w, 2), height=round(h, 2), target_tags=["player"],
                  on_enter_event=event, on_exit_event=f"zone_left:{entity_id}", one_shot=bool(once), enabled=True)
    dialogue = _behaviour_config(entity, "Dialogue", create=False)
    if start_conversation:
        if dialogue is None:
            raise OpError("Write the conversation first (Dialogue tab), then let the zone start it.")
        dialogue["start_event"] = event
    elif dialogue is not None and dialogue.get("start_event") == event:
        dialogue.pop("start_event", None)
    if flags:
        config = _behaviour_config(entity, "SetGameStateOnEvent", create=True)
        assert config is not None
        config.update(event_type=event, set_flags={name: True for name in flags}, once=bool(once))
    elif "SetGameStateOnEvent" in entity_behaviours(entity):
        _drop_behaviour(entity, "SetGameStateOnEvent")
    return _checked(scene, out)


def remove_trigger_zone(scene: Doc, entity_id: str) -> Doc:
    """Stop the object being a trigger zone (its conversation stays)."""
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    event = zone_event(entity_id)
    _drop_behaviour(entity, "TriggerVolume")
    state = (entity.get("behaviour_config") or {}).get("SetGameStateOnEvent") or {}
    if state.get("event_type") == event:
        _drop_behaviour(entity, "SetGameStateOnEvent")
    dialogue = (entity.get("behaviour_config") or {}).get("Dialogue")
    if isinstance(dialogue, dict) and dialogue.get("start_event") == event:
        dialogue.pop("start_event", None)
    return _checked(scene, out)


# --- flags ------------------------------------------------------------------------------------


def flag_uses(rooms: dict[str, tuple[str, Doc]]) -> dict[str, list[str]]:
    """Every flag the project mentions, with where: ``{flag: ["Cemetery: Shovel sets it", ...]}``.

    ``rooms`` maps a room key to ``(label, scene)``. Flags have no separate list: a flag
    exists because something sets or checks it.
    """
    found: dict[str, list[str]] = {}

    def note(flag: Any, where: str) -> None:
        name = str(flag).strip()
        if name and where not in found.setdefault(name, []):
            found[name].append(where)

    def walk(value: Any, where: str) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if key in ("require_flags", "forbid_flags", "flags", "forbidden_flags"):
                    for flag in flag_list(item):
                        note(flag, f"{where} checks it")
                elif key in ("set_flags", "clear_flags"):
                    for flag in (item.keys() if isinstance(item, dict) else flag_list(item)):
                        note(flag, f"{where} {'sets' if key == 'set_flags' else 'clears'} it")
                else:
                    walk(item, where)
        elif isinstance(value, list):
            for item in value:
                walk(item, where)

    def flag_list(item: Any) -> list[str]:
        if isinstance(item, str):
            return [part.strip() for part in item.split(",") if part.strip()]
        return [str(x) for x in item] if isinstance(item, list) else []

    for _key, (label, scene) in rooms.items():
        for entity in entities(scene):
            walk({k: v for k, v in entity.items() if k not in ("x", "y")}, f"{label}: {both_names(entity, 'object')}")
    return dict(sorted(found.items()))


# --- the shared player ----------------------------------------------------------------------
# A game has one player. Each room keeps only where its player starts (a thin ``{"id", "x", "y",
# "prefab_id": "player"}`` entity) and the definition (picture, size, collision, behaviours, animation)
# is the project's ``player`` prefab in ``assets/prefabs.json``, which the runtime already resolves.
# Rooms are expanded for editing (the player looks like any object to the ops) and split again when stored.

def shared_player_ids(scene: Doc) -> list[str]:
    """Ids of the room's entities that are the shared player."""
    return [str(e["id"]) for e in entities(scene) if e.get("prefab_id") == PLAYER_PREFAB and e.get("id")]


def player_definition(entity: Doc) -> Doc:
    """What every room's player shares: the entity without its room-specific fields."""
    return {k: copy.deepcopy(v) for k, v in entity.items() if k not in ROOM_PLAYER_FIELDS and k != "prefab_id"}


def expand_players(scene: Doc, definition: Doc | None) -> Doc:
    """The room as an editor sees it: each shared-player reference filled in from ``definition``."""
    ids = shared_player_ids(scene)
    if not ids or definition is None:
        return scene
    out: Doc = copy_json(scene)
    out["entities"] = [{**copy.deepcopy(definition), **{k: e[k] for k in ROOM_PLAYER_FIELDS if k in e}}
                       if e.get("id") in ids and e.get("prefab_id") == PLAYER_PREFAB else e for e in entities(out)]
    return out


def split_players(scene: Doc, ids: Iterable[str], shared: Doc | None = None) -> tuple[Doc, Doc | None]:
    """Undo ``expand_players`` after an edit: ``(room with thin references, the player's definition or None)``.

    The definition comes back as the edited player has it, so changing the player's picture in any room
    changes the one definition every room uses.
    """
    wanted = set(ids)
    definition: Doc | None = None
    out: Doc = copy_json(scene)
    rebuilt = []
    for entity in entities(out):
        if entity.get("id") in wanted and entity.get("prefab_id") != PLAYER_PREFAB:
            definition = player_definition(entity)
            if isinstance(shared, dict) and "elevation" in shared:  # (a hand-made definition's: left where it is)
                definition["elevation"] = copy.deepcopy(shared["elevation"])
            entity = thin_player(entity, shared)
        rebuilt.append(entity)
    out["entities"] = rebuilt
    return out, definition


def legacy_player(scene: Doc) -> Doc | None:
    """A room's own full player entity (the pre-sharing layout), or None: the room's player (in the runtime finder's
    order), unless that is the shared player's thin reference."""
    player = primary_player_payload(entities(scene))
    return None if player is None or player.get("prefab_id") else player


_FIELD_LABELS = {"sprite": "picture", "scale": "size", "flip_x": "mirroring", "components": "collision",
                 "solid": "collision", "sprite_sheet": "animation", "animations": "animation", "behaviours": "behaviours",
                 "behaviour_config": "behaviour settings", "name": "name", "tag": "tag"}


def player_differences(players: dict[str, Doc], reference: str) -> dict[str, list[str]]:
    """For each room whose player differs from ``reference``'s: what differs, in words (picture, size...)."""
    base = player_definition(players[reference])
    out: dict[str, list[str]] = {}
    for key, entity in players.items():
        if key == reference:
            continue
        other = player_definition(entity)
        labels = sorted({_FIELD_LABELS.get(k, k) for k in set(base) | set(other) if base.get(k) != other.get(k)})
        if labels:
            out[key] = labels
    return out


def player_prefab_entry(definition: Doc) -> Doc:
    """The ``assets/prefabs.json`` entry that holds the shared player."""
    return {"id": PLAYER_PREFAB, "display_name": str(definition.get("name") or "Player"), "tags": ["player"],
            "metadata": {"shared_player": True, "note": "the game's player: every room uses it"},
            "entity": copy.deepcopy(definition)}


# --- an HD-2D room made in Studio and its size (Milestone 22A; its camera, sun and sky: engine.project_ops_hd2d) ---

HD2D_SIZE_M = (8.0, 256.0)  # a new HD-2D room's width and depth, metres


def make_hd2d_room(scene: Doc, scene_path: str, width_m: Any, depth_m: Any, *, outdoor: bool = True,
                   tilesets: list[tuple[str, int]] | None = None) -> tuple[Doc, str, Doc]:
    """Make the room an HD-2D room ``width_m`` x ``depth_m`` metres (8-256 each), as the HD-2D template makes its
    village (``engine.hd2d.starter_village``): a plain map of that size (Mesh Studio paints on it; HD-2D draws the
    models and the ground), the starter kit's grass over it, a gameplay camera framed for it (outdoor, or indoor:
    steeper and closer, a darker sky), Mesh's default sun; its player starts in its middle. Its 2D map and
    settings are replaced. Returns ``(scene,
    map_path, map_skeleton)``; the caller writes the map file (as for ``add_map``). The project needs the starter kit
    (``engine.hd2d.catalog.install_kit``) for its grass and models."""
    from engine.hd2d.starter_village import GRASS, INDOOR_VIEW, OUTDOOR_VIEW, SUN  # noqa: PLC0415

    size = []
    for name, value in (("width", width_m), ("depth", depth_m)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
                or not HD2D_SIZE_M[0] <= float(value) <= HD2D_SIZE_M[1]:
            raise OpError(f"An HD-2D room's {name} must be {HD2D_SIZE_M[0]:g} to {HD2D_SIZE_M[1]:g} m (got {value!r}).")
        size.append(int(round(float(value))))
    w, d = size
    out = copy.deepcopy(scene)
    out.pop("tilemap", None)
    out, map_path, skeleton = add_map(out, scene_path, width=w, height=d, ground=STARTER_GRASS, tilesets=tilesets)
    view, pitch = (OUTDOOR_VIEW, 30.0) if outdoor else (INDOOR_VIEW, 55.0)
    camera = {"pitch": pitch, "fov": 12.0, "distance": round(view / 2 / math.tan(math.radians(12.0 / 2)), 3),
              "follow": "player", "bounds": [0.0, 0.0, w * 32.0, d * 32.0]}
    hd2d: Doc = {"structures": [], "camera": camera, "sun": {"direction": list(SUN), "color": "#fff0d8", "intensity": 1.0},
                 "ambient": 0.45 if outdoor else 0.55,
                 "ground": {"texture": GRASS, "from": [0, 0], "to": [w * 32.0, d * 32.0]}}
    if not outdoor:
        hd2d["sky"] = "#120e0b"  # dark around the room, as the template's cottage
    settings = out.setdefault("settings", {})
    settings["hd2d"] = hd2d
    settings["world_width"], settings["world_height"] = w * 32.0, d * 32.0
    for entity in entities(out):  # the player starts in the middle (a 2D room's corner start: squeezed into the
        if is_player_payload(entity):  # picture by the edge)
            entity["x"], entity["y"] = w * 16.0, d * 16.0
    return _checked_structures(_checked(scene, out)), map_path, skeleton


def _expandable_size(scene: Doc) -> tuple[int, int]:
    """An HD-2D room's size in whole metres (= tiles), if its ground can be grown: flat (no sculpted heights, no
    paint), from the room's south-west corner, and its ground, map and world the same size. OpError says why not."""
    from engine.hd2d.settings import Hd2dSettingsError, parse_hd2d  # noqa: PLC0415

    settings = scene.get("settings") or {}
    hd2d = settings.get("hd2d")
    if not isinstance(hd2d, dict):
        raise OpError("This room isn't an HD-2D room; a 2D room's map is resized with Map: Resize....")
    if not isinstance(hd2d.get("ground"), dict):
        raise OpError("This room has no HD-2D ground to grow (its floor is all models).")
    try:
        ground = parse_hd2d({"ground": hd2d["ground"]}).ground
    except Hd2dSettingsError as err:
        raise OpError(f"This room's ground can't be read, so it isn't grown: {err}") from err
    if ground is None or ground.terrain is not None:
        raise OpError("This room's ground is sculpted or painted; only flat, unpainted ground can be grown for now.")
    if tuple(ground.lo) != (0.0, 0.0):
        raise OpError(f"This room's ground starts at {ground.lo[0]:g}, {ground.lo[1]:g} px, not at the room's "
                      "south-west corner, so it isn't grown.")
    w_px, d_px = ground.hi
    if w_px % TILE_SIZE or d_px % TILE_SIZE:
        raise OpError(f"This room's ground ({w_px / TILE_SIZE:g} x {d_px / TILE_SIZE:g} m) isn't whole metres, so it "
                      "isn't grown.")
    w, d = int(w_px // TILE_SIZE), int(d_px // TILE_SIZE)
    info = map_info(scene)
    if info is None or (info["width"], info["height"], info["tilewidth"], info["tileheight"]) != (w, d, TILE_SIZE, TILE_SIZE):
        size = "none" if info is None else f"{info['width']} x {info['height']} tiles"
        raise OpError(f"This room's map ({size}) doesn't match its ground ({w} x {d} m), so it isn't grown.")
    if (settings.get("world_width"), settings.get("world_height")) != (w_px, d_px):
        raise OpError(f"This room's world size ({settings.get('world_width')} x {settings.get('world_height')} px) "
                      f"doesn't match its ground ({w_px:g} x {d_px:g} px), so it isn't grown.")
    return w, d


def hd2d_room_size(scene: Doc) -> Doc:
    """``{width, depth}`` (m) of an HD-2D room's ground, and ``expandable`` with ``why`` not (``expand_hd2d_room``)."""
    try:
        w, d = _expandable_size(scene)
        return {"width": w, "depth": d, "expandable": True, "why": None}
    except OpError as err:
        hd2d = (scene.get("settings") or {}).get("hd2d") or {}
        ground = hd2d.get("ground") if isinstance(hd2d, dict) else None
        to = ground.get("to") if isinstance(ground, dict) else None
        size = (to[0] / TILE_SIZE, to[1] / TILE_SIZE) if (
            isinstance(to, list) and len(to) == 2 and all(isinstance(v, (int, float)) for v in to)) else (None, None)
        return {"width": size[0], "depth": size[1], "expandable": False, "why": str(err)}


def expand_hd2d_room(scene: Doc, width_m: Any, depth_m: Any) -> Doc:
    """Grow a flat HD-2D room to ``width_m`` x ``depth_m`` metres (each at least what it is, up to 256), east and
    north: its south-west corner, and so everything in it, stays where it is. Its ground, map (the new ground tiles
    the one tile along the edges it grows from; mixed edges are refused), world size and, where they were the room's
    edges, the camera's bounds grow together; bounds set otherwise are kept. Sculpted or painted ground, shrinking
    and mismatched room data are refused (OpError)."""
    old_w, old_d = _expandable_size(scene)
    size = []
    for name, value, now in (("width", width_m, old_w), ("depth", depth_m, old_d)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
                or float(value) != int(value) or not HD2D_SIZE_M[0] <= float(value) <= HD2D_SIZE_M[1]:
            raise OpError(f"The room's new {name} must be a whole number of metres, {HD2D_SIZE_M[0]:g} to "
                          f"{HD2D_SIZE_M[1]:g} (got {value!r}).")
        if int(value) < now:
            raise OpError(f"The room's {name} can only grow ({now} m now, {int(value)} m asked): shrinking isn't "
                          "supported.")
        size.append(int(value))
    w, d = size
    if (w, d) == (old_w, old_d):
        raise OpError(f"The room is already {w} x {d} m.")
    layer = next((lay for lay in scene["tilemap"]["tile_layers"] if lay.get("id") == GROUND), None)
    tile = 0
    if layer is not None:  # the new ground continues what is along the edges it grows from: one tile, or refused
        old = list(layer.get("tiles") or [])

        def at(row: int, col: int) -> int:
            i = row * old_w + col
            return int(old[i]) if i < len(old) else 0

        edge = ([at(row, old_w - 1) for row in range(old_d)] if w > old_w else []) \
            + ([at(0, col) for col in range(old_w)] if d > old_d else [])
        kinds = sorted(set(edge))
        if len(kinds) > 1:
            counts = ", ".join(f"tile {k}: {edge.count(k)}" for k in kinds)
            sides = " and ".join(s for s, grows in (("east", w > old_w), ("north", d > old_d)) if grows)
            both = " and " in sides
            raise OpError(f"The ground tiles along the room's {sides} edge{'s' if both else ''} aren't all one tile "
                          f"({counts}), so which tile the new ground should be can't be told; nothing was changed. Grow "
                          f"the room only {'one way' if both else 'the other way'}, or first make "
                          f"{'those edges' if both else 'that edge'} of its 2D map one ground tile.")
        tile = kinds[0]
    out = resize_map(scene, w, d)  # rows added at the top (north), columns at the right (east): nothing moves
    if layer is not None:
        shift = d - old_d
        for lay in out["tilemap"]["tile_layers"]:
            if lay.get("id") == GROUND:
                tiles = lay["tiles"]
                for row in range(d):
                    for col in range(w):
                        if row < shift or col >= old_w:  # only the new ground
                            tiles[row * w + col] = tile
    settings = out["settings"]
    hd2d = settings["hd2d"]
    hd2d["ground"]["to"] = [w * float(TILE_SIZE), d * float(TILE_SIZE)]
    camera = hd2d.get("camera")
    if isinstance(camera, dict) and camera.get("bounds") == [0.0, 0.0, old_w * float(TILE_SIZE), old_d * float(TILE_SIZE)]:
        camera["bounds"] = [0.0, 0.0, w * float(TILE_SIZE), d * float(TILE_SIZE)]  # the room's edges: grown with it
    settings["world_width"], settings["world_height"] = w * float(TILE_SIZE), d * float(TILE_SIZE)
    return _checked_structures(_checked(scene, out))
