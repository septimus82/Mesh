from __future__ import annotations

from typing import Any

# (moved to the game UI's side in TD4-L-b1; the old names stay)
from ..config import load_config_json as load_config_json
from ..ui_element import UIElement as UIElement
from ..ui_element import _draw_rectangle_filled as _draw_rectangle_filled
from ..ui_element import _draw_tb_rectangle_filled as _draw_tb_rectangle_filled
from ..ui_element import _draw_tb_rectangle_outline as _draw_tb_rectangle_outline
from ..ui_element import _get_arcade
from ..ui_element import _sprite_under_cursor as _sprite_under_cursor
from .theme import EDITOR_THEME

INSPECTOR_MAX_LINES = 8
INSPECTOR_MAX_LINE_CHARS = 96
INSPECTOR_MAX_LIST_ITEMS = 6

TEXT_ELLIPSIS = "..."
DEFAULT_GLYPH_WIDTH_RATIO = 0.6


def text_char_capacity_for_width(
    max_width_px: float,
    font_size: float,
    *,
    glyph_width_ratio: float = DEFAULT_GLYPH_WIDTH_RATIO,
) -> int:
    """Estimate how many characters fit in a pixel width at a given font size."""
    return max(1, int(max(0.0, float(max_width_px)) / max(1.0, float(font_size) * glyph_width_ratio)))


def truncate_text_to_char_limit(
    value: str,
    limit: int,
    *,
    ellipsis: str = TEXT_ELLIPSIS,
) -> str:
    """Clamp text to a character limit, appending ellipsis when truncated."""
    text = str(value or "")
    max_chars = max(1, int(limit))
    if len(text) <= max_chars:
        return text
    if len(ellipsis) >= max_chars:
        return text[:max_chars]
    return text[: max_chars - len(ellipsis)] + ellipsis


def truncate_text_to_width(
    text: str,
    max_width_px: float,
    font_size: float,
    *,
    glyph_width_ratio: float = DEFAULT_GLYPH_WIDTH_RATIO,
    normalize_whitespace: bool = False,
    ellipsis: str = TEXT_ELLIPSIS,
) -> str:
    """Clamp text to fit a pixel width, appending ellipsis when truncated."""
    value = str(text or "")
    if normalize_whitespace:
        value = value.replace("\r", " ").replace("\n", " ").strip()
    limit = text_char_capacity_for_width(
        max_width_px,
        font_size,
        glyph_width_ratio=glyph_width_ratio,
    )
    return truncate_text_to_char_limit(value, limit, ellipsis=ellipsis)


def _safe_truncate(value: str, max_len: int) -> str:
    return truncate_text_to_char_limit(value, max_len)


def _draw_rectangle_outline(
    left: float,
    right: float,
    top: float,
    bottom: float,
    color: Any,
    border_width: float = 1,
) -> None:
    arcade = _get_arcade()
    arcade.draw_lrbt_rectangle_outline(left, right, bottom, top, color, border_width)


def _draw_rectangle_filled_centered(
    center_x: float,
    center_y: float,
    width: float,
    height: float,
    color: Any,
) -> None:
    arcade = _get_arcade()
    fn = getattr(arcade, "draw_rectangle_filled", None)
    if callable(fn):
        fn(center_x, center_y, width, height, color)
        return
    half_w = width / 2
    half_h = height / 2
    left = center_x - half_w
    right = center_x + half_w
    bottom = center_y - half_h
    top = center_y + half_h
    arcade.draw_lrbt_rectangle_filled(left, right, bottom, top, color)


def draw_panel_bg(left: float, right: float, bottom: float, top: float, color: Any = EDITOR_THEME.scrim_dim) -> None:
    """Draw a filled rectangle using lrbt ordering with safety."""
    lo_y, hi_y = (bottom, top) if bottom <= top else (top, bottom)
    arcade = _get_arcade()
    arcade.draw_lrbt_rectangle_filled(left, right, lo_y, hi_y, color)


def draw_outline_centered(cx: float, cy: float, width: float, height: float, color: Any, border: float = 2) -> None:
    half_w = width / 2.0
    half_h = height / 2.0
    arcade = _get_arcade()
    arcade.draw_lrbt_rectangle_outline(
        cx - half_w,
        cx + half_w,
        cy - half_h,
        cy + half_h,
        color,
        border,
    )
