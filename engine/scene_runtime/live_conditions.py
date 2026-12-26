"""Conditions that work while playing (#951, #653; owner decisions of 2026-12-26).

An object with ``require_flags`` / ``forbid_flags`` of its own, or of its template, is in the room only while the flags
allow. The room's loader leaves it out by the same rule (``engine.scene_entity_gating``); here the rule is asked again when
a flag it reads changes, once a frame after the room's update. Gone means gone: no picture, wall, behaviour, light or
sound, as if the room had never had it. Nothing that reads the room's objects needs to know.

- Going is not dying: no ``died``, no drops, no quest step, and room memory doesn't note it as removed.
- It comes back as it went, in the same visit: the same sprite (what pointed at it still does), its place and the state its
  behaviours save. One defeated or collected meanwhile stays away. Once the room is left, it is as authored again.
- One that is talking goes when its talk is over. A solid one that appears on the player is a wall once they step off it
  (anybody else it appears on walks out of it, as out of any wall they are in).
- Everything is decided by the flags as they were when the frame's look began; what a change sets off is seen the next frame.
- The player is always there (entity_passes_flag_gates). "Show when" (ConditionalActivator) is another thing: it hides an object that stays.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from engine.events import MeshEvent
from engine.lighting.occluders import build_entity_occluders_from_scene_payload
from engine.physics_model import entity_aabb
from engine.save_runtime import entity_state
from engine.scene_entity_gating import _normalize_flag_list, entity_passes_flag_gates

ROOM_EVENT = "scene_loaded"
REASON = "condition"  # why a save holds the record of an object that isn't there (``saved_entities.unresolved``)


@dataclass(eq=False)
class _Gated:
    entity: dict[str, Any]  # as the room has it, its template filled in
    sprite: Any = None  # (kept while it is gone)
    here: bool = False
    layer: str = "entities"
    record: dict[str, Any] | None = None  # how it was when it went, or in the save that was loaded
    over: bool = False  # defeated or collected in this visit, or it can't be made: not looked at again
    started: bool = False  # it has had this visit's ``scene_loaded``
    wall_waits: bool = False  # solid, but the player stands in it


class LiveConditions:
    """A room's objects with a condition (``controller.live_conditions``; a room without any costs nothing)."""

    def __init__(self, controller: Any, entities: Iterable[Any], get_flag: Callable[[str, bool], bool] | None,
                 removed: Iterable[str] = ()) -> None:
        self.controller, self._get_flag = controller, get_flag
        gone = set(removed)
        self._gated = {
            id(e): _Gated(e, layer=str(e.get("layer") or "entities")) for e in entities
            if get_flag is not None and isinstance(e, dict) and _flags_of(e)
            and (e.get("id") not in gone or e.get("respawn") is True)}
        self._names = sorted({name for g in self._gated.values() for name in _flags_of(g.entity)})
        self._seen = self._flags()
        self._again = False  # something has to wait (a talk, the player's place): look again next frame

    def made(self, entity: Any, sprite: Any) -> None:
        """The room, being built, made ``entity`` (None: it couldn't)."""
        g = self._gated.get(id(entity))
        if g is not None:
            g.sprite, g.here, g.over, g.started = sprite, sprite is not None, sprite is None, True
            if g.here and g.entity.get("solid"):  # (a save made while the player stood in it: asked once they are placed)
                g.wall_waits = self._again = True

    def settled(self) -> None:
        """The room is built: the shadows its file gives those that aren't there go too."""
        for g in self._gated.values():
            self._shadow(g)

    def refresh(self) -> None:
        """Let go and bring in what the flags say now (the game's tick, once a frame after the room's update)."""
        if not self._gated:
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
            if g.here and not wanted:
                going.append(g)
            elif wanted and not g.here:
                coming.append(g)
            elif g.wall_waits:
                self._wall(g)
        for g in going:
            self._go(g)
        for g in coming:
            self._come(g)

    def away(self, sprite: Any) -> bool:
        """Whether ``sprite`` is one its condition keeps out now (not defeated: it may come back)."""
        return any(g.sprite is sprite and not g.here and not g.over for g in self._gated.values())

    # --- saves: the state of those that are gone travels with the records of objects a save couldn't place -----------

    def saved(self) -> list[dict[str, Any]]:
        """The records of those that are gone, for a save (of those with an id of their own: others can't be told)."""
        own = getattr(self.controller, "_room_fact_ids", None) or ()
        return [entity_state.unresolved_entry(g.record, REASON, str(self.controller.room_path or ""), "")
                for g in self._gated.values()
                if g.record is not None and not g.here and not g.over and g.entity.get("id") in own]

    def ids(self) -> frozenset[str]:
        """The ids of those that aren't there now: a loaded save's record of one waits for it."""
        return frozenset(str(g.entity["id"]) for g in self._gated.values() if g.entity.get("id") and not g.here)

    def take(self, entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Keep the records among ``entries`` that belong to those that are gone; the rest."""
        waiting = {str(g.entity["id"]): g for g in self._gated.values() if g.entity.get("id") and not g.here}
        rest = []
        for entry in entries:
            g = waiting.get(str(entry["record"].get("mesh_id") or ""))
            if g is not None and entity_state.same_room(str(entry.get("scene_path") or ""), str(self.controller.room_path or "")):
                g.record = entry["record"]
            else:
                rest.append(entry)
        return rest

    # -----------------------------------------------------------------------------------------------------------------

    def _flags(self) -> tuple[bool, ...]:
        return tuple(bool(self._get_flag(name, False)) for name in self._names) if self._get_flag is not None else ()

    def _go(self, g: _Gated) -> None:
        sprite = g.sprite
        if any(getattr(b, "talking", False) is True for b in getattr(sprite, "mesh_behaviours_runtime", None) or ()):
            self._again = True
            return
        state = entity_state.serialize_entity(sprite)
        g.record = state.to_dict() if state is not None else None
        g.layer = next((name for name, layer in self.controller.layers.items() if sprite in layer), g.layer)
        g.here = g.wall_waits = False
        self.controller._room_spawned_ids.discard(g.entity.get("id"))  # (gone, not removed: room_memory)
        sprite.remove_from_sprite_lists()  # (its behaviours end: light, sound, subscriptions)
        self._shadow(g)
        self._changed()

    def _come(self, g: _Gated) -> None:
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
            controller.add_sprite_to_layer(g.sprite, g.layer)  # (its behaviours anew)
        if g.record is not None:
            entity_state.apply_entity_state(g.sprite, entity_state.SavedEntityState.from_dict(g.record))
        g.here, g.record = True, None
        if g.entity.get("id") in controller._room_file_ids:
            controller._room_spawned_ids.add(g.entity["id"])
        self._wall(g)
        self._shadow(g)
        self._changed()
        if not g.started:
            g.started = True
            self._start(g.sprite, before)

    def _shadow(self, g: _Gated) -> None:
        """What it casts in a 2D room's light (``occluder_poly``) is made from the room's file, not from the object."""
        lighting = self.controller.window.lighting
        casts = build_entity_occluders_from_scene_payload({"entities": [g.entity]})
        if casts and lighting is not None and not g.over:
            lighting.show_scene_occluders(casts, g.here)

    def _wall(self, g: _Gated) -> None:
        g.sprite.mesh_is_solid = bool(g.entity.get("solid", False))
        g.wall_waits = g.sprite.mesh_is_solid and self._on_player(g.sprite)
        solids = self.controller.solid_sprites
        self._again = self._again or g.wall_waits
        if g.wall_waits and g.sprite in solids:
            solids.remove(g.sprite)
        elif g.sprite.mesh_is_solid and not g.wall_waits and g.sprite not in solids:
            solids.append(g.sprite)

    def _on_player(self, sprite: Any) -> bool:
        player = self.controller._find_player_sprite()
        if player is None:
            return False
        a, b = entity_aabb(sprite), entity_aabb(player)
        return abs(a.x - b.x) * 2 < a.w + b.w and abs(a.y - b.y) * 2 < a.h + b.h

    def _start(self, sprite: Any, before: Iterable[Any]) -> None:
        """What its behaviours do as a room starts (``scene_loaded``), once, for it alone: the room's others had it."""
        controller, bus = self.controller, self.controller.window.event_bus
        event = MeshEvent(ROOM_EVENT, {"scene": controller.room_path, "entered": controller.room_entered})
        for listener in bus.listeners(ROOM_EVENT) if bus is not None else ():
            if listener not in before:
                listener(event)
        for behaviour in list(sprite.mesh_behaviours_runtime):
            types = behaviour.subscribed_event_types() if hasattr(behaviour, "subscribed_event_types") else None
            if hasattr(behaviour, "on_event") and (types is None or ROOM_EVENT in types):
                behaviour.on_event(event)

    def _changed(self) -> None:
        self.controller.entities.invalidate("condition")
        self.controller._scene_index = None


def _flags_of(entity: dict[str, Any]) -> list[str]:
    return _normalize_flag_list(entity.get("require_flags")) + _normalize_flag_list(entity.get("forbid_flags"))
