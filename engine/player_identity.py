"""Who is the player: the engine's one rule (TD2-S5; B-01, C-10; owner decision D1).

- **Canonical:** ``player``, in any case, as an entity's ``tag`` or one of its ``tags`` (``player_tagged``).
- **Compatibility, kept explicitly:**
  - a Studio room's thin reference to the shared player, ``prefab_id: "player"``, in authored data only (at run
    time it has been resolved to the shared prefab, whose entity carries the tag);
  - a PlayerController with no player tag, lowest priority (a tagged player always wins).

Roles:
- (a) an authored player entity: ``is_player_payload(entity_dict)``; a room's player, in the finder's order:
  ``primary_player_payload(entities)``;
- (b) this window's player at run time: ``find_player_sprite`` (the scene finder) and ``is_player(sprite, controller)``;
- (c) a multiplayer peer's avatar is never (b). mesh_net marks one with the plain attribute ``REMOTE_AVATAR`` (it knows
  which avatar is its own), and the engine never imports mesh_net;
- (d) a server's character identity is mesh_net's own (its entity ids and character store), never a tag.
"""
from __future__ import annotations

from typing import Any, Iterable

PLAYER = "player"
PLAYER_PREFAB = "player"  # (project_ops.PLAYER_PREFAB: the shared player's prefab id)
CONTROLLER = "PlayerController"
REMOTE_AVATAR = "mesh_remote_avatar"  # True on a multiplayer peer's avatar (exactly True: a mock's attribute isn't)


def player_tagged(tag: Any, tags: Any = None) -> bool:
    """The canonical rule: ``player`` in any case (stripped) as ``tag`` or in ``tags``."""
    if isinstance(tag, str) and tag.strip().lower() == PLAYER:
        return True
    if isinstance(tags, (list, tuple)):
        for t in tags:
            if isinstance(t, str) and t.strip().lower() == PLAYER:
                return True
    return False


def _names_controller(behaviours: Any) -> bool:
    """Whether an authored behaviours list (names, or ``{"type": name}`` dicts) holds a PlayerController."""
    for b in behaviours if isinstance(behaviours, (list, tuple)) else ():
        name = b if isinstance(b, str) else (b.get("type") if isinstance(b, dict) else None)
        if isinstance(name, str) and name.strip() == CONTROLLER:
            return True
    return False


def is_player_payload(entity: Any) -> bool:
    """(a) Whether an authored entity (a room's object, as stored or as editors see it) is the player."""
    if not isinstance(entity, dict):
        return False
    return (player_tagged(entity.get("tag"), entity.get("tags")) or entity.get("prefab_id") == PLAYER_PREFAB
            or _names_controller(entity.get("behaviours")))


def primary_player_payload(entities: Iterable[Any]) -> dict[str, Any] | None:
    """(a) The player among a room's authored entities, in the runtime finder's order: the first tagged one (or the
    shared player's thin reference, which runs as the tagged shared player), else the first with a PlayerController."""
    entities = entities if isinstance(entities, (list, tuple)) else list(entities)
    for entity in entities:
        if isinstance(entity, dict) and (player_tagged(entity.get("tag"), entity.get("tags"))
                                         or entity.get("prefab_id") == PLAYER_PREFAB):
            return entity
    for entity in entities:
        if isinstance(entity, dict) and _names_controller(entity.get("behaviours")):
            return entity
    return None


def _controlled(sprite: Any, building: bool = False) -> bool:
    """A running PlayerController on ``sprite``; while it is being built, one it is about to get (its names)."""
    for behaviour in getattr(sprite, "mesh_behaviours_runtime", None) or ():
        if behaviour.__class__.__name__ == CONTROLLER:
            return True
    return building and _names_controller(getattr(sprite, "mesh_behaviours", None))


def _candidate(sprite: Any, building: bool = False) -> bool:
    """Tagged, or with a PlayerController (or, ``building``, about to get one), and not a peer's avatar. Every frame for
    every animated sprite (the Animator): inline, the cheap tests first."""
    if sprite is None:
        return False
    tag = getattr(sprite, "mesh_tag", None)
    tagged = isinstance(tag, str) and tag.strip().lower() == PLAYER
    if not tagged:
        for t in getattr(sprite, "mesh_tags", None) or ():
            if isinstance(t, str) and t.strip().lower() == PLAYER:
                tagged = True
                break
    if not (tagged or _controlled(sprite, building)):
        return False
    return getattr(sprite, REMOTE_AVATAR, False) is not True


def primary_player(sprites: Iterable[Any], building: Any = None) -> Any | None:
    """(b) The player among ``sprites``: the first tagged one, else the first with a PlayerController; never a
    peer's avatar. ``building``: a sprite whose behaviours are still being made (judged by their names too)."""
    sprites = sprites if isinstance(sprites, (list, tuple)) else list(sprites)
    for sprite in sprites:  # (every frame, from the HUD: every sprite of the room, tiles too; kept lean, inline)
        tag = getattr(sprite, "mesh_tag", None)
        found = isinstance(tag, str) and tag.strip().lower() == PLAYER
        if not found:
            for other in getattr(sprite, "mesh_tags", None) or ():
                if isinstance(other, str) and other.strip().lower() == PLAYER:
                    found = True
                    break
        if found and getattr(sprite, REMOTE_AVATAR, False) is not True:
            return sprite
    for sprite in sprites:
        if _controlled(sprite, sprite is building) and getattr(sprite, REMOTE_AVATAR, False) is not True:
            return sprite
    return None


def find_player_sprite(controller: Any) -> Any | None:
    """(b) The running room's player: ``primary_player`` over the controller's sprites."""
    return primary_player(list(getattr(controller, "all_sprites", None) or ()))


def could_be_player(sprite: Any) -> bool:
    """Whether ``is_player`` could say yes, by the sprite's own attributes alone (no lookup): a hot path (the Animator,
    every frame) asks this first, so only the player's own looks the player up."""
    return _candidate(sprite, building=True)


def is_player(sprite: Any, controller: Any) -> bool:
    """(b) Whether ``sprite`` is the player ``find_player_sprite`` finds (two tagged players: only that one).

    A sprite still being built (its behaviours are made inside ``_create_sprite``, before the room's sprites join
    ``all_sprites``) is judged as the finder will judge it once they join: among the sprites queued to spawn, then it.
    Only a candidate (tagged, or with a PlayerController) is looked up, so the others cost one attribute check."""
    if not _candidate(sprite, building=True):
        return False
    found = find_player_sprite(controller)
    if found is not None:
        return found is sprite
    store = getattr(controller, "entities", None)
    queued = [op.payload.get("sprite") for op in getattr(store, "_pending_ops", None) or ()
              if getattr(op, "kind", None) == "spawn" and isinstance(getattr(op, "payload", None), dict)]
    return primary_player([*queued, sprite], building=sprite) is sprite
