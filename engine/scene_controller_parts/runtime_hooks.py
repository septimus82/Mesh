# mypy: ignore-errors
from __future__ import annotations

from typing import Iterable, Sequence


def update(self, delta_time: float) -> None:
    self.mesh_tick = getattr(self, "mesh_tick", 0) + 1  # (one tick a frame: the player finder's memo, player_identity)
    self.updater.handle_update(delta_time, self)


def settle_camera(self, delta_time: float) -> None:
    """The camera follows (once) in a room that has just loaded, whose behaviours did not run this frame."""
    for sprite in self._iter_layered_sprites():
        if getattr(sprite, "frozen", False):
            continue
        for behaviour in getattr(sprite, "mesh_behaviours_runtime", ()):
            settle = getattr(behaviour, "settle_arrival", None)
            if callable(settle):
                settle(delta_time)


def _layer_update_order(self) -> list[str]:
    preferred = ["background", "entities", "foreground"]
    ordered: list[str] = []
    seen: set[str] = set()
    for name in preferred:
        if name in self.layers:
            ordered.append(name)
            seen.add(name)
    for name in self.layers.keys():
        if name not in seen:
            ordered.append(name)
    return ordered


def _each(layer: Sequence[object]) -> Iterable[object]:
    """Every sprite of ``layer`` in its order, while their updates change it: one added is reached too, one removed is
    not, and none is passed over for it. (Iterating the list itself passed over the one after a removed one, #824.)"""
    live = getattr(layer, "sprite_list", layer)
    before = list(live)
    at = 0
    for sprite, now in zip(before, live):  # (nothing removed, nearly every frame: the quick way)
        if now is not sprite:
            break
        at += 1
        yield sprite
    done = before[:at]
    while True:
        if at and (at > len(live) or live[at - 1] is not done[-1]):  # some went: on after the last one gone through
            gone_through = set(map(id, done))
            at = min(at, len(live))
            while at and id(live[at - 1]) not in gone_through:
                at -= 1
        if at >= len(live):
            return
        done.append(live[at])
        at += 1
        yield done[-1]


def _iter_layered_sprites(self) -> Iterable[object]:
    for layer_name in self._layer_update_order():
        layer = self.layers.get(layer_name)
        if layer is None:
            continue
        yield from _each(layer)


def _deliver_events_to_behaviours(self, events: Sequence[object], sprites: Iterable[object] | None = None) -> None:
    """Last frame's events, to the ``on_event`` of every entity still in the scene. An entity removed since (killed,
    collected, despawned) gets none, also not the event its own removal sent (#638 NEW-3, by design): reacting after
    removal could bring back what is gone (a room fact recorded for a collected object). What must react to its own
    removal subscribes on the event bus, which delivers before the removal (SetGameStateOnEvent, DropTable).
    ``sprites``: to these alone."""
    if not events:
        return
    interest_cache: dict[int, "frozenset[str] | None"] = {}
    _MISSING = object()
    recipients = []
    for sprite in self._iter_layered_sprites() if sprites is None else sprites:
        behaviours = getattr(sprite, "mesh_behaviours_runtime", [])
        if not behaviours:
            continue
        for behaviour in behaviours:
            on_event = getattr(behaviour, "on_event", None)
            if not callable(on_event):
                continue
            bkey = id(behaviour)
            interest = interest_cache.get(bkey, _MISSING)
            if interest is _MISSING:
                getter = getattr(behaviour, "subscribed_event_types", None)
                try:
                    interest = getter() if callable(getter) else None
                except Exception:  # noqa: BLE001  # REASON: faulty getter must not suppress delivery
                    interest = None
                interest_cache[bkey] = interest
            recipients.append((sprite, behaviour, on_event, interest))
    for event in events:
        etype = getattr(event, "type", None)
        for sprite, behaviour, on_event, interest in recipients:
            if interest is not None and etype not in interest:
                continue
            try:
                on_event(event)
            except Exception as exc:  # noqa: BLE001  # REASON: behaviour event delivery should not abort the frame outside strict mode
                if getattr(self.window, "strict_mode", False):
                    raise
                entity_name = getattr(sprite, "mesh_name", "<unnamed>")
                print(
                    f"[Mesh][Events] ERROR delivering '{event.type}' to"
                    f" {behaviour} on {entity_name}: {exc}",
                )


def _pre_update_behaviour_stage(self, delta_time: float) -> None:
    for sprite in self._iter_layered_sprites():
        if getattr(sprite, "frozen", False):
            continue
        behaviours = getattr(sprite, "mesh_behaviours_runtime", [])
        for behaviour in behaviours:
            pre = getattr(behaviour, "pre_update", None)
            if callable(pre):
                pre(delta_time)


def _update_behaviour_stage(self, delta_time: float) -> None:
    for sprite in self._iter_layered_sprites():
        if getattr(sprite, "frozen", False):
            continue
        for behaviour in getattr(sprite, "mesh_behaviours_runtime", []):
            behaviour.update(delta_time)


def _update_movement_stage(self, delta_time: float) -> None:
    for sprite in self._iter_layered_sprites():
        if not getattr(sprite, "frozen", False):
            sprite.update()


def _late_update_stage(self, delta_time: float) -> None:
    for sprite in self._iter_layered_sprites():
        if getattr(sprite, "frozen", False):
            continue
        behaviours = getattr(sprite, "mesh_behaviours_runtime", [])
        for behaviour in behaviours:
            late = getattr(behaviour, "late_update", None)
            if callable(late):
                late(delta_time)


def bind_runtime_hooks_methods(cls) -> None:
    cls.settle_camera = settle_camera
    cls._layer_update_order = _layer_update_order
    cls._iter_layered_sprites = _iter_layered_sprites
    cls._deliver_events_to_behaviours = _deliver_events_to_behaviours
    cls._pre_update_behaviour_stage = _pre_update_behaviour_stage
    cls._update_behaviour_stage = _update_behaviour_stage
    cls._update_movement_stage = _update_movement_stage
    cls._late_update_stage = _late_update_stage
    cls.update = update
