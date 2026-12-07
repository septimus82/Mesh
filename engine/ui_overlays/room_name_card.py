from __future__ import annotations

import math
from typing import Any

from .. import room_name_card as model
from ..hud_model import find_player
from ..i18n import tr
from ..log_utils import get_logger
from ..text_draw import TextCache, draw_text_cached, get_text_scale
from . import game_theme
from .combat_events import CombatEventOverlay
from .hud import ELLIPSIS, HUD_GAP, _below, _box, _faded

logger = get_logger(__name__)


class RoomNameCard(CombatEventOverlay):
    """The room's name on entering it (config ``room_name_card``, room ``settings.room_name_card``: engine.room_name_card):
    top centre, clear of the HUD's boxes, fading in, holding and fading out once. Its clock holds while the game is
    paused, while the transition fade runs (so it begins once the room has faded in) and while the main menu shows.
    Never blocks input; nothing in a room without a player or while editing. A long name is cut with an ellipsis. A
    game reskins it by replacing ``RoomNameCard.draw_card``."""

    CONFIG_KEY = model.KEY

    def __init__(self, window: Any) -> None:
        super().__init__(window)
        self.card: model.Card | None = None
        self.text = ""
        self.age = 0.0
        self.drawn: tuple[float, float, float, float] | None = None  # (left, bottom, right, top) last drawn
        self._text_cache = TextCache()
        self._warned: set[str] = set()
        self._fitted: tuple[Any, tuple[str, float, float]] = (None, ("", 0.0, 0.0))  # (key, what _fit gave for it)

    def update(self, dt: float) -> None:
        if self._track(subscribe=False):
            self._start()
            return  # (this frame's dt holds the time the room took to load: the card starts at 0)
        if self.card is None:
            return
        if self._editing():
            self.card = None
            return
        fade = getattr(self.window, "transition_fade_overlay", None)
        menu = getattr(self.window, "main_menu_overlay", None)
        if getattr(self.window, "paused", False) or getattr(fade, "is_active", False) or getattr(menu, "visible", False):
            return
        self.age += float(dt)
        if self.age >= self.card.total:
            self.card = None

    def _start(self) -> None:
        self.card, self.age = None, 0.0
        controller = getattr(self.window, "scene_controller", None)
        if not getattr(controller, "room_entered", False) or self._editing() or find_player(self.window) is None:
            return
        try:
            card = model.resolve(getattr(getattr(self.window, "engine_config", None), model.KEY, False),
                                 getattr(controller, "scene_settings", None))
        except model.CardError as exc:
            if str(exc) not in self._warned:
                self._warned.add(str(exc))
                logger.warning("[Mesh][RoomNameCard] %s: no card", exc)
            return
        room = str(getattr(controller, "room_path", "") or "")
        if card is None or card.first_visit_only and not getattr(controller, "room_first_visit", False):
            return  # (rooms_entered was noted as the room loaded: model.note_entry)
        scene = getattr(controller, "_loaded_scene_data", None)
        name = scene.get("name") if isinstance(scene, dict) else None
        text = card.text or model.world_label(getattr(self.window, "world_controller", None), room) \
            or (name.strip() if isinstance(name, str) else "")
        text = " ".join(tr(text).split()) if text else ""  # (one line: a label or translation's newlines too)
        if text:
            self.card, self.text = card, text

    def draw(self) -> None:
        self.drawn = None
        if self.card is None or self._editing() or getattr(self.window, "game_over", False):
            return
        alpha = self.card.alpha(self.age)
        if alpha > 0.0:
            self.draw_card(self.text, alpha)

    def _fit(self, text: str, room: float, font: Any, size: float) -> tuple[str, float, float]:
        """``text`` as drawn in ``room`` px (a long one cut, ending in an ellipsis), its width and line height: measured
        once per text, width, font and size (the cut by halving), not every frame."""
        key = (text, room, font, size)
        if self._fitted[0] == key:
            return self._fitted[1]
        width, line_height = game_theme.measure(self.window, text, font, size)
        if width > room:
            low, high = 0, len(text) - 1  # (the longest cut that fits: text[:low] always does, text[:high + 1] doesn't)
            while low < high:
                mid = (low + high + 1) // 2
                if game_theme.measure(self.window, text[:mid].rstrip() + ELLIPSIS, font, size)[0] <= room:
                    low = mid
                else:
                    high = mid - 1
            text = text[:low].rstrip() + ELLIPSIS
            width = game_theme.measure(self.window, text, font, size)[0]
        self._fitted = (key, (text, width, line_height))
        return self._fitted[1]

    def draw_card(self, text: str, alpha: float) -> None:
        """Draw the card: ``text`` (translated) at ``alpha`` (0..1). Replace it to give a game its own card."""
        window = self.window
        style = game_theme.style(window, "room_name")
        pad_x, pad_y = style.pad
        text, text_width, line_height = self._fit(text, float(window.width) - 40.0 - 2 * pad_x, style.font,
                                                  style.font_size * get_text_scale())
        width = min(float(math.ceil(text_width + 2 * pad_x)), float(window.width) - 40.0)
        height = float(math.ceil(line_height + 2 * pad_y))
        left = float(round((window.width - width) / 2.0))
        right = left + width
        rect_of = getattr(getattr(window, "studio", None), "play_bar_rect", None)
        top = _below(rect_of() if callable(rect_of) else None, left, right, float(window.height) - style.top)
        boxes = [rect[1:] for rect in (getattr(getattr(window, "player_hud", None), "drawn", None) or {}).values()]
        moved = True
        while moved:  # (below every HUD box it would overlap: the objective, the counter, a wide toast)
            moved = False
            for b_left, b_bottom, b_right, b_top in boxes:
                if b_left < right and b_right > left and b_bottom < top and b_top > top - height:
                    top, moved = b_bottom - HUD_GAP, True
        bottom = top - height
        _box(window, style, left, bottom, right, top, width=width, height=height, fill=_faded(style.fill, alpha),
             outline=_faded(style.outline, alpha), alpha=alpha)
        color = _faded(style.text, alpha)
        color = (*color[:3], min(255, color[3] // 16 * 16 + 15) if color[3] < 255 else 255)  # (few texts to cache)
        draw_text_cached(text, (left + right) / 2.0, (top + bottom) / 2.0, color=color, font_size=style.font_size,
                         anchor_x="center", anchor_y="center", font_name=style.font, cache=self._text_cache)
        self.drawn = (left, bottom, right, top)
