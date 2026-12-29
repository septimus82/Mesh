"""Who walks on the ground (and so gets a floor, and is waited for): by the behaviours they carry. Its own small module, so
the room's put-down (engine.hd2d.runtime) and the structures that move (engine.hd2d.movers) share it without importing each other."""

from __future__ import annotations

from typing import Any

# Who walks on the ground, and so gets a floor where something else than their own steps left them off any (the player:
# only where a cutscene or a loaded save did). Not a boat, a bird or a lamp: those keep the height they are given.
WALKERS = frozenset(("ChaseTarget", "EnemyAI", "FleeFromTarget", "FloorRoute", "FollowPath", "FollowTarget", "Patrol",
                     "PatrolChase", "PatrolPath", "PatternAttacker", "RangedEnemyAI", "Wander"))


# What lies on the ground and is picked up or opened: it has a floor, but it walks nowhere and is never in a gate's way.
PICKUPS = frozenset(("CoinPickup", "Collectible", "PickupCollectible", "RewardChest"))


# Who may only stand there and talk or trade, never having walked: a person all the same. Whoever adds a behaviour that gives a
# character a body to stand in the world (a new kind of villager, a guard post) must add its name here, or a gate shuts on it.
PEOPLE = frozenset(("Dialogue", "DialogueRunner", "NpcSchedule", "QuestGiver", "SequencePlayer", "Vendor"))


def walks(sprite: Any) -> bool:
    """Whether it can be in a gate's way: it carries a walking behaviour (a guard that has never taken a step does), or the
    room has stood it on a floor (a villager a sequence, a schedule or a game's code moved), and it is no pickup or chest."""
    names = getattr(sprite, "mesh_behaviours", None) or ()
    return PICKUPS.isdisjoint(names) and (not (WALKERS | PEOPLE).isdisjoint(names) or hasattr(sprite, "mesh_hd2d_floor"))
