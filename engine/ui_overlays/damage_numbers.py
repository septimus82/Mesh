from __future__ import annotations

from typing import Any

from ..combat_constants import EVENT_COMBAT_DAMAGE, EVENT_COMBAT_MISS, KEY_AMOUNT, KEY_TARGET, KEY_WAS_CRIT
from ..damage_numbers_model import DamageNumbers, parse_colors
from ..hud_model import find_player
from ..screen_pick import screen_rect
from ..text_draw import draw_text_cached
from .common import UIElement


class DamageNumbersOverlay(UIElement):
    """Floating damage numbers over whoever was hit, from the combat events (config ``damage_numbers``; off by default)."""

    def __init__(self, window: Any) -> None:
        super().__init__(window, editor_chrome=False)
        self.model = DamageNumbers()
        self._bus: Any = None
        self._scene: Any = None

    def _enabled(self) -> bool:
        cfg = getattr(self.window, "engine_config", None)
        editing = getattr(getattr(self.window, "editor_controller", None), "active", False)
        return bool(getattr(cfg, "damage_numbers", False)) and not editing

    def update(self, dt: float) -> None:
        if not self._enabled():
            self.model.clear()
            return
        # The window's event bus is the one subscriber target; follow it if the window swaps it.
        bus = getattr(self.window, "event_bus", None)
        if bus is not None and bus is not self._bus:
            self._bus = bus
            bus.subscribe(EVENT_COMBAT_DAMAGE, self._on_event)
            bus.subscribe(EVENT_COMBAT_MISS, self._on_event)
        scene = getattr(getattr(self.window, "scene_controller", None), "current_scene_path", None)
        if scene != self._scene:  # a room change: the old room's numbers are gone
            self._scene = scene
            self.model.clear()
        if not getattr(self.window, "paused", False):
            self.model.advance(float(dt))

    def _on_event(self, event: Any) -> None:
        if not self._enabled():
            return
        payload = getattr(event, "payload", None) or {}
        name = payload.get(KEY_TARGET)
        sprite = self.window.find_sprite_by_name(name) if name else None
        rect = screen_rect(self.window, sprite) if sprite is not None else None
        if rect is None:
            return
        self.model.colors = parse_colors(getattr(self.window.engine_config, "damage_number_colors", None))
        player = find_player(self.window)
        self.model.spawn(rect, float(payload.get(KEY_AMOUNT, 0) or 0), crit=bool(payload.get(KEY_WAS_CRIT)),
                         taken=player is not None and sprite is player, miss=getattr(event, "type", "") == EVENT_COMBAT_MISS)

    def draw(self) -> None:
        if not self._enabled():
            return
        for n in self.model.items:
            x, y, size, alpha = n.pose()
            for dx, dy, c in ((2, -2, (0, 0, 0)), (0, 0, n.color)):  # (a drop shadow)
                draw_text_cached(n.text, x + dx, y + dy, color=(*c, alpha), font_size=size, anchor_x="center",
                                 anchor_y="center", bold=True)
