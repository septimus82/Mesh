from __future__ import annotations

from typing import Any

from ..combat_constants import EVENT_COMBAT_DAMAGE, EVENT_COMBAT_MISS, KEY_AMOUNT, KEY_TARGET, KEY_WAS_CRIT
from ..damage_numbers_model import DamageNumbers, parse_colors
from ..hud_model import find_player
from ..screen_pick import screen_rect
from ..text_draw import TextCache, draw_text_cached
from .common import UIElement


class DamageNumbersOverlay(UIElement):
    """Floating damage numbers over whoever was hit, from the combat events (config ``damage_numbers``; off by default)."""

    def __init__(self, window: Any) -> None:
        super().__init__(window, editor_chrome=False)
        self.model = DamageNumbers()
        self._bus: Any = None
        self._unsubscribes: list[Any] = []
        self._room: Any = None
        self._text_cache = TextCache()

    def _enabled(self) -> bool:
        cfg = getattr(self.window, "engine_config", None)
        editing = getattr(getattr(self.window, "editor_controller", None), "active", False)
        return bool(getattr(cfg, "damage_numbers", False)) and not editing

    def _unsubscribe(self) -> None:
        for unsub in self._unsubscribes:
            unsub()
        self._unsubscribes, self._bus = [], None

    def update(self, dt: float) -> None:
        if not self._enabled():
            self._unsubscribe()
            self.model.clear()
            return
        bus = getattr(self.window, "event_bus", None)
        if bus is not self._bus:  # subscribed to one bus at a time, however often the window swaps it
            self._unsubscribe()
            if bus is not None:
                self._bus = bus
                self._unsubscribes = [bus.subscribe(EVENT_COMBAT_DAMAGE, self._on_event),
                                      bus.subscribe(EVENT_COMBAT_MISS, self._on_event)]
        # Every room load (a reload and a respawn too) builds a new scene index: the old room's numbers are gone.
        room = getattr(getattr(self.window, "scene_controller", None), "_scene_index", None)
        if room is not self._room:
            self._room = room
            self.model.clear()
        if not getattr(self.window, "paused", False):
            self.model.advance(float(dt))

    def _target(self, payload: dict[str, Any]) -> Any | None:
        """The sprite hit: by its id (exact), else the first of that name (an event from an older Health)."""
        scene = getattr(self.window, "scene_controller", None)
        target_id = payload.get("target_id")
        if target_id:
            for sprite in getattr(scene, "all_sprites", ()):
                if getattr(sprite, "mesh_id", None) == target_id:
                    return sprite
        name = payload.get(KEY_TARGET)
        return self.window.find_sprite_by_name(name) if name else None

    def _on_event(self, event: Any) -> None:
        if not self._enabled():
            return
        renderer = getattr(self.window, "hd2d_renderer", None)
        if renderer is not None and getattr(renderer, "last_vp", None) is None:
            return  # (an HD-2D room's first frame: nothing drawn yet to place a number by)
        payload = getattr(event, "payload", None) or {}
        sprite = self._target(payload)
        rect = screen_rect(self.window, sprite) if sprite is not None else None
        if rect is None:
            return
        self.model.colors = parse_colors(getattr(self.window.engine_config, "damage_number_colors", None))
        player = find_player(self.window)
        self.model.spawn(rect, float(payload.get(KEY_AMOUNT, 0) or 0), crit=bool(payload.get(KEY_WAS_CRIT)),
                         taken=player is not None and sprite is player, miss=getattr(event, "type", "") == EVENT_COMBAT_MISS)

    def draw(self) -> None:
        if not self._enabled() or getattr(self.window, "game_over", False):
            return
        for n in self.model.items:
            x, y, size, alpha = n.pose()
            size, alpha = round(size), alpha // 16 * 16 + 15 if alpha < 255 else 255  # (few distinct texts to cache)
            for dx, dy, c in ((2, -2, (0, 0, 0)), (0, 0, n.color)):  # (a drop shadow)
                draw_text_cached(n.text, x + dx, y + dy, color=(*c, alpha), font_size=size, anchor_x="center",
                                 anchor_y="center", bold=True, cache=self._text_cache)
