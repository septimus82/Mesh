"""Collectible behaviour for Mesh Engine."""

from __future__ import annotations

from typing import TYPE_CHECKING

from engine.player_identity import targets_named

from .base import Behaviour, ParamDef
from .registry import register_behaviour

if TYPE_CHECKING:  # pragma: no cover - typing only
    from arcade import Sprite

    from engine.behaviour_window import BehaviourWindow
import engine.optional_arcade as optional_arcade
from engine.hd2d.world import same_level


@register_behaviour(
    "Collectible",
    description="Automatically collects when a named entity overlaps the sprite.",
    config_fields=[
        {
            "name": "collect_by_name",
            "description": "Name of the sprite allowed to pick this up; \"player\" (any case, also the default) means whoever is the player, whatever it is named",
            "type": "string",
            "default": "player",
        },
        {
            "name": "auto_remove",
            "description": "Whether to remove the sprite after collection",
            "type": "bool",
            "default": True,
        },
    ],
)
class Collectible(Behaviour):
    """Generic collectible behaviour."""

    PARAM_DEFS = {
        "collect_by_name": ParamDef(str, default="player", description="Name of the sprite allowed to pick this up; \"player\" (any case, also the default) means whoever is the player, whatever it is named"),
        "auto_remove": ParamDef(bool, default=True, description="Whether to remove the sprite after collection"),
    }

    def __init__(self, entity: "Sprite", window: BehaviourWindow, **config) -> None:
        super().__init__(entity, window, **config)
        self.collect_by_name = self.config.get("collect_by_name", "player")
        self.auto_remove = bool(self.config.get("auto_remove", True))

    def _touches(self, collector: "Sprite") -> bool:
        if not optional_arcade.arcade.check_for_collision(self.entity, collector):
            return False
        if not same_level(getattr(self.window, "hd2d_world", None), self.entity, collector):
            return False  # an HD-2D room: on another floor (engine.hd2d.world.same_level)
        return bool(self.window.should_collide(self.entity, collector))

    def update(self, dt: float) -> None:  # noqa: D401 ARG002
        """Check if the configured collector overlaps this entity."""
        if not self.collect_by_name:
            return

        # (the sprite of that exact name, and for "player" in any case also the player by the one-player rule)
        collector = next((c for c in targets_named(self.window, self.collect_by_name, exclude=self.entity) if self._touches(c)), None)
        if collector is None:
            return

        self.window.on_collectible_picked(self.entity, collector)

        if self.auto_remove:
            self.entity.remove_from_sprite_lists()
