"""Damage-on-contact behaviour for Mesh Engine."""

from __future__ import annotations

from typing import TYPE_CHECKING

import engine.optional_arcade as optional_arcade
from engine.hd2d.world import same_level
from engine.player_identity import targets_named

from .base import Behaviour, ParamDef
from .registry import register_behaviour

if TYPE_CHECKING:  # pragma: no cover - typing only
    from arcade import Sprite

    from engine.behaviour_window import BehaviourWindow


_NAME_DOC = (
    "Name of the sprite that should receive damage; "
    "\"player\" (any case, also the default) means whoever is the player, whatever it is named"
)


def touches(window: BehaviourWindow, entity: Sprite, other: Sprite) -> bool:
    """Whether ``entity`` (this hazard, or a Collectible) touches ``other``: their hit boxes meet, they are on one level
    of an HD-2D room (engine.hd2d.world.same_level), and the room's collision rules let the two meet."""
    if not optional_arcade.arcade.check_for_collision(entity, other):
        return False
    if not same_level(getattr(window, "hd2d_world", None), entity, other):
        return False
    return bool(window.should_collide(entity, other))


@register_behaviour(
    "DamageOnTouch",
    description="Emits a damage event when colliding with the target sprite.",
    config_fields=[
        {
            "name": "target_name",
            "description": _NAME_DOC,
            "type": "string",
            "default": "player",
        },
        {
            "name": "damage",
            "description": "Damage value applied on contact",
            "type": "float",
            "default": 1.0,
        },
        {
            "name": "cooldown",
            "description": "Seconds between damage ticks while in contact (0 = every frame)",
            "type": "float",
            "default": 0.0,
        },
        {
            "name": "once",
            "description": "If true, damage applies only on the first hit",
            "type": "bool",
            "default": False,
        },
        {
            "name": "destroy_on_hit",
            "description": "Remove the damaging sprite after contact",
            "type": "bool",
            "default": False,
        },
    ],
)
class DamageOnTouch(Behaviour):
    """Generic contact-damage behaviour."""

    VISIT_FIELDS = ("_already_triggered",)
    PARAM_DEFS = {
        "target_name": ParamDef(str, default="player", description=_NAME_DOC),
        "damage": ParamDef(float, default=1.0, description="Damage value applied on contact"),
        "cooldown": ParamDef(
            float,
            default=0.0,
            description="Seconds between damage ticks while in contact (0 = every frame)",
        ),
        "once": ParamDef(bool, default=False, description="If true, damage applies only on the first hit"),
        "destroy_on_hit": ParamDef(bool, default=False, description="Remove the damaging sprite after contact"),
    }

    def __init__(self, entity: "Sprite", window: BehaviourWindow, **config) -> None:
        super().__init__(entity, window, **config)

        self.target_name = self.config.get("target_name", "player")
        self.damage = float(self.config.get("damage", 1.0))
        self.cooldown = float(self.config.get("cooldown", 0.0))
        self.once = bool(self.config.get("once", False))
        self.destroy_on_hit = bool(self.config.get("destroy_on_hit", False))
        self._already_triggered: bool = False
        self._cooldown_remaining = 0.0

    def update(self, dt: float) -> None:  # noqa: D401 ARG002
        """Emit damage events when touching the configured target entity."""
        if self._cooldown_remaining > 0:
            self._cooldown_remaining = max(0.0, self._cooldown_remaining - dt)

        if self._already_triggered and self.once:
            return

        if not self.target_name:
            return

        # (the sprite of that exact name, and for "player" in any case also the player by the one-player rule)
        target = next((t for t in targets_named(self.window, self.target_name, exclude=self.entity)
                      if touches(self.window, self.entity, t)), None)
        if target is None:
            return

        if self._cooldown_remaining > 0:
            return

        # Health (when present) applies the damage and publishes damage_applied itself; otherwise event only.
        health = next((b for b in getattr(target, "mesh_behaviours_runtime", []) if hasattr(b, "apply_damage")), None)
        if health is None:
            self.window.on_damage(self.entity, target, self.damage)
        else:
            self.window.on_damage(self.entity, target, self.damage, emit=False)
            health.apply_damage(
                self.damage,
                source_entity=str(getattr(self.entity, "mesh_name", "") or "") or "DamageOnTouch",
                source_behaviour="DamageOnTouch",
            )
        self._cooldown_remaining = self.cooldown

        if self.once:
            self._already_triggered = True

        if self.destroy_on_hit:
            self.entity.remove_from_sprite_lists()
