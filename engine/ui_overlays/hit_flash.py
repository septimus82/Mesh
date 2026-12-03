from __future__ import annotations

from typing import Any

from ..combat_constants import EVENT_COMBAT_DAMAGE
from ..hit_flash_model import HitFlashes, amount, parse_color
from .common import UIElement


class HitFlashOverlay(UIElement):
    """Flashes whoever was hit, from the combat events (config ``hit_flash``; off by default). It sets the sprite's
    ``mesh_flash`` (r, g, b, amount) for the HD-2D renderer, and tints a 2D sprite's own ``color`` toward the colour."""

    def __init__(self, window: Any) -> None:
        super().__init__(window, editor_chrome=False)
        self.model = HitFlashes()
        self._sprites: dict[int, tuple[Any, Any]] = {}  # key -> (sprite, the colour it had before)
        self._bus: Any = None
        self._unsubscribes: list[Any] = []
        self._room: Any = None

    def _enabled(self) -> bool:
        cfg = getattr(self.window, "engine_config", None)
        editing = getattr(getattr(self.window, "editor_controller", None), "active", False)
        return bool(getattr(cfg, "hit_flash", False)) and not editing

    def _unsubscribe(self) -> None:
        for unsub in self._unsubscribes:
            unsub()
        self._unsubscribes, self._bus = [], None

    def _reset(self) -> None:
        for sprite, before in self._sprites.values():
            self._apply(sprite, before, None)
        self._sprites = {}
        self.model.clear()

    @staticmethod
    def _apply(sprite: Any, base: Any, flash: tuple[int, int, int, float] | None) -> None:
        sprite.mesh_flash = flash
        if flash is not None:
            k = flash[3]
            sprite.color = tuple(round(b + (c - b) * k) for b, c in zip(base, flash[:3])) + tuple(base[3:])
        else:
            sprite.color = base

    def update(self, dt: float) -> None:
        if not self._enabled():
            self._unsubscribe()
            self._reset()
            return
        bus = getattr(self.window, "event_bus", None)
        if bus is not self._bus:  # one bus at a time, however often the window swaps it
            self._unsubscribe()
            if bus is not None:
                self._bus = bus
                self._unsubscribes = [bus.subscribe(EVENT_COMBAT_DAMAGE, self._on_event)]
        room = getattr(getattr(self.window, "scene_controller", None), "_scene_index", None)
        if room is not self._room:  # every room load builds a new index: the old room's flashes are gone
            self._room = room
            self._reset()
        if not getattr(self.window, "paused", False):
            for key in self.model.advance(float(dt)):
                sprite, before = self._sprites.pop(key)
                self._apply(sprite, before, None)
        color = parse_color(getattr(self.window.engine_config, "hit_flash_color", None))
        for key, age in self.model.live.items():
            sprite, before = self._sprites[key]
            self._apply(sprite, before, (*color, amount(age)))

    def _target(self, payload: dict[str, Any]) -> Any | None:
        """The sprite hit: by its id (exact), else the first of that name (an event from an older Health)."""
        target_id = payload.get("target_id")
        if target_id:
            for sprite in getattr(getattr(self.window, "scene_controller", None), "all_sprites", ()):
                if getattr(sprite, "mesh_id", None) == target_id:
                    return sprite
        name = payload.get("target")
        return self.window.find_sprite_by_name(name) if name else None

    def _on_event(self, event: Any) -> None:
        if not self._enabled():
            return
        sprite = self._target(getattr(event, "payload", None) or {})
        if sprite is None:
            return
        key = id(sprite)
        if key not in self._sprites:
            self._sprites[key] = (sprite, getattr(sprite, "color", (255, 255, 255, 255)))
        self.model.start(key)
