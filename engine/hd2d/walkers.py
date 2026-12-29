"""Who walks on the ground (and so gets a floor, and is waited for): by the behaviours they carry. Its own small module, so
the room's put-down (engine.hd2d.runtime) and the structures that move (engine.hd2d.movers) share it without importing each other."""

from __future__ import annotations

from typing import Any

# Who walks on the ground, and so gets a floor where something else than their own steps left them off any (the player:
# only where a cutscene or a loaded save did). Not a boat, a bird or a lamp: those keep the height they are given.
WALKERS = frozenset(("ChaseTarget", "EnemyAI", "FleeFromTarget", "FloorRoute", "FollowPath", "FollowTarget", "Patrol",
                     "PatrolChase", "PatrolPath", "PatternAttacker", "RangedEnemyAI", "Wander"))


def walks(sprite: Any) -> bool:
    """Whether it carries a walking behaviour (a guard that has never taken a step does; a coin, a chest or a drop does not)."""
    return not WALKERS.isdisjoint(getattr(sprite, "mesh_behaviours", None) or ())
