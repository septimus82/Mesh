from __future__ import annotations

from typing import Any

from ..combat_constants import EVENT_COMBAT_DAMAGE, EVENT_COMBAT_MISS, KEY_AMOUNT, KEY_WAS_CRIT
from ..damage_numbers_model import DamageNumbers, parse_colors
from ..hud_model import find_player
from ..screen_pick import screen_rect
from ..text_draw import TextCache, draw_text_cached
from .combat_events import CombatEventOverlay


class DamageNumbersOverlay(CombatEventOverlay):
    """Floating damage numbers over whoever was hit, from the combat events (config ``damage_numbers``; off by default),
    and any floating text a game shows over a sprite (``show_text``: a coin's "+10", whatever that config says)."""

    CONFIG_KEY = "damage_numbers"
    EVENTS = (EVENT_COMBAT_DAMAGE, EVENT_COMBAT_MISS)

    def __init__(self, window: Any) -> None:
        super().__init__(window)
        self.model = DamageNumbers()
        self._text_cache = TextCache()

    def update(self, dt: float) -> None:
        on = self._enabled()
        if not on:
            self._unsubscribe()
        if self._track(subscribe=on):  # the old room's numbers are gone
            self.model.clear()
        if not getattr(self.window, "paused", False):
            self.model.advance(float(dt))

    def _rect(self, sprite: Any) -> tuple[float, float, float, float] | None:
        renderer = getattr(self.window, "hd2d_renderer", None)
        if sprite is None or renderer is not None and getattr(renderer, "last_vp", None) is None:
            return None  # (an HD-2D room's first frame: nothing drawn yet to place a number by)
        return screen_rect(self.window, sprite)

    def show_text(self, sprite: Any, text: str, color: tuple[int, int, int]) -> None:
        """``text`` floating up over ``sprite``, as a damage number does."""
        rect = self._rect(sprite)
        if rect is not None:
            self.model.spawn(rect, 0, text=text, color=color)

    def _on_event(self, event: Any) -> None:
        if not self._enabled():
            return
        payload = getattr(event, "payload", None) or {}
        sprite = self._target(payload)
        rect = self._rect(sprite)
        if rect is None:
            return
        self.model.colors = parse_colors(getattr(self.window.engine_config, "damage_number_colors", None))
        player = find_player(self.window)
        self.model.spawn(rect, float(payload.get(KEY_AMOUNT, 0) or 0), crit=bool(payload.get(KEY_WAS_CRIT)),
                         taken=player is not None and sprite is player, miss=getattr(event, "type", "") == EVENT_COMBAT_MISS)

    def draw(self) -> None:
        if self._editing() or getattr(self.window, "game_over", False):
            return
        for n in self.model.items:
            x, y, size, alpha = n.pose()
            size, alpha = round(size), alpha // 16 * 16 + 15 if alpha < 255 else 255  # (few distinct texts to cache)
            for dx, dy, c in ((2, -2, (0, 0, 0)), (0, 0, n.color)):  # (a drop shadow)
                draw_text_cached(n.text, x + dx, y + dy, color=(*c, alpha), font_size=size, anchor_x="center",
                                 anchor_y="center", bold=True, cache=self._text_cache)
