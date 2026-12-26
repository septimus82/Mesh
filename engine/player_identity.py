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

from typing import TYPE_CHECKING, Any, Iterable

from engine.paths import on_project_changed

if TYPE_CHECKING:  # pragma: no cover - typing only
    from engine.behaviour_window import BehaviourWindow

PLAYER = "player"  # (6 letters: a stripped tag of another length is rejected before it is lowered, every frame)
PLAYER_PREFAB = "player"  # (project_ops.PLAYER_PREFAB: the shared player's prefab id)
CONTROLLER = "PlayerController"
REMOTE_AVATAR = "mesh_remote_avatar"  # True on a multiplayer peer's avatar (exactly True: a mock's attribute isn't)


def player_tagged(tag: Any, tags: Any = None) -> bool:
    """The canonical rule: ``player`` in any case (stripped) as ``tag`` or in ``tags``."""
    if isinstance(tag, str) and len(_w := tag.strip()) == 6 and _w.lower() == PLAYER:
        return True
    if isinstance(tags, (list, tuple)):
        for t in tags:
            if isinstance(t, str) and len(_w := t.strip()) == 6 and _w.lower() == PLAYER:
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


def _sprite_tagged(sprite: Any) -> bool:
    return player_tagged(getattr(sprite, "mesh_tag", None), getattr(sprite, "mesh_tags", None))


def _tagged_newcomer(sprite: Any) -> bool:
    """Tagged, and not ended (a despawned sprite's behaviours are): asked about while the finder passed it over, it
    isn't in the room yet but being built, and once it joins it outranks a player with only a PlayerController (D1)."""
    return _sprite_tagged(sprite) and getattr(sprite, "_mesh_behaviours_ended", False) is not True


def _candidate(sprite: Any, building: bool = False) -> bool:
    """Tagged, or with a PlayerController (or, ``building``, about to get one), and not a peer's avatar. Every frame for
    every animated sprite (the Animator): inline, the cheap tests first."""
    if sprite is None:
        return False
    tag = getattr(sprite, "mesh_tag", None)
    tagged = isinstance(tag, str) and len(_w := tag.strip()) == 6 and _w.lower() == PLAYER
    if not tagged:
        for t in getattr(sprite, "mesh_tags", None) or ():
            if isinstance(t, str) and len(_w := t.strip()) == 6 and _w.lower() == PLAYER:
                tagged = True
                break
    if not (tagged or _controlled(sprite, building)):
        return False
    return getattr(sprite, REMOTE_AVATAR, False) is not True


def primary_player(sprites: Iterable[Any], building: Any = None) -> Any | None:
    """(b) The player among ``sprites``: the first tagged one, else the first with a PlayerController; never a
    peer's avatar. ``building``: a sprite whose behaviours are still being made (judged by their names too)."""
    sprites = sprites if isinstance(sprites, (list, tuple)) else list(sprites)
    for sprite in sprites:  # (once a frame, every sprite of the room, tiles too: lean and inline, the tag test first)
        tag = getattr(sprite, "mesh_tag", None)
        found = isinstance(tag, str) and len(_w := tag.strip()) == 6 and _w.lower() == PLAYER
        if not found:
            for other in getattr(sprite, "mesh_tags", None) or ():
                if isinstance(other, str) and len(_w := other.strip()) == 6 and _w.lower() == PLAYER:
                    found = True
                    break
        if found and getattr(sprite, REMOTE_AVATAR, False) is not True:
            return sprite
    for sprite in sprites:
        if _controlled(sprite, sprite is building) and getattr(sprite, REMOTE_AVATAR, False) is not True:
            return sprite
    return None


def targets_named(window: BehaviourWindow, name: str | None, exclude: Any = None) -> list[Any]:
    """The sprites a behaviour's ``target_name``/``collect_by_name`` setting stands for: the one whose name is exactly
    ``name`` (as always: a scan of the room's sprites when there is none), and, when ``name`` is "player" in any case
    (also the default), the player by the one-player rule (D1), which a new project's "Player" is not by name. The player
    comes from the finder's memo, once a tick. ``exclude`` (the behaviour's own sprite) is never found as the player by
    that rule, so a hazard or pickup that sits on the player doesn't act on itself; an exact name still finds it, as before."""
    exact = window.find_sprite_by_name(name)
    found = [exact] if exact else []
    if isinstance(name, str) and name.casefold() == PLAYER:
        player = find_player_sprite(window.scene_controller)
        if player is not None and player is not exact and player is not exclude:
            found.append(player)
    return found


_changes = 0  # spawns, despawns and tag changes so far (``sprites_changed``): with the scene's tick, the memo's key


@on_project_changed  # (another project's rooms: the memo no longer holds either; #719)
def sprites_changed() -> None:
    """A sprite joined or left a room's layers, or its tags changed: the finder's memo no longer holds. Called where
    the engine makes those changes (the scene's layers and entity store, an entity sprite's removal, a save's tags)."""
    global _changes
    _changes += 1


def find_player_sprite(controller: Any) -> Any | None:
    """(b) The running room's player: ``primary_player`` over the controller's sprites.

    Walked once per tick (``controller.mesh_tick``, advanced by the window's every frame, paused or not, and by the
    scene's update) and kept until the tick moves on or the sprites change (``sprites_changed``: every behaviour build,
    every entity's ending, a layer cleared or appended to directly): the HUD, every Animator and the camera share one
    walk a frame. A controller that is never updated has no tick and is walked on every call."""
    tick = getattr(controller, "mesh_tick", None)
    if tick is not None:
        memo = getattr(controller, "mesh_player_memo", None)
        if memo is not None and memo[0] == tick and memo[1] == _changes:
            return memo[2]
    found = primary_player(getattr(controller, "all_sprites", None) or ())  # (a generator is listed there)
    if tick is not None:
        controller.mesh_player_memo = (tick, _changes, found, found is not None and _sprite_tagged(found))
    return found


def is_player(sprite: Any, controller: Any) -> bool:
    """(b) Whether ``sprite`` is the player ``find_player_sprite`` finds (two tagged players: only that one).

    A sprite still being built (its behaviours are made inside ``_create_sprite``, before the room's sprites join
    ``all_sprites``) is judged as the finder will judge it once they join: among the sprites queued to spawn, then it.
    Every frame for every animated sprite (the Animator): a ticked controller answers from the finder's memo; an
    unticked one is walked only for a candidate (tagged, or with a PlayerController)."""
    memo = getattr(controller, "mesh_player_memo", None)
    if memo is not None and memo[1] == _changes and memo[2] is not None and memo[0] == controller.mesh_tick:
        if memo[2] is sprite or memo[3] or not _tagged_newcomer(sprite):  # (memo[3]: the found player is tagged)
            return memo[2] is sprite  # (the finder's answer this tick: find_player_sprite, inline)
    if getattr(controller, "mesh_tick", None) is None and not _candidate(sprite, building=True):
        return False
    found = find_player_sprite(controller)
    if found is not None and (found is sprite or not _tagged_newcomer(sprite) or _sprite_tagged(found)):
        return found is sprite
    # (no player found; or a tagged newcomer while the one found has only a PlayerController: TD2-S5c, S5-3)
    if not _candidate(sprite, building=True):
        return False
    ops = getattr(getattr(controller, "entities", None), "_pending_ops", None)
    if not ops:  # (no player in the room and none queued: this candidate is the one; nothing allocated, every frame)
        return True
    queued = [op.payload.get("sprite") for op in ops
              if getattr(op, "kind", None) == "spawn" and isinstance(getattr(op, "payload", None), dict)]
    return primary_player([*queued, sprite], building=sprite) is sprite
