"""A setting of a behaviour either travels to every copy of a template or belongs to the place the object stands in
(``ops.PLACE_KEYS``, ``ops.PLACE_WHOLE``). Every setting of every built-in behaviour is sorted into one of the two: a behaviour
made later, or a setting added to one, fails ``test_every_setting_of_every_behaviour_is_sorted`` until it is listed here or in
the table, so it can't be forgotten (review r1, P1-4).
"""

from __future__ import annotations

import pytest

from engine import project_ops as ops

pytestmark = pytest.mark.fast

# Settings that travel (are copied to every copy): behaviour -> its settings, as a line of names.
TRAVELS: dict[str, str] = {
    "ActionListRunner": "listen_events event_filter run_once cooldown enabled",
    "Animator": (
        "animations animation_state animation_frame_rate enable_auto_state idle_clip walk_clip "
        "speed_threshold override_duration directional_mode facing_default"),
    "AutoAnimationByMovement": "idle walk speed_threshold prefer",
    "AutoAttack": (
        "target_tag reach engage_range leash_range approach_step follow swing_interval swing_windup damage "
        "heavy_damage heavy_cooldown heavy_windup heavy_key guard_key guard_share"),
    "BreedingShrineZone": "trigger_radius enabled cooldown_seconds bond_threshold max_eggs hatch_steps",
    "CameraFollow": (
        "lerp_factor follow_strength deadzone_px deadzone_w deadzone_h max_speed padding offset_x offset_y "
        "zoom zoom_speed min_zoom max_zoom"),
    "Campfire": "enabled size flame smoke smoke_amount sparks light light_radius logs offset_x offset_y offset_up",
    "ChaseTarget": (
        "target_tag acquire_radius_tiles leash_radius_tiles stop_range_tiles speed give_up_ticks "
        "cooldown_ticks los_required repath_min_ticks no_path_repath_ticks emit_chase_step enabled"),
    "CoinPickup": "value currency sound delay",
    "Collectible": "auto_remove",
    "Combat": "damage cooldown range hitbox_size target_tag attack_anim attack_sound",
    "ConditionalActivator": "refresh_rate",
    "CutsceneTrigger": "listen_event cutscene_id",
    "DamageOnTouch": "damage cooldown once destroy_on_hit",
    "Dialogue": "start_event event_field event_value auto_start once dialogue dialogue_lines dialogue_nodes",
    "DialogueRunner": "script start_node auto_advance dialogue_id enabled show_box",
    "DoorLock": "starts_locked open_sprite",
    "DropTable": "listen_event drops match_self seed coins currency scatter",
    "Effect": "frame_width frame_height frames start fps loop seconds",
    "EmitEventOnEvent": "listen_event payload_field payload_value emit_event emit_payload",
    "EncounterCleared": "enemy_tag clear_event",
    "EnemyAI": (
        "target_tag detect_radius lose_radius attack_radius speed attack_cooldown attack_anim_duration "
        "repath_interval use_patrol flee_below_health attack_event"),
    "EventLogger": "events",
    "FleeFromTarget": (
        "threat_tags detection_radius flee_distance safe_distance speed repath_interval_ticks max_flee_ticks "
        "cooldown_ticks enabled"),
    "FloorRoute": "speed wait",
    "FollowPath": "speed arrive_dist repath_interval repath_min_ticks no_path_repath_ticks diag",
    "FollowTarget": "follow_speed",
    "GrantExperience": "xp event target_tag",
    "Health": "max_hp hp invulnerable",
    "Hitbox": "damage target_tag duration width height",
    "IncrementCounterOnEvent": "event_type payload_field payload_value counter amount scope quest_id",
    "Interactable": (
        "interact_radius interact_key interact_event interact_label target_tags cooldown one_shot enabled "
        "require_line_of_sight"),
    "InventoryHolder": "items consume_on_transfer",
    "LightSource": (
        "radius color color_rgba mode offset_x offset_y enabled cookie_id cookie_scale cookie_rotation_deg "
        "cookie_offset_px flicker_enabled flicker_seed flicker_amount flicker_radius_px flicker_intensity "
        "flicker_speed flicker_preset flicker_strength flicker_brightness flicker_reach flicker_irregularity "
        "shafts_enabled shafts_length_px shafts_width_px shafts_rotation_deg shafts_alpha shafts_noise_speed "
        "shafts_noise_amount"),
    "ListenForEvent": "event_type payload_field payload_value forward_as message once",
    "MessageOnZoneEnter": "message",
    "MonsterEncounterZone": (
        "trigger_radius encounter_id enabled cooldown_seconds chance player_species_id player_level "
        "encounter_table companion_mode"),
    "OfferPerkChoice": "start_event interact text speaker pool once",
    "ParticleEmitter": (
        "mode count rate preset angle_deg spread_deg gravity wind glow seed emitter_id max_alive offset "
        "spawn_shape radius radius_min radius_max box_size line_from line_to line_len line_angle_deg life_min "
        "life_max alpha_curve scale_curve speed_min speed_max size color shape sprite rect frame frame_size "
        "frame_xy grid_cols frames frame_range frame_weights anim_frames anim_frame_range anim_fps anim_loop "
        "anim_phase additive scale0 scale1 alpha0 alpha1"),
    "PatrolChase": (
        "chase_speed acquire_radius_tiles leash_radius_tiles stop_range_tiles give_up_ticks cooldown_ticks "
        "target_tag los_required return_to_patrol resume_waypoint_mode"),
    "PatrolPath": "speed mode arrive_radius wait_time start_on_create enabled",
    "PatternAttacker": "target_tag aggro_range leash_range speed rest hurt_clip goes_round pack patterns",
    "PickupCollectible": "collector_tag remove_on_collect once item_id item_amount",
    "PictureByFlags": "pictures",
    "PlayerController": "speed",
    "Projectile": "speed damage target_tag lifetime direction",
    "QuestHook": "quest_id step_id listen_events counter_name target_count increment event_filter one_shot enabled",
    "QuestProgressOnEvent": "quest_id action stage_id event_type payload_field payload_value payload_equals once",
    "RangedAttackAI": "attack_range attack_cooldown projectile_speed",
    "RangedEnemyAI": "target_tag detect_radius attack_radius flee_radius speed",
    "RewardChest": "item_id gold",
    "SequencePlayer": (
        "auto_start start_event event_field event_value lock_player_input lock_owner once default_move_speed "
        "move_tolerance"),
    "SetGameStateOnEvent": "event_type inc_counters once message toast toast_seconds",
    "Shooter": "projectile_speed damage cooldown range target_tag shoot_sound",
    "SoundEmitter": "sound volume radius distance stereo loop enabled fade_in fade_out occlusion",
    "SurfaceFX": "enabled preset dust footprint_lifetime footprint_opacity wet_prints stride contact_frames",
    "SwitchInteract": "one_shot active_sprite",
    "TimeOfDayGate": "start_hour end_hour invert affect_visibility open_event close_event",
    "Timer": "duration repeat repeat_count timer_event auto_start timer_id enabled",
    "ToggleSceneLights": "listen_event mode",
    "ToggleSwitch": "allowed_tag label initial_state",
    "TriggerVolume": "volume_type width height target_tags on_enter_event on_exit_event one_shot enabled",
    "TriggerZone": "trigger_radius on_trigger play_once",
    "Vendor": (
        "shop_id currency_counter stock listen_event open_on buy_sound fail_sound buy_rate sell_rate "
        "sell_enabled sell_whitelist sell_blacklist restock"),
    "Wander": (
        "wander_radius min_wander_distance speed idle_time_min idle_time_max anchor_to_spawn "
        "max_path_attempts enabled"),
    "WaterSurface": (
        "preset width height colour opacity shape rotation seed shore shore_width deep_colour depth ripples "
        "waves reflection rain_ripples walkable passable wade_depth step_sound target_tags"),
}

# The object's own fields (``entity.schema.json``) that travel; the rest are ``NEVER`` (who and where it is, its links) or
# ``ROOM_FIELDS`` (what belongs to its place).
OWN_TRAVELS = (
    "alpha animation_blend animation_frame_rate animation_root_motion animation_state animations "
    "cast_shadow collision_poly components depth_z dialogue dialogue_lines door_style encounter_cost feet feet_up "
    "flip_x follow_speed occluder_poly on_trigger picture_hidden render_layer respawn rotation scale "
    "shadow_enabled solid sprite sprite_sheet tag tags tint trigger_radius type"
)


def _params() -> dict[str, dict[str, object]]:
    from engine import behaviours  # noqa: PLC0415
    from engine.behaviours import registry  # noqa: PLC0415

    behaviours.load_builtin_behaviours()
    return {b: dict(p) for b, p in registry.BEHAVIOUR_PARAM_DEFS.items()}


def test_every_setting_of_every_behaviour_is_sorted() -> None:
    unsorted, both, unreal = [], [], []
    for behaviour, params in _params().items():
        travels, place = set(TRAVELS.get(behaviour, "").split()), set(ops.PLACE_KEYS.get(behaviour, ()))
        for key in params:
            if behaviour in ops.PLACE_WHOLE:
                continue
            if key not in travels and key not in place:
                unsorted.append(f"{behaviour}.{key}")
            if key in travels and key in place:
                both.append(f"{behaviour}.{key}")
        unreal += [f"{behaviour}.{k}" for k in travels | place if k not in params and behaviour not in ops.PLACE_WHOLE]
    assert not unsorted, f"say for each whether it travels (TRAVELS here) or belongs to the place (PLACE_KEYS): {unsorted}"
    assert not both and not unreal, (both, unreal)
    assert set(TRAVELS) <= set(_params()) and set(ops.PLACE_KEYS) | ops.PLACE_WHOLE <= set(_params())


def test_places_stay_and_everything_else_travels() -> None:
    entity = {
        "scale": 2.0, "require_flags": ["door_open"], "follow_target": "Anna",
        "behaviours": ["Patrol", "SceneTransition", "NpcSchedule", "Health"],
        "behaviour_config": {
            "Patrol": {"patrol_points": [[1, 2], [3, 4]], "patrol_speed": 30}, "Health": {"max_hp": 12},
            "SceneTransition": {"target_scene": "moor", "spawn_id": "west"}, "NpcSchedule": {"schedules": [{"at": 1}]},
            "ToggleSceneLights": {"indices": [0, 2], "group": "g"}, "FleeFromTarget": {"threat_entity_id": "w1", "speed": 3},
            "DropTable": None},
    }
    travels, place = ops.settings_of(entity), ops.settings_of(entity, room_bound=True)
    assert set(travels) == {"scale", "+Patrol", "+Health", "Health.max_hp", "FleeFromTarget.speed"}
    assert set(place) == {"require_flags", "follow_target", "+SceneTransition", "+NpcSchedule", "Patrol.patrol_points",
                          "Patrol.patrol_speed", "SceneTransition.target_scene", "SceneTransition.spawn_id",
                          "NpcSchedule.schedules", "ToggleSceneLights.indices", "ToggleSceneLights.group",
                          "FleeFromTarget.threat_entity_id"}  # ("DropTable": None is no setting at all)
    words = ops.place_words(place)
    assert "walking route" in words and "whom it follows" in words and "where its door leads" in words
    assert len(words) == len(set(words))


def test_every_field_of_an_object_is_sorted() -> None:
    import json  # noqa: PLC0415
    from pathlib import Path  # noqa: PLC0415

    from engine import project_ops_templates as tpl  # noqa: PLC0415

    props = set(json.loads((Path(tpl.__file__).parent / "schemas" / "entity.schema.json").read_text(encoding="utf-8"))["properties"])
    sorted_ = set(OWN_TRAVELS.split()) | tpl.NEVER | tpl.ROOM_FIELDS | {"behaviours", "behaviour_config"}
    left = sorted(props - sorted_)
    assert not left, f"say whether each travels (OWN_TRAVELS), stays with the place (ROOM_FIELDS) or is never copied (NEVER): {left}"
    assert not (set(OWN_TRAVELS.split()) & (tpl.NEVER | tpl.ROOM_FIELDS)) and set(OWN_TRAVELS.split()) <= props
