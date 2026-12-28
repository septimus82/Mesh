"""Shared constants for Mesh Engine."""

from engine.combat_constants import EVENT_DAMAGE_APPLIED_ALIAS

# Event Names
EVENT_COLLECTED = "collected"
EVENT_COLLECTIBLE_PICKED = "collectible_picked"
EVENT_DAMAGE_APPLIED = EVENT_DAMAGE_APPLIED_ALIAS
EVENT_LEVEL_UP = "level_up"
EVENT_ENTERED_ZONE = "entered_zone"
EVENT_ANIMATION_EVENT = "animation_event"
EVENT_QUEST_LOG_OPENED = "quest_log_opened"
EVENT_QUEST_LOG_CLOSED = "quest_log_closed"
EVENT_INVENTORY_OVERLAY_OPENED = "inventory_overlay_opened"
EVENT_INVENTORY_OVERLAY_CLOSED = "inventory_overlay_closed"

# Every event the engine sends by itself, also those a behaviour sends unless its author names another. A project may use
# them without listing them in assets/data/events.json (tests/test_engine_events.py compares this with the engine's
# code). Not those a behaviour only waits for, such as open_shop: a game has to send, and so list, them itself.
ENGINE_EVENTS: frozenset[str] = frozenset({
    # fights
    "auto_attack_cancelled", "auto_attack_engaged", "auto_attack_hit", "auto_attack_miss", "auto_attack_step",
    "auto_attack_swing", "combat_attack", "combat_damage", "combat_death", "combat_hit", "combat_miss",
    "damage_applied", "died", "encounter_cleared", "enemy_attack", "enemy_attack_commit", "enemy_attack_done",
    "enemy_attack_blocked", "enemy_attack_impact", "enemy_attack_recovery", "enemy_attack_windup", "enemy_disengaged",
    "enemy_engaged", "enemy_hurt", "guard_ended", "guard_started", "level_up", "monster_battle_capture_attempt", "monster_battle_ended",
    "player_defeated", "player_respawned", "projectile_fired", "projectile_hit",
    # things picked up, opened and used
    "collect", "collected", "collectible_picked", "door_unlocked", "inventory_overlay_closed",
    "inventory_overlay_opened", "on_interact", "reward_collected", "switch_toggled",
    # conversations, quests and cutscenes
    "cutscene_completed", "cutscene_run_actions", "cutscene_start_dialogue", "cutscene_started",
    "cutscene_stopped", "dialogue_choice", "dialogue_choice_cursor", "dialogue_completed", "dialogue_finished",
    "dialogue_line", "dialogue_node", "dialogue_started", "quest_completed", "quest_log_closed", "quest_log_opened",
    "quest_progress", "quest_stage_completed", "quest_stage_started", "quest_step_completed",
    # moving about, rooms, zones and timers
    "action_list_completed", "action_list_started", "animation_event", "chase_step", "entered_zone", "flee_completed",
    "flee_failed", "flee_started", "on_enter", "on_exit", "on_timer", "patrol_completed", "patrol_started",
    "reached_waypoint", "scene_loaded", "scene_transition", "stranded", "target_acquired", "target_lost",
    "wander_point_reached", "wander_started", "wander_stopped", "water_step",
})

# Common Keys
KEY_ANIMATION_STATE = "animation_state"
KEY_MOVEMENT_STATE = "movement_state"
KEY_INVENTORY = "inventory"
KEY_QUESTS = "quests"
KEY_NEXT_SPAWN_POINT = "next_spawn_point"

# Configuration
DEBUG_STRICT_EXCEPTIONS = False
