"""Conditions that work while playing (#951, #653; owner decisions of 2026-12-26).

An object with ``require_flags`` / ``forbid_flags`` of its own, or of its template, or a "Show when" (its
ConditionalActivator), is in the room only while the flags allow. The room's loader leaves it out by the same rule
(``engine.scene_entity_gating``); here the rule is asked again when a flag it reads changes, once a frame after the
room's update. Gone means gone: no picture, wall, behaviour, light or
sound, as if the room had never had it. Nothing that reads the room's objects needs to know.

- Going is not dying: no ``died``, no drops, no quest step, and room memory doesn't note it as removed.
- It comes back as it went, in the same visit: the same sprite (what pointed at it still does), its place, its look, a
  wall or not, and the state its behaviours save. A behaviour that hides it or gives it another picture ("Show when",
  PictureByFlags, TimeOfDayGate) gives its own look back as it goes, and decides anew once it is back.
  One defeated or collected meanwhile stays away. Once the room is left, it is as authored again.
- One that is talking goes when its talk is over. A solid one that appears on the player is a wall once they step off it
  (anybody else it appears on walks out of it, as out of any wall they are in).
- Everything is decided by the flags as they were when the frame's look began; what a change sets off is seen the next frame.
- Once another room is asked for (a door, a load, New Game, a respawn), the flags may be another game's: nothing comes or
  goes in the old one any more.
- The player is always there (entity_passes_flag_gates). "Show when" is a condition like the others (owner decision of
  2026-12-28: a hidden object is gone, not just unseen); its ConditionalActivator stays for what a game makes itself.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from engine.events import MeshEvent
from engine.lighting.occluders import build_entity_occluders_from_scene_payload
from engine.logging_tools import get_logger
from engine.physics_model import entity_aabb
from engine.save_runtime import entity_state
from engine.scene_entity_gating import entity_passes_flag_gates, gate_flags, is_player_entity_payload
from engine.scene_runtime.transitions import change_coming

logger = get_logger(__name__)
ROOM_EVENT = "scene_loaded"
HOLD_FRAMES = 10  # at most this many frames an object stays for events it listens to before it goes
REASON = "condition"  # why a save holds the record of an object that isn't there (``saved_entities.unresolved``)


@dataclass(eq=False)
class _Gated:
    entity: dict[str, Any]  # as the room has it, its template filled in
    key: tuple[str, str]  # its id, or its name (``entity_state.identity``)
    sprite: Any = None  # (kept while it is gone)
    here: bool = False
    layer: str = "entities"
    record: dict[str, Any] | None = None  # how it was when it went, or in the save that was loaded
    over: bool = False  # defeated or collected in this visit, or it can't be made: not looked at again
    heard: bool = False  # its listeners on the event bus have had this visit's ``scene_loaded``
    told: bool = False  # ... and its behaviours' ``on_event``
    wall: bool = False  # it is a wall when it is there
    placed: bool = False  # just put there: does the player stand in it?
    held: int = 0  # frames it has stayed for an event it listens to (up to HOLD_FRAMES)


class LiveConditions:
    """A room's objects with a condition (``controller.live_conditions``; a room without any costs nothing)."""

    def __init__(self, controller: Any, entities: Iterable[Any], get_flag: Callable[[str, bool], bool] | None,
                 removed: Iterable[str] = ()) -> None:
        self.controller, self._get_flag = controller, get_flag
        gone, entities = set(removed), [e for e in entities if isinstance(e, dict)]
        self._times = Counter(map(_identity, entities))
        self._gated = {
            id(e): _Gated(e, _identity(e), layer=str(e.get("layer") or "entities"), wall=bool(e.get("solid"))) for e in entities
            if get_flag is not None and _flags_of(e)
            and (e.get("id") not in gone or e.get("respawn") is True)}
        self._names = sorted({name for g in self._gated.values() for name in _flags_of(g.entity)})
        self._seen = self._flags()
        self._again = False  # something has to wait (a talk, the player's place): look again next frame

    def made(self, entity: Any, sprite: Any) -> None:
        """The room, being built, made ``entity`` (None: it couldn't)."""
        g = self._gated.get(id(entity))
        if g is not None:
            g.sprite, g.here, g.over, g.heard, g.told = sprite, sprite is not None, sprite is None, True, True
            if g.here and g.wall:  # (a save made while the player stood in it: asked once they are placed)
                g.placed = self._again = True

    def settled(self) -> None:
        """The room is built: the shadows its file gives those that aren't there go too."""
        for g in self._gated.values():
            self._shadow(g)

    def refresh(self) -> None:
        """Let go and bring in what the flags say now (the game's tick, once a frame after the room's update)."""
        if not self._gated or change_coming(self.controller):
            return
        now = self._flags()
        if now == self._seen and not self._again:
            return
        self._seen, self._again = now, False
        values = dict(zip(self._names, now))
        going, coming = [], []
        for g in self._gated.values():
            if g.here and not g.sprite.sprite_lists:
                g.over = True  # (defeated, collected or taken away since)
            if g.over:
                continue
            wanted = entity_passes_flag_gates(g.entity, get_flag=lambda name, _default: values[name])
            if g.here and wanted:
                g.held = 0
            if g.here and not wanted:
                going.append(g)
            elif wanted and not g.here:
                coming.append(g)
            elif g.here and (g.placed or getattr(g.sprite, "mesh_wall_waits", False)):
                self._wall(g)
        for g in going:
            self._go(g)
        for g in coming:
            self._come(g)

    def keeps(self, entity: Any) -> bool:
        """Whether ``entity`` (as the room's file has it) is an object whose flags this keeps."""
        return id(entity) in self._gated and not is_player_entity_payload(entity)  # (it is never taken away)

    def away(self, sprite: Any) -> bool:
        """Whether ``sprite`` is one its condition keeps out now (not defeated: it may come back)."""
        return any(g.sprite is sprite and not g.here and not g.over for g in self._gated.values())

    # --- saves: the state of those that are gone travels with the records of objects a save couldn't place -----------

    def saved(self) -> list[dict[str, Any]]:
        """The records of those that are gone, for a save (of those with an id, or else a name, of their own: others
        can't be told)."""
        return [entity_state.unresolved_entry(g.record, REASON, str(self.controller.room_path or ""), "")
                for g in self._waiting().values() if g.record is not None and not g.over]

    def keys(self) -> frozenset[tuple[str, str]]:
        """Who isn't there now: a loaded save's record of one waits for it."""
        return frozenset(self._waiting())

    def take(self, entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Keep the records among ``entries`` that belong to those that are gone; the rest. Of two of one object the newer
        counts (the load's own say when they were seen; an older one was carried through a version without conditions)."""
        waiting, room = self._waiting(), str(self.controller.room_path or "")
        rest = []
        for entry in sorted(entries, key=lambda e: (e.get("reason") != REASON, not e.get("first_seen"))):
            g = waiting.get(entity_state.identity(entry["record"]))
            if (g is None or not entity_state.same_room(str(entry.get("scene_path") or ""), room)
                    or g.record is not None and entry.get("reason") != REASON):
                rest.append(entry)
            elif g.record is None:
                g.record = entry["record"]
        return rest

    # -----------------------------------------------------------------------------------------------------------------

    def _waiting(self) -> dict[tuple[str, str], _Gated]:
        return {g.key: g for g in self._gated.values() if g.key[1] and self._times[g.key] == 1 and not g.here}

    def _flags(self) -> tuple[bool, ...]:
        return tuple(bool(self._get_flag(name, False)) for name in self._names) if self._get_flag is not None else ()

    def _go(self, g: _Gated) -> None:
        sprite = g.sprite
        if any(getattr(b, "talking", False) is True for b in getattr(sprite, "mesh_behaviours_runtime", None) or ()):
            self._again = True
            return
        if g.held < HOLD_FRAMES and self._asked(sprite):  # (an event of its own is on its way: it comes in its turn, then this
            g.held += 1  # is asked again; an object that keeps sending itself events is let go after HOLD_FRAMES)
            self._again = True
            return
        g.held = 0
        state = entity_state.serialize_entity(sprite)
        g.record = state.to_dict() if state is not None else None
        g.layer = next((name for name, layer in self.controller.layers.items() if sprite in layer), g.layer)
        g.wall = sprite in self.controller.solid_sprites or getattr(sprite, "mesh_wall_waits", False) or _held_out(sprite)
        g.told = g.told and not self._start_waits()
        g.here = sprite.mesh_wall_waits = False
        self.controller._room_spawned_ids.discard(g.entity.get("id"))  # (gone, not removed: room_memory)
        ended = set(map(id, getattr(sprite, "mesh_behaviour_unsubscribes", None) or ()))
        sprite.remove_from_sprite_lists()  # (its behaviours end: light, sound, subscriptions)
        tracked = self.controller._scene_event_unsubscribes  # (it comes back with others: the room's list doesn't grow)
        tracked[:] = [unsubscribe for unsubscribe in tracked if id(unsubscribe) not in ended]
        self._shadow(g)
        self._changed()

    def _asked(self, sprite: Any) -> bool:
        """The queue holds an event one of its behaviours says it listens to (not the room's own start)."""
        queued = {e.type for e in self.controller.window._mesh_event_queue} - {ROOM_EVENT}
        for behaviour in getattr(sprite, "mesh_behaviours_runtime", None) or ():
            getter = getattr(behaviour, "subscribed_event_types", None)
            heard = getter() if callable(getter) else None
            if heard is None:  # (hears everything: only what it says it waits for counts, if it says)
                waits = getattr(behaviour, "waits_for_events", None)
                heard = waits() if callable(waits) else None
            if heard and queued & heard:
                return True
        return False

    def _come(self, g: _Gated) -> None:
        g.held = 0
        controller, bus = self.controller, self.controller.window.event_bus
        before = bus.listeners(ROOM_EVENT) if bus is not None else ()
        if g.sprite is None:
            g.sprite = controller.create_sprite(g.entity)
            if g.sprite is None:
                g.over = True
                return
            controller.entities.enqueue_spawn(g.sprite, layer_name=g.layer, is_solid=False)
            controller.entities.apply_pending_ops(controller, stage="condition")
        else:
            had = {getattr(b, "mesh_behaviour_index", None): b  # (None: one a game's own code put there; it isn't made anew)
                   for b in g.sprite.mesh_behaviours_runtime}
            controller.add_sprite_to_layer(g.sprite, g.layer)  # (its behaviours anew)
            for behaviour in g.sprite.mesh_behaviours_runtime:
                before_it = had.get(behaviour.mesh_behaviour_index)
                if type(before_it) is type(behaviour) and hasattr(behaviour, "take_over"):
                    self._take_over(g.sprite, behaviour, before_it)
        if g.record is not None:
            entity_state.apply_entity_state(g.sprite, entity_state.SavedEntityState.from_dict(g.record))
        g.here, g.record = True, None
        g.sprite.mesh_is_solid = bool(g.entity.get("solid", False))
        if g.wall and not _held_out(g.sprite):
            controller.solid_sprites.append(g.sprite)
        g.placed = g.wall
        if g.entity.get("id") in controller._room_file_ids:
            controller._room_spawned_ids.add(g.entity["id"])
        self._wall(g)
        self._shadow(g)
        self._changed()
        self._start(g, before)

    def _take_over(self, sprite: Any, behaviour: Any, before: Any) -> None:
        try:
            behaviour.take_over(before)
        except Exception as exc:  # noqa: BLE001  # REASON: one behaviour's mistake must not keep the next object away
            if self.controller.window.strict_mode:
                raise
            logger.error("[Mesh][Conditions] ERROR as %s on %s came back: %s: %s", type(behaviour).__name__,
                         getattr(sprite, "mesh_name", "<unnamed>"), type(exc).__name__, exc)

    def _shadow(self, g: _Gated) -> None:
        """What it casts in a 2D room's light (``occluder_poly``) is made from the room's file, not from the object."""
        lighting = self.controller.window.lighting
        casts = build_entity_occluders_from_scene_payload({"entities": [g.entity]})
        if casts and lighting is not None and not g.over:
            lighting.show_scene_occluders(casts, g.here)

    def _wall(self, g: _Gated) -> None:
        """Out of the walls while the player stands in it, one again once they step off. What another keeps out of them
        ("Show when", an opened door: ``mesh_wall_waits`` is theirs to clear) stays out."""
        sprite, solids = g.sprite, self.controller.solid_sprites
        on = self._on_player(sprite)
        if on and sprite in solids:
            solids.remove(sprite)
            sprite.mesh_wall_waits = True
        elif not on and getattr(sprite, "mesh_wall_waits", False):
            solids.append(sprite)
            sprite.mesh_wall_waits = False
        g.placed = False
        self._again = self._again or getattr(sprite, "mesh_wall_waits", False)

    def _on_player(self, sprite: Any) -> bool:
        player = self.controller._find_player_sprite()
        if player is None:
            return False
        a, b = entity_aabb(sprite), entity_aabb(player)
        return abs(a.x - b.x) * 2 < a.w + b.w and abs(a.y - b.y) * 2 < a.h + b.h

    def _start(self, g: _Gated, before: Iterable[Any]) -> None:
        """What its behaviours do as a room starts (``scene_loaded``), once a visit, for it alone: the room's others had it."""
        controller, bus = self.controller, self.controller.window.event_bus
        event = MeshEvent(ROOM_EVENT, {"scene": controller.room_path, "entered": controller.room_entered})
        if bus is not None and not g.heard:
            for listener in bus.listeners(ROOM_EVENT):
                if listener not in before:
                    bus.deliver(listener, event)
        if not g.told and not self._start_waits():
            controller._deliver_events_to_behaviours([event], [g.sprite])
        g.heard = g.told = True

    def _start_waits(self) -> bool:
        """The room's own ``scene_loaded`` is still to be delivered (to everything that is there then)."""
        return any(event.type == ROOM_EVENT for event in self.controller.window._mesh_event_queue)

    def _changed(self) -> None:
        self.controller.entities.invalidate("condition")
        self.controller._scene_index = None


def _identity(entity: dict[str, Any]) -> tuple[str, str]:
    name = entity.get("mesh_name") or entity.get("name") or entity.get("prefab_id")
    return entity_state.identity({"mesh_id": entity.get("id"), "entity_id": name})


def _held_out(sprite: Any) -> bool:
    """One of its behaviours keeps it out of the walls and will put it back ("Show when")."""
    return any(getattr(b, "holds_wall", False) is True for b in getattr(sprite, "mesh_behaviours_runtime", None) or ())


def _flags_of(entity: dict[str, Any]) -> list[str]:
    need, never = gate_flags(entity)
    return need + never
