"""A campfire (Milestone 23B): the object is a fire in an HD-2D room (``engine.fire``).

It registers its fire with the room as it is made; the HD-2D renderer draws its logs and flames, its embers, sparks
and smoke, and lights the ground, trees and walls round it with a flickering warm light. Off (``enabled`` false):
only the cold logs. A 2D room draws none of it."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from engine import fire as fire_mod

from .base import Behaviour, ParamDef
from .registry import register_behaviour

if TYPE_CHECKING:
    from engine.behaviour_window import BehaviourWindow


@register_behaviour(
    "Campfire",
    description="A campfire in an HD-2D room: flames, embers, smoke and a warm light (Studio: the Campfire object).",
    config_fields=[
        {"name": "enabled", "description": "Burning (off: cold logs)", "type": "bool", "default": True},
        {"name": "size", "description": "The flames' size (0.5-1.5)", "type": "float", "default": 1.0},
        {"name": "flame", "description": "Logs and flames drawn (off: embers, smoke and light only)", "type": "bool", "default": True},
        {"name": "smoke", "description": "Smoke rises from it", "type": "bool", "default": True},
        {"name": "smoke_amount", "description": "How much smoke (0-4: 1 is a campfire's wisp, 3 a cottage chimney's column)", "type": "float", "default": 1.0},
        {"name": "light", "description": "Its light's strength (0-3)", "type": "float", "default": 1.0},
        {"name": "light_radius", "description": "How far its light reaches (px, 32-1280)", "type": "float", "default": 192.0},
        {"name": "logs", "description": "Logs drawn (off: a fire in a brazier's bowl)", "type": "bool", "default": True},
        {"name": "sparks", "description": "Embers and sparks rise (off: smoke only, a chimney)", "type": "bool", "default": True},
        {"name": "offset_x", "description": "Its light, sparks and smoke start this far along x (m, -50 to 50)", "type": "float", "default": 0.0},
        {"name": "offset_y", "description": "... and this far along y (m, -50 to 50)", "type": "float", "default": 0.0},
        {"name": "offset_up", "description": "... and this high above it (m, -10 to 100: a chimney's top)", "type": "float", "default": 0.0},
    ],
)
class Campfire(Behaviour):
    PARAM_DEFS = {  # what engine.fire.parse_fire reads (checked there; Studio and AI: project_ops.set_campfire)
        "enabled": ParamDef(bool, default=True, description="Burning (off: cold logs)"),
        "size": ParamDef(float, default=1.0, description="The flames' size (0.5-1.5)"),
        "flame": ParamDef(bool, default=True, description="Logs and flames drawn (off: embers, smoke and light only)"),
        "smoke": ParamDef(bool, default=True, description="Smoke rises from it"),
        "smoke_amount": ParamDef(float, default=1.0, description="How much smoke (0-4: 1 is a campfire's wisp, 3 a cottage chimney's column)"),
        "light": ParamDef(float, default=1.0, description="Its light's strength (0-3)"),
        "light_radius": ParamDef(float, default=192.0, description="How far its light reaches (px, 32-1280)"),
        "logs": ParamDef(bool, default=True, description="Logs drawn (off: a fire in a brazier's bowl)"),
        "sparks": ParamDef(bool, default=True, description="Embers and sparks rise (off: smoke only, a chimney)"),
        "offset_x": ParamDef(float, default=0.0, description="Its light, sparks and smoke start this far along x (m, -50 to 50)"),
        "offset_y": ParamDef(float, default=0.0, description="... and this far along y (m, -50 to 50)"),
        "offset_up": ParamDef(float, default=0.0, description="... and this high above it (m, -10 to 100: a chimney's top)"),
    }

    def __init__(self, entity: Any, window: BehaviourWindow, **config: Any) -> None:
        settings = {k: v for k, v in config.items() if k in self.PARAM_DEFS}
        super().__init__(entity, window, **settings)
        if not getattr(entity, "mesh_entity_data", {}).get("sprite"):
            entity.mesh_drawn = False  # the fire is its picture
        from engine.logging_tools import get_logger  # noqa: PLC0415

        name, clamped = getattr(entity, "mesh_name", "Campfire"), list[str]()
        try:
            self.fire = fire_mod.parse_fire(settings, clamped)
        except fire_mod.FireError as exc:
            get_logger(__name__).error("[Mesh][Fire] %s: fire off: %s", name, exc)
            return
        if clamped:
            get_logger(__name__).warning("[Mesh][Fire] %s: %s", name, "; ".join(clamped))
        fire_mod.register(window, entity, self.fire)

    def on_destroy(self) -> None:
        fire_mod.unregister(self.window, self.entity)
