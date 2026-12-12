from __future__ import annotations

from typing import Any

from .common import UIElement


class CombatEventOverlay(UIElement):
    """What the overlays driven by combat events share (damage numbers, hit flash): an opt-in config key, off while
    editing; one subscription at a time to the window's event bus (it may swap the bus); a new room load noticed; and
    the sprite an event names. A subclass sets ``CONFIG_KEY`` and ``EVENTS`` and defines ``_on_event``."""

    CONFIG_KEY = ""
    EVENTS: tuple[str, ...] = ()

    def __init__(self, window: Any) -> None:
        super().__init__(window, editor_chrome=False)
        self._bus: Any = None
        self._unsubscribes: list[Any] = []
        self._room: Any = None

    def _editing(self) -> bool:
        return bool(getattr(getattr(self.window, "editor_controller", None), "active", False))

    def _enabled(self) -> bool:
        cfg = getattr(self.window, "engine_config", None)
        return bool(getattr(cfg, self.CONFIG_KEY, False)) and not self._editing()

    def _unsubscribe(self) -> None:
        for unsub in self._unsubscribes:
            unsub()
        self._unsubscribes, self._bus = [], None

    def _track(self, subscribe: bool = True) -> bool:
        """Subscribe to the window's current bus (unless ``subscribe`` is False); True when a room has loaded since the
        last call (every load, a reload and a respawn too, builds a new scene index)."""
        bus = getattr(self.window, "event_bus", None)
        if bus is not self._bus:
            self._unsubscribe()
            if bus is not None and subscribe:
                self._bus = bus
                self._unsubscribes = [bus.subscribe(event, self._on_event) for event in self.EVENTS]
        room = getattr(getattr(self.window, "scene_controller", None), "_scene_index", None)
        changed = room is not self._room
        self._room = room
        return changed

    def _on_event(self, event: Any) -> None:
        raise NotImplementedError

    def _target(self, payload: dict[str, Any]) -> Any | None:
        """The sprite hit: by its id (exact), else the first of that name (an event from an older Health)."""
        scene = getattr(self.window, "scene_controller", None)
        target_id = payload.get("target_id")
        if target_id:
            for sprite in getattr(scene, "all_sprites", ()):
                if getattr(sprite, "mesh_id", None) == target_id:
                    return sprite
        name = payload.get("target")
        return self.window.find_sprite_by_name(name) if name else None
