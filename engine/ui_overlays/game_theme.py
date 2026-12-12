"""Game overlays drawn in the project's ``ui_theme`` (#806; read by engine.ui_theme): styles, 9-slice frames, bars,
keycaps and the project's fonts. Only game overlays (registered with ``editor_chrome=False``) use this: Studio's own
chrome never reads ``ui_theme`` (its look is engine.ui_overlays.theme.EDITOR_THEME)."""

from __future__ import annotations

from collections import OrderedDict
from pathlib import Path
from typing import Any

import engine.optional_arcade as optional_arcade
from engine.log_utils import get_logger
from engine.paths import on_project_changed
from engine.text_draw import _DEFAULT_FONT_NAME
from engine.ui_theme import ELEMENTS, Frame, UiStyle, parse_fonts, resolve

logger = get_logger(__name__)

FRAME_CACHE_SIZE = 48  # baked frame textures kept (a toast per width, the counter per digit count, panels per size)

_warned: set[str] = set()
_registered_fonts: set[str] = set()  # (font files given to pyglet, this process)


@on_project_changed
def clear_warnings() -> None:
    """Another project's same mistake is warned of again (TD0 B-12)."""
    _warned.clear()


def _warn(message: str) -> None:
    if message not in _warned:
        _warned.add(message)
        logger.warning("[Mesh][UiTheme] %s", message)


def _tiled(piece: Any, width: int, height: int) -> Any:
    """``piece`` repeated to fill ``width`` x ``height`` (doubling what's filled, so a 1 px piece is a few pastes)."""
    from PIL import Image  # noqa: PLC0415

    row = Image.new("RGBA", (width, piece.height), (0, 0, 0, 0))
    row.paste(piece, (0, 0))
    done = piece.width
    while done < width:
        row.paste(row.crop((0, 0, min(done, width - done), piece.height)), (done, 0))
        done *= 2
    out = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    out.paste(row, (0, 0))
    done = piece.height
    while done < height:
        out.paste(out.crop((0, 0, width, min(done, height - done))), (0, done))
        done *= 2
    return out


def bake_nine_slice(image: Any, cut: tuple[int, int, int, int], width: int, height: int) -> Any:
    """``image`` (PIL, RGBA) as a ``width`` x ``height`` image: its corners as drawn, its edges and middle tiled (not
    stretched), so pixel art keeps its pixels. A size smaller than the borders and one middle pixel shrinks the
    borders in proportion (their outer pixels kept, the inner ones left out): the frame is always the size asked."""
    from PIL import Image  # noqa: PLC0415

    sw, sh = image.size
    cut_l, cut_t = min(cut[0], sw - 1), min(cut[2], sh - 1)
    cut_r, cut_b = min(cut[1], max(0, sw - 1 - cut_l)), min(cut[3], max(0, sh - 1 - cut_t))
    width, height = max(1, width), max(1, height)
    left, right, top, bottom = cut_l, cut_r, cut_t, cut_b  # (as drawn)
    if left + right >= width:  # (too narrow for the borders: they share all but one middle pixel)
        left = cut_l * (width - 1) // (cut_l + cut_r)
        right = width - 1 - left
    if top + bottom >= height:
        top = cut_t * (height - 1) // (cut_t + cut_b)
        bottom = height - 1 - top
    out = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    mid_w, mid_h = width - left - right, height - top - bottom
    columns = ((0, left, 0, left), (cut_l, sw - cut_r, left, mid_w), (sw - right, sw, width - right, right))
    rows = ((0, top, 0, top), (cut_t, sh - cut_b, top, mid_h), (sh - bottom, sh, height - bottom, bottom))
    for x0, x1, dx, w in columns:
        for y0, y1, dy, h in rows:
            if w <= 0 or h <= 0 or x1 <= x0 or y1 <= y0:
                continue
            out.paste(_tiled(image.crop((x0, y0, x1, y1)), w, h), (dx, dy))
    return out


class _State:
    """The theme of one config object (a hot reload's new config builds another)."""

    def __init__(self, config: Any, raw: Any) -> None:
        self.config, self.raw = config, raw
        self.configured = isinstance(raw, dict) and bool(raw)
        self.root = Path(".")
        if self.configured:  # (the project's files resolve against its folder)
            base = getattr(config, "_config_base_dir", None)
            if base:
                self.root = Path(str(base))
            else:
                from engine.paths import project_root  # noqa: PLC0415

                self.root = project_root()
        self.styles: dict[str, UiStyle] = {name: resolve(raw, name) for name in ELEMENTS}
        self.images: dict[str, Any] = {}  # frame image path -> PIL image (None: missing, warned)
        self.textures: OrderedDict[tuple[Frame, int, int], Any] = OrderedDict()
        self._probes: dict[tuple[Any, float], Any] = {}
        if self.configured:
            self.register_fonts()

    def register_fonts(self) -> None:
        """Give pyglet the theme's font files, then warn for a themed family it still doesn't have."""
        if not optional_arcade.has_arcade():
            return
        import pyglet  # noqa: PLC0415
        from pyglet.font.base import FontException  # noqa: PLC0415

        for rel in parse_fonts(self.raw):
            path = (self.root / rel).resolve()
            if str(path) in _registered_fonts:
                continue
            if not path.is_file():
                _warn(f"ui_theme.fonts: {rel!r} is missing from the project ({path})")
                continue
            try:
                pyglet.font.add_file(str(path))
            except (OSError, FontException) as exc:  # (a corrupt font file: the game runs without it)
                _warn(f"ui_theme.fonts: {rel!r} can't be loaded as a font ({exc}): left out")
                continue
            _registered_fonts.add(str(path))
        themed = {style.font for style in self.styles.values() if "font" in style.explicit and style.font is not None}
        for font in sorted(themed, key=str):
            family = font if isinstance(font, str) else font[0]
            if not pyglet.font.have_font(family):
                _warn(f"ui_theme font {family!r} is not installed or registered (ui_theme.fonts): "
                      + ("the next one listed is used" if not isinstance(font, str) and len(font) > 1 else
                         "the system's default font is used"))

    def image(self, frame: Frame) -> Any:
        if frame.image not in self.images:
            path = self.root / frame.image
            try:
                from PIL import Image  # noqa: PLC0415

                with Image.open(path) as opened:
                    self.images[frame.image] = opened.convert("RGBA")
            except (OSError, ValueError) as exc:  # (missing, unreadable or not an image: drawn without the frame)
                _warn(f"ui_theme frame image {frame.image!r} can't be read ({exc}): drawn without it")
                self.images[frame.image] = None
        return self.images[frame.image]

    def texture(self, frame: Frame, width: int, height: int) -> Any:
        """``frame`` baked at ``width`` x ``height`` (cached, least recently used dropped first), or None."""
        key = (frame, width, height)
        texture = self.textures.get(key)
        if texture is not None:
            self.textures.move_to_end(key)
            return texture
        image = self.image(frame)
        texture_class = getattr(optional_arcade.arcade, "Texture", None)
        if image is None or texture_class is None:
            return None
        texture = self.textures[key] = texture_class(bake_nine_slice(image, frame.slice, width, height))
        while len(self.textures) > FRAME_CACHE_SIZE:
            self.textures.popitem(last=False)  # (its last reference: arcade's atlas frees it when it's collected)
        return texture

    def measure(self, text: str, font: Any, size: float) -> tuple[float, float]:
        """``text``'s width and line height drawn in ``font`` at ``size``."""
        text_class = getattr(optional_arcade.arcade, "Text", None)
        if text_class is None:  # (a stand-in arcade, no fonts: an estimate)
            return 0.6 * size * len(text), 1.5 * size
        probe = self._probes.get((font, size))
        if probe is None:
            probe = self._probes[(font, size)] = text_class("Ag", 0, 0, font_size=size,
                                                           **({"font_name": font} if font is not None else {}))
        probe.text = text
        return float(probe.content_width), float(probe.content_height)


_current: _State | None = None  # (the theme of the config last drawn with: the game window's)


def _state(window: Any) -> _State:
    # ponytail: one config's theme at a time (a game has one window); two live configs would re-read it in turns,
    # key a cache by config object if that ever happens.
    global _current
    config = getattr(window, "engine_config", None)
    raw = getattr(config, "ui_theme", None)
    state = _current
    if state is None or state.config is not config or state.raw is not raw:
        state = _current = _State(config, raw)
    return state


def style(window: Any, element: str) -> UiStyle:
    """``element``'s style in ``window``'s project (cached per config object: a hot reload's new config is read)."""
    return _state(window).styles[element]


def configured(window: Any) -> bool:
    """Whether the project has a ``ui_theme`` at all."""
    return _state(window).configured


def register_fonts(window: Any) -> None:
    """Register the project's theme fonts now: before the game overlays are made (some fix their font then)."""
    _state(window)


def measure(window: Any, text: str, font: Any, size: float) -> tuple[float, float]:
    """``text``'s width and line height in ``font`` at ``size`` (the text scale already applied)."""
    return _state(window).measure(text, font, size)


def restyle(text: Any, font: Any, size: float, color: Any) -> None:
    """A Text an overlay keeps, in its theme's font, size and colour (only what differs is set: each set lays it out
    again). Called only for a project with a ``ui_theme``: without one these Texts are left exactly as made."""
    font = font if font is not None else _DEFAULT_FONT_NAME
    if text.font_name != font:
        text.font_name = font
    if text.font_size != size:
        text.font_size = size
    if tuple(text.color) != tuple(color):
        text.color = color


def snap(left: float, bottom: float, right: float, top: float) -> tuple[int, int, int, int]:
    """A rectangle in whole pixels: left, bottom, width, height."""
    x, y = int(round(left)), int(round(bottom))
    return x, y, max(1, int(round(right)) - x), max(1, int(round(top)) - y)


def draw_frame(window: Any, frame: Frame | None, left: float, bottom: float, right: float, top: float, *,
               alpha: float = 1.0) -> bool:
    """``frame`` over the rectangle (in whole pixels, drawn pixelated); False when there is none to draw (no frame,
    or its image is missing), for the caller to draw the plain box."""
    if frame is None:
        return False
    x, y, width, height = snap(left, bottom, right, top)
    texture = _state(window).texture(frame, width, height)
    if texture is None:
        return False
    optional_arcade.draw_texture_rect_compat(x + width / 2.0, y + height / 2.0, width, height, texture,
                                             alpha=int(round(255 * max(0.0, min(1.0, alpha)))), pixelated=True)
    return True


def draw_panel(window: Any, style_: UiStyle, left: float, bottom: float, right: float, top: float, *,
               alpha: float = 1.0) -> bool:
    """The element's frame over the rectangle; False when it has none (the caller draws its plain box)."""
    return draw_frame(window, style_.frame, left, bottom, right, top, alpha=alpha)


def draw_bar(window: Any, frame: Frame, left: float, bottom: float, width: float, height: float, ratio: float,
             fill: tuple[int, int, int, int], background: tuple[int, int, int, int] | None = (0, 0, 0, 255),
             ) -> tuple[float, float, float, float]:
    """A bar whose trough is ``left, bottom, width, height``: ``frame`` drawn around it (its slice outside the
    trough, its middle the trough's background), then the trough filled to ``ratio``. A frame whose image can't be
    read leaves the trough plain: ``background`` with a 2 px border, as an unthemed bar. Returns the frame's left,
    bottom, right, top."""
    cut_l, cut_r, cut_t, cut_b = frame.slice
    outer = (left - cut_l, bottom - cut_b, left + width + cut_r, bottom + height + cut_t)
    if not draw_frame(window, frame, *outer) and background is not None:
        x, y, w, h = snap(left - 2, bottom - 2, left + width + 2, bottom + height + 2)
        optional_arcade.arcade.draw_lrbt_rectangle_filled(x, x + w, y, y + h, background)
    ratio = max(0.0, min(1.0, ratio))
    if ratio > 0:
        x, y, w, h = snap(left, bottom, left + width * ratio, bottom + height)
        optional_arcade.arcade.draw_lrbt_rectangle_filled(x, x + w, y, y + h, fill)
    return outer


def draw_keycap(window: Any, style_: UiStyle, key: str, left: float, bottom: float, height: float,
                font_size: float) -> float:
    """``key`` on a keycap (face in the text colour, side in the dim one, the letter in the fill's), ``height`` tall
    from ``left, bottom``, its letter at ``font_size`` (as the prompt's text, not text-scaled); returns its width."""
    text_width, _ = measure(window, key, style_.font, font_size)
    x, y, width, h = snap(left, bottom, left + max(height - 2, text_width + 16), bottom + height)
    rect = optional_arcade.arcade.draw_lrbt_rectangle_filled
    rect(x, x + width, y, y + h, (12, 14, 22, 255))
    rect(x + 1, x + width - 1, y + 1, y + h - 1, style_.text_dim)
    rect(x + 1, x + width - 1, y + 5, y + h - 1, style_.text)
    ink = style_.fill if style_.fill is not None else (0, 0, 0, 255)
    optional_arcade.arcade.draw_text(key, x + width / 2.0, y + 3 + (h - 4) / 2.0, (ink[0], ink[1], ink[2], 255),
                                     font_size, anchor_x="center", anchor_y="center", bold=True,
                                     **({"font_name": style_.font} if style_.font is not None else {}))
    return float(width)
