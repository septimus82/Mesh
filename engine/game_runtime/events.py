from typing import Any

from engine.events import MeshEvent
from engine.game_runtime import defeat
from engine.ui import (
    begin_boss_gold_reward_tracking,
    maybe_enqueue_boss_defeat_toast,
    maybe_enqueue_miniboss_defeat_toast,
    maybe_finish_boss_gold_reward_toast,
)


def _is_player(window: Any, actor: Any) -> bool:
    """The room's player as the game finds it (still in the room: Health removes the sprite after "died"), or a
    sprite tagged exactly ``player`` (as before; windows without a finder)."""
    finder = getattr(getattr(window, "scene_controller", None), "_find_player_sprite", None)
    if actor is not None and callable(finder) and actor is finder():
        return True
    return getattr(actor, "mesh_tag", "") == "player"


def on_entity_died(window: Any, event: MeshEvent) -> None:
    actor = event.payload.get("actor")
    name = event.payload.get("name", "<unknown>")

    scene_id = getattr(getattr(window, "scene_controller", None), "current_scene_path", None)

    if actor is not None:
        begin_boss_gold_reward_tracking(window, actor, scene_id)

    if actor is not None:
        maybe_enqueue_boss_defeat_toast(
            window,
            actor,
            scene_id,
            seconds=3.0,
        )
        maybe_enqueue_miniboss_defeat_toast(
            window,
            actor,
            scene_id,
            seconds=3.0,
        )

    # Spawn death particles
    if actor:
        window.particle_manager.emit_death_effect(actor.center_x, actor.center_y, anchor=actor)

    window.console_log(f"Entity '{name}' died!")

    # Check if player
    if _is_player(window, actor):
        window.console_log("PLAYER DIED!")
        if defeat.player_defeated(window):
            return  # (config defeat_mode "respawn": back in a room, no game-over screen)
        defeat.show_game_over(window)

def on_any_event_boss_reward_clarity(window: Any, event: MeshEvent) -> None:
    if event.type != "died":
        return
    actor = event.payload.get("actor")
    if actor is None:
        return
    scene_id = getattr(getattr(window, "scene_controller", None), "current_scene_path", None)
    maybe_finish_boss_gold_reward_toast(window, actor, scene_id, seconds=3.0)

def on_damage_event(window: Any, event: MeshEvent) -> None:
    # The payload carries the target's name (a string), not a sprite: resolve it, skip if it is gone.
    target = window.scene_controller.find_sprite_by_name(event.payload.get("target"))
    if target is not None:
        window.particle_manager.emit_hit_effect(target.center_x, target.center_y, anchor=target)

def on_collectible_event(window: Any, event: MeshEvent) -> None:
    # The payload carries the pick-up position (the sprite may already be removed), not a sprite.
    position = event.payload.get("position")
    if position:
        # Drawn from where the collector stands (an HD-2D room's floor): it is on the item it picked up.
        collector = window.scene_controller.find_sprite_by_name(event.payload.get("collector"))
        window.particle_manager.emit_collect_effect(position[0], position[1], anchor=collector)

def on_level_up(window: Any, event: MeshEvent) -> None:
    payload = event.payload or {}
    level = payload.get("level")
    console_log = getattr(window, "console_log", None)
    if callable(console_log):
        console_log(f"[XP] Level up! Reached level {level}")

def on_any_event(window: Any, event: MeshEvent) -> None:
    """Buffer all events for the main loop to consume."""
    window._mesh_event_queue.append(event)
    # Keep a simple list of recent event types for debug if needed,
    # though we now use the bus history.
    window.last_events.append(event.type)
    if len(window.last_events) > 10:
        window.last_events.pop(0)
