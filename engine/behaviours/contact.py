"""The rule for behaviours that act on what they touch (Collectible, DamageOnTouch)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import engine.optional_arcade as optional_arcade
from engine.hd2d.world import same_level

if TYPE_CHECKING:  # pragma: no cover - typing only
    from engine.behaviour_window import BehaviourWindow


def touches(window: BehaviourWindow, entity: Any, other: Any) -> bool:
    """Whether ``entity`` (a hazard, a pickup) touches ``other``: their hit boxes meet, they are on one level of an HD-2D
    room (engine.hd2d.world.same_level), and the room's collision rules let the two meet."""
    if not optional_arcade.arcade.check_for_collision(entity, other):
        return False
    if not same_level(getattr(window, "hd2d_world", None), entity, other):
        return False
    return bool(window.should_collide(entity, other))
