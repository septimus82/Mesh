"""Projectile behaviour for Mesh Engine."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import engine.optional_arcade as optional_arcade
from engine.combat_constants import (
    EVENT_PROJECTILE_HIT,
    KEY_AMOUNT,
    KEY_SOURCE,
    KEY_TARGET,
)
from engine.event_emit import emit_gameplay_event
from engine.hd2d.world import same_level

from .base import Behaviour, ParamDef
from .registry import register_behaviour
from .utils import try_rumble

if TYPE_CHECKING:
    from arcade import Sprite

    from engine.behaviour_window import BehaviourWindow


@register_behaviour(
    "Projectile",
    description="Moves in a straight line and damages targets on impact.",
    config_fields=[
        {
            "name": "speed",
            "description": "Movement speed",
            "type": "float",
            "default": 300.0,
        },
        {
            "name": "damage",
            "description": "Damage to deal",
            "type": "float",
            "default": 1.0,
        },
        {
            "name": "target_tag",
            "description": "Tag of entities to damage",
            "type": "string",
            "default": "player",
        },
        {
            "name": "lifetime",
            "description": "Time in seconds before auto-destroy",
            "type": "float",
            "default": 2.0,
        },
        {
            "name": "direction",
            "description": "Direction in degrees (0 is right)",
            "type": "float",
            "default": 0.0,
        },
    ],
)
class Projectile(Behaviour):
    """Logic for a moving projectile."""

    PARAM_DEFS = {
        "speed": ParamDef(float, default=300.0, description="Movement speed"),
        "damage": ParamDef(float, default=1.0, description="Damage to deal"),
        "target_tag": ParamDef(str, default="player", description="Tag of entities to damage"),
        "lifetime": ParamDef(float, default=2.0, description="Time in seconds before auto-destroy"),
        "direction": ParamDef(float, default=0.0, description="Direction in degrees"),
    }

    def __init__(self, entity: "Sprite", window: BehaviourWindow, **config) -> None:
        super().__init__(entity, window, **config)
        self.speed = float(self.config.get("speed", 300.0))
        self.damage = float(self.config.get("damage", 1.0))
        self.target_tag = str(self.config.get("target_tag", "player"))
        self.lifetime = float(self.config.get("lifetime", 2.0))
        self.direction = float(self.config.get("direction", 0.0))

        rad = math.radians(self.direction)
        # The scene moves sprites by change_x/y once per frame (arcade's unit: pixels per 1/60 s), and
        # speed is pixels per second: unconverted, a 300 px/s shot jumped 300 px a frame, through anything.
        self.entity.change_x = math.cos(rad) * self.speed / 60.0  # (stays per 1/60 s, a script may steer by it: update makes up the difference)
        self.entity.change_y = math.sin(rad) * self.speed / 60.0
        self.entity.angle = self.direction

    def update(self, dt: float) -> None:
        # Move (Arcade sprites don't auto-move unless we use physics engine, but SceneController calls update_animation which might not move it)
        # We need to manually move it if we aren't using a physics engine for it.
        # SceneController.update calls update() on all sprites, which applies change_x/y.
        # So it should move automatically if SceneController does `sprite.update()`.
        # Let's verify SceneController.update.

        self.lifetime -= dt
        if self.lifetime <= 0:
            self.entity.remove_from_sprite_lists()
            return

        # Speed is per second whatever the frame rate: the scene moves the sprite by change_x/y once a frame, so the
        # rest of a slower frame is flown here in steps of about 1/60 s, each checked (a fast shot doesn't jump through
        # a thin wall or a player), and a shorter or longer last step is made up for (nothing at 60 a second).
        frames = dt * 60.0
        steps = max(1, math.ceil(frames - 0.25))  # (a real clock's hair over 1/60 s is no second step)
        share = frames / steps  # (1.0 at 60 a second)
        shot = self.entity
        reach = math.hypot(shot.change_x, shot.change_y) * (frames + 1.0) + shot.width + shot.height
        candidates = [c for c in self._candidates()  # (only what this frame's flight can touch: a slow frame stays cheap)
                      if max(abs(c.center_x - shot.center_x), abs(c.center_y - shot.center_y)) <= reach + c.width + c.height]
        if self._collides(candidates):
            return
        for _ in range(steps - 1):
            shot.center_x += shot.change_x * share
            shot.center_y += shot.change_y * share
            if self._collides(candidates):
                return
        shot.center_x += shot.change_x * (share - 1.0)
        shot.center_y += shot.change_y * (share - 1.0)

    def _candidates(self) -> list[Sprite]:
        """What the shot can hit: its targets and the walls (they stand still while it flies one frame)."""
        scene_controller = self.window.scene_controller
        if not scene_controller:
            return []

        # Find candidates
        candidates = []
        for sprite in scene_controller.all_sprites:
            if sprite == self.entity:
                continue
            if getattr(sprite, "mesh_tag", "") == self.target_tag:
                candidates.append(sprite)
            elif getattr(sprite, "mesh_tag", "") == "terrain":
                 candidates.append(sprite)

        return candidates

    def _collides(self, candidates: list[Sprite]) -> bool:
        """Checks what the shot touches now; True when it is gone (hit a wall, or hurt the target)."""

        # Sprite against sprite, not through a SpriteList made per update: each held GPU buffers that every candidate
        # kept (a sprite keeps the lists it joins), so they grew without end.
        check = optional_arcade.arcade.check_for_collision
        hits = [candidate for candidate in candidates if check(self.entity, candidate)]
        for hit in hits:
            tag = getattr(hit, "mesh_tag", "")

            if tag == "terrain":
                # Hit wall, destroy
                self.entity.remove_from_sprite_lists()
                return True

            if tag == self.target_tag:
                shooter = getattr(self.entity, "mesh_attacker", self.entity)  # (Shooter says who fired it)
                if not same_level(getattr(self.window, "hd2d_world", None), shooter, hit):
                    continue  # (an HD-2D room: on another floor than the shooter, engine.hd2d.world.same_level)
                self._apply_damage(hit)
                self.entity.remove_from_sprite_lists()
                return True
        return False

    def _apply_damage(self, target: Sprite) -> None:
        source_name = str(getattr(self.entity, "mesh_name", "") or "").strip() or "projectile"
        target_name = str(getattr(target, "mesh_name", "") or "").strip() or "<unnamed>"
        emit_gameplay_event(
            self.window,
            EVENT_PROJECTILE_HIT,
            {
                KEY_SOURCE: source_name,
                KEY_TARGET: target_name,
                KEY_AMOUNT: float(self.damage),
            },
            source_entity_id=str(getattr(self.entity, "mesh_id", "") or ""),
            source_behaviour="Projectile",
        )
        # Look for Health behaviour
        behaviours = getattr(target, "mesh_behaviours_runtime", [])
        for behaviour in behaviours:
            if hasattr(behaviour, "apply_damage"):
                behaviour.apply_damage(
                    self.damage,
                    source_entity=source_name,
                    source_behaviour="Projectile",
                )

                # Audio feedback
                if hasattr(self.window, "audio"):
                    self.window.audio.play_world_sfx(
                        "assets/sounds/hit.wav",
                        world_pos=(float(target.center_x), float(target.center_y)),
                        window=self.window,
                        base_volume=0.6,
                        profile="projectile",
                    )
                try_rumble(self.window, 0.7, 0.08)

                # Visual feedback
                if hasattr(self.window, "particle_manager"):
                    self.window.particle_manager.emit_hit_effect(target.center_x, target.center_y, anchor=target)
                break
