"""T3c: ``engine.project_ops`` stays the one op namespace while its code moves into owner modules.

The op modules are ``engine.project_ops`` and every ``engine.project_ops_*`` module. These checks pin what callers
(``authoring``, Studio, tools, tests) rely on: every name they read still resolves on ``engine.project_ops``, as the
same object as where it is defined; the contract's shared objects exist once; and the op modules import one another
only in one direction, never ``engine.project_ops`` itself (that would put them in its import cycle)."""

from __future__ import annotations

import ast
import importlib
import inspect
import pkgutil
import re
from pathlib import Path
from types import ModuleType

import pytest

import engine
from engine import project_ops as ops

pytestmark = pytest.mark.fast

# The public names of engine.project_ops at T3c's base (b5fb4fc1, 218 names), plus the private names read from outside
# it: _UNSET (authoring.describe), _parsed_ground (authoring, Studio, tooling, tests) and _LOADER (a test).
SURFACE = """
AMBIENT_PRESETS ARRIVAL_OFFSET CAMERA_PRESETS CHARACTER_TAGS COLLIDER_SHAPES DERIVED_WHEN_UNSET DIRECTIONS
DOOR_SPRITE DOOR_STYLES DOOR_STYLE_AREA FLICKER_DEFAULTS GROUND GROUND_REACH_M HD2D_SIZE_M INDOOR_PITCH
LIGHT_COLOURS MAP_LAYERS MUSIC_MODES OVERHEAD OpError PLAYER_PREFAB PX_PER_M RAIN_STRENGTHS ROOM_PLAYER_FIELDS
SHADOW_QUALITY SHADOW_SOFTNESS STARTER_FLOOR STARTER_GRASS STARTER_WALL STROKE_DABS SUN_PRESETS TILESET_SOURCE
TILE_SIZE WALLS WEATHER_KINDS WEATHER_STRENGTHS add_behaviour add_choice add_light add_line add_map add_river
anchoring_ids anchoring_structure_ids animation_clips animation_fit animation_use_picture behaviour_catalog bloom_of
campfire_of carve_river_bed casts_shadow cell_at cell_center character_clips clear_scatter clear_scatter_in_rivers
clear_terrain_paint clip_position clip_spec coerce_field collider_of conversation counter_steps depth_of_field_of
dialogue_text door_settings door_style duplicate_light ensure_entity_ids entities entity_behaviours entity_ref
expand_hd2d_room expand_players fill_cells find_entity find_entity_or_none find_structure flag_names flag_uses
flatten_all_terrain flicker_name has_ground_shadow haze_of hd2d_camera_of hd2d_room_size hd2d_sun_of in_project
in_room indoor_weather is_point_list left_out_of_place legacy_player lights line_order link_rooms make_hd2d_room
map_file_paths map_info map_size_for map_skeleton map_tilesets move_entity new_room paint_terrain_stroke paint_tiles
paste_entity picture_rules place_blank place_prefab place_structure player_box player_definition player_differences
player_line_ids player_prefab_entry points_from_text points_text post_of rain_strength rect_cells remove_behaviour
remove_choice remove_entity remove_light remove_line remove_river remove_structure remove_trigger_zone remove_water
remove_waterfall rename_entity reset_animation resize_map retired_ids rgb rivers room_music scatter_context
scatter_obstructions scatter_report scatter_stroke scene_errors scoped_id scoped_ids sculpt_terrain
sculpt_terrain_stroke set_animation set_behaviour_param set_campfire set_choice set_clip set_collider
set_conversation set_depth_of_field set_dialogue_text set_door set_entity_fields set_hd2d_backdrop set_hd2d_bloom
set_hd2d_camera set_hd2d_haze set_hd2d_post set_hd2d_shadows set_hd2d_sun set_light set_line set_look set_motion
set_particles set_picture set_picture_rules set_rain set_river set_room_lighting set_room_music set_room_name_card
set_scatter set_shadows set_show_when set_solid set_sound_emitter set_start_room set_start_rules set_structure
set_terrain_edges set_terrain_paint set_trigger_zone set_water set_water_reflections set_waterfall set_weather
set_weather_exposure set_weather_sounds set_wet_ground set_wind settle_on_ground shared_player_ids show_when slug
sound_emitter_of split_players start_room structures terrain_anchoring thin_player tileset_document trigger_zone
unique_entity_id unique_river_id unique_structure_id water_of weather_of weather_sounds_of with_tileset world_rooms
zone_event
_UNSET _parsed_ground _LOADER
""".split()

# The contract's shared objects: one OpError (every ``except ops.OpError`` catches it), one "not given" sentinel
# (authoring.describe compares defaults with it by identity) and one set of id-scoping ContextVars (Studio sets them
# through ops.retired_ids / ops.in_room; every op reads them).
SHARED = ("OpError", "_UNSET", "_RETIRED", "_ROOM", "_PLAYERS")

# Which op modules each op module may import (T3c DESIGN §1). A new op module adds its row here.
ALLOWED = {
    "engine.project_ops_base": set(),
    "engine.project_ops_data": {"engine.project_ops_base"},
    "engine.project_ops_quests": {"engine.project_ops_base", "engine.project_ops_data"},
    "engine.project_ops_templates": {"engine.project_ops_base", "engine.project_ops_quests"},
    "engine.project_ops_environment": {"engine.project_ops_base"},
    "engine.project_ops_hd2d": {"engine.project_ops_base", "engine.project_ops_environment"},
}
_OP_MODULE = re.compile(r"engine\.project_ops(_\w+)?")


def _op_modules() -> list[ModuleType]:
    return [importlib.import_module(f"engine.{info.name}")
            for info in sorted(pkgutil.iter_modules(engine.__path__), key=lambda i: i.name)
            if info.name == "project_ops" or info.name.startswith("project_ops_")]


def _imported_op_modules(module: ModuleType) -> set[str]:
    """The op modules ``module`` imports anywhere in its source (module level or inside a function)."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(Path(str(module.__file__)).read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            source = ".".join(part for part in ("engine" if node.level else "", node.module or "") if part)
            found.add(source)
            found.update(f"{source}.{alias.name}" for alias in node.names)
    return {name for name in found if _OP_MODULE.fullmatch(name)} - {module.__name__}


def test_the_op_modules_include_project_ops() -> None:
    assert ops in _op_modules()


def test_every_name_callers_read_still_resolves_on_project_ops() -> None:
    assert len(SURFACE) == 221
    assert [name for name in SURFACE if not hasattr(ops, name)] == []


def test_every_op_modules_public_functions_are_project_ops_own_objects() -> None:
    missing = [f"{module.__name__}.{name}" for module in _op_modules() for name, func in vars(module).items()
               if not name.startswith("_") and inspect.isfunction(func) and func.__module__ == module.__name__
               and getattr(ops, name, None) is not func]
    assert missing == [], f"re-export these from engine.project_ops (`from ... import name as name`): {missing}"


@pytest.mark.parametrize("name", SHARED)
def test_the_contracts_shared_objects_are_defined_once(name: str) -> None:
    holders = {module.__name__: vars(module)[name] for module in _op_modules() if name in vars(module)}
    assert "engine.project_ops" in holders
    assert len({id(value) for value in holders.values()}) == 1, f"more than one {name}: {sorted(holders)}"


def test_no_op_module_imports_project_ops() -> None:
    offenders = [module.__name__ for module in _op_modules() if "engine.project_ops" in _imported_op_modules(module)]
    assert offenders == [], f"these import engine.project_ops (its cycle); import the owner module: {offenders}"


def test_op_modules_import_one_another_in_one_direction() -> None:
    for module in _op_modules():
        if module is ops:
            continue
        assert module.__name__ in ALLOWED, f"add {module.__name__}'s row to ALLOWED"
        extra = _imported_op_modules(module) - ALLOWED[module.__name__]
        assert not extra, f"{module.__name__} may not import {sorted(extra)}"
