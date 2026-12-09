"""Game UI theming (#806): the project config's ``ui_theme`` read into one style per game overlay element. Pure (no
arcade): drawing it is engine.ui_overlays.game_theme; the Studio editor's own look is engine.ui_overlays.theme.

``ui_theme`` (config.json, checked by engine/schemas/config.schema.json)::

    {"fonts": ["assets/ui/MyFont.ttf"],           # project font files to register (.ttf / .otf)
     "font": ["My Font", "Georgia"],              # family name or list, the first one installed wins
     "text": [250, 244, 226], "text_dim": [150, 136, 118], "accent": [232, 190, 110],   # [r, g, b] or [r, g, b, a]
     "frames": {"panel": {"image": "assets/ui/panel.png", "slice": [40, 40, 40, 40]}},  # 9-slice: left right top bottom
     "toast": {"frame": "panel", "font_size": 13, "pad": [18, 10], "top": 150}, ...}

Each element (ELEMENTS) takes ``font``, ``font_size``, ``text``, ``text_dim``, ``accent``, ``fill``, ``outline``,
``outline_width``, ``frame`` (a name in ``frames``) and ``pad`` ([x, y]), and some take more (ELEMENT_KEYS). A value is
the element's, else the top level's (``font``, ``text``, ``text_dim``, ``accent``), else the element's engine default:
today's look exactly, so no ``ui_theme`` draws as before.

The schema refuses the whole config for a value of the wrong kind or out of range, or a misspelt key. What it can't
see warns once and falls back when the game runs: a frame name ``frames`` hasn't, a font family not installed, a font
or frame file missing or unreadable (the default font, the plain box); ``mesh check`` and export refuse those files and
names. (resolve also leaves out a bad value with one warning, for a config that skipped the schema.)
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from engine.log_utils import get_logger
from engine.paths import on_project_changed

logger = get_logger(__name__)

RGBA = tuple[int, int, int, int]

ELEMENTS: tuple[str, ...] = ("toast", "objective", "hud", "prompt", "quest_log", "dialogue", "pause_menu", "shop",
                             "character", "game_over", "help", "room_name", "minimap")
TOP_LEVEL_STYLE_KEYS: tuple[str, ...] = ("font", "text", "text_dim", "accent")  # (also read by every element)
STYLE_KEYS: tuple[str, ...] = ("font", "font_size", "text", "text_dim", "accent", "fill", "outline", "outline_width",
                               "frame", "pad")
ELEMENT_KEYS: dict[str, tuple[str, ...]] = {
    "toast": ("top",),
    "room_name": ("top",),
    "hud": ("bar_frame", "hp_fill", "xp_fill"),
    "prompt": ("anchor", "keycap"),
    "quest_log": ("selected_fill", "selected_outline"),
    "dialogue": ("speaker", "speaker_font_size", "speaker_frame", "choice_font_size", "selected_fill", "disabled"),
    "pause_menu": ("backdrop", "selected_fill", "selected_outline", "row_fill", "slider_track", "slider_fill",
                   "slider_knob"),
}
FRAME_KEYS: tuple[str, ...] = ("frame", "bar_frame", "speaker_frame")  # (keys naming one of ``frames``)
FONT_SUFFIXES = (".ttf", ".otf")
_FONT_MAGIC = (b"\x00\x01\x00\x00", b"true", b"OTTO")  # (a font file's first 4 bytes: TrueType, Apple's, OpenType)

_WHITE, _YELLOW, _SKY = (255, 255, 255, 255), (255, 255, 0, 255), (135, 206, 235, 255)


@dataclass(frozen=True, slots=True)
class Frame:
    """A 9-slice frame: a project image and how much of each edge is border (kept as drawn; the rest is tiled)."""
    image: str
    slice: tuple[int, int, int, int]  # left, right, top, bottom (px of the image)


@dataclass(frozen=True, slots=True)
class UiStyle:
    """One element's look. ``font`` None is the engine's default font; ``fill`` / ``outline`` None draw none."""
    font: str | tuple[str, ...] | None = None
    font_size: float = 12.0
    text: RGBA = _WHITE
    text_dim: RGBA = (211, 211, 211, 255)
    accent: RGBA = _SKY
    fill: RGBA | None = (0, 0, 0, 170)
    outline: RGBA | None = _SKY
    outline_width: float = 2.0
    frame: Frame | None = None
    pad: tuple[float, float] = (12.0, 6.0)
    top: float = 110.0  # toast: the first toast's top, down from the window's top (room_name: the card's)
    bar_frame: Frame | None = None  # hud: drawn around the HP and XP bars in place of their black backgrounds
    hp_fill: RGBA = (255, 0, 0, 255)
    xp_fill: RGBA = _SKY
    anchor: str = "default"  # prompt: "default" (bottom left) or "bottom_center"
    keycap: bool = False  # prompt: the key drawn as a keycap
    selected_fill: RGBA | None = None  # quest_log, dialogue, pause_menu: behind the chosen row
    selected_outline: RGBA | None = None
    speaker: RGBA = _WHITE  # dialogue: the speaker's name (and speaker_font_size, speaker_frame: a plaque behind it)
    speaker_font_size: float = 16.0
    speaker_frame: Frame | None = None
    choice_font_size: float = 13.0  # dialogue: the choices (the chosen one in accent, the others text_dim)
    disabled: RGBA = (169, 169, 169, 255)  # dialogue: a choice that can't be taken
    backdrop: RGBA | None = None  # pause_menu: over the whole game while paused
    row_fill: RGBA | None = None  # pause_menu: behind each unchosen save / load row
    slider_track: RGBA = (72, 72, 82, 230)  # pause_menu: the volume sliders
    slider_fill: RGBA = (255, 220, 90, 230)
    slider_knob: RGBA = (240, 240, 245, 255)
    explicit: frozenset[str] = field(default=frozenset())  # the keys ``ui_theme`` set (an element's or top-level)


# Today's literals, quirks included (engine.ui_overlays.hud).
DEFAULTS: dict[str, UiStyle] = {
    "toast": UiStyle(font="Consolas", font_size=12.0, pad=(12.0, 6.0), top=110.0),
    "objective": UiStyle(font_size=12.0, text=_YELLOW, fill=None, outline=None, pad=(12.0, 10.0)),
    "hud": UiStyle(font_size=14.0, fill=(0, 0, 0, 255), outline=None),
    "prompt": UiStyle(font=("Consolas", "Courier New", "Courier"), font_size=14.0, pad=(12.0, 8.0)),
    "quest_log": UiStyle(font_size=14.0, accent=_YELLOW, fill=(8, 12, 22, 220), pad=(20.0, 20.0)),
    "dialogue": UiStyle(font_size=14.0, fill=(10, 12, 20, 220), pad=(24.0, 24.0), selected_fill=(80, 120, 200, 120)),
    # (font_size: the buttons' 20 pt, the other text scaled with it; pad: the main page's, the others' 18 unless set)
    "pause_menu": UiStyle(font_size=20.0, text_dim=(170, 170, 170, 255), accent=_YELLOW, fill=(0, 0, 0, 170),
                          outline=None, pad=(16.0, 16.0), backdrop=(0, 0, 0, 150), selected_fill=(255, 255, 255, 34),
                          row_fill=(255, 255, 255, 10)),
    **{name: UiStyle() for name in ("shop", "character", "game_over", "help")},
    # (the room-name card, top centre: engine.ui_overlays.room_name_card)
    "room_name": UiStyle(font_size=22.0, fill=(8, 12, 22, 170), outline=(255, 255, 255, 90), outline_width=1.0,
                         pad=(28.0, 10.0), top=40.0),
    # (the minimap, bottom right: engine.ui_overlays.minimap; accent: the player's mark, text: the doors' and their labels)
    "minimap": UiStyle(font_size=10.0, accent=(255, 220, 90, 255), fill=(8, 12, 22, 170),
                       outline=(255, 255, 255, 90), outline_width=1.0, pad=(6.0, 6.0)),
}

_warned: set[str] = set()


@on_project_changed
def clear_warnings() -> None:
    """Another project's same mistake is warned of again (TD0 B-12)."""
    _warned.clear()


def _warn(message: str) -> None:
    if message not in _warned:
        _warned.add(message)
        logger.warning("[Mesh][UiTheme] %s", message)


def _color(raw: Any) -> RGBA | None:
    if isinstance(raw, (list, tuple)) and len(raw) in (3, 4) and all(
            isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 255 for v in raw):
        return (raw[0], raw[1], raw[2], raw[3] if len(raw) == 4 else 255)
    return None


def _number(raw: Any, low: float, high: float) -> float | None:
    ok = isinstance(raw, (int, float)) and not isinstance(raw, bool) and low <= raw <= high
    return float(raw) if ok else None


def _font(raw: Any) -> str | tuple[str, ...] | None:
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    if isinstance(raw, (list, tuple)) and raw and all(isinstance(v, str) and v.strip() for v in raw):
        return tuple(v.strip() for v in raw)
    return None


def parse_frames(raw: Any) -> dict[str, Frame]:
    """``ui_theme.frames`` as Frames by name; a bad entry is left out with a warning."""
    theme = raw if isinstance(raw, dict) else {}
    frames: dict[str, Frame] = {}
    given = theme.get("frames") or {}
    if not isinstance(given, dict):
        _warn(f"ui_theme.frames must be an object of named frames, not {given!r}: no frames")
        return frames
    for name, entry in sorted(given.items()):
        image = entry.get("image") if isinstance(entry, dict) else None
        cut = entry.get("slice") if isinstance(entry, dict) else None
        if not (isinstance(image, str) and image.strip() and isinstance(cut, (list, tuple)) and len(cut) == 4
                and all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in cut)):
            _warn(f"ui_theme.frames.{name} must be {{\"image\": path, \"slice\": [left, right, top, bottom]}}, not "
                  f"{entry!r}: left out")
            continue
        frames[str(name)] = Frame(image.strip().replace("\\", "/"), (cut[0], cut[1], cut[2], cut[3]))
    return frames


def parse_fonts(raw: Any) -> tuple[str, ...]:
    """``ui_theme.fonts``: the project font files (.ttf / .otf) to register; a bad entry is left out with a warning."""
    given = raw.get("fonts") if isinstance(raw, dict) else None
    if given is None:
        return ()
    if not isinstance(given, list):
        _warn(f"ui_theme.fonts must be a list of font files, not {given!r}: none registered")
        return ()
    fonts: list[str] = []
    for path in given:
        if isinstance(path, str) and path.strip().lower().endswith(FONT_SUFFIXES):
            fonts.append(path.strip().replace("\\", "/"))
        else:
            _warn(f"ui_theme.fonts: {path!r} is not a .ttf or .otf file: left out")
    return tuple(fonts)


def theme_files(raw: Any) -> list[tuple[str, str]]:
    """The project files ``ui_theme`` names, as (what, path): each font file and each frame's image."""
    files = [(f"the font file {path!r} (config.json ui_theme.fonts)", path) for path in parse_fonts(raw)]
    files += [(f"the image of frame {name!r} (config.json ui_theme.frames)", frame.image)
              for name, frame in parse_frames(raw).items()]
    return files


def theme_file_problem(path: Path) -> str | None:
    """Why the game can't use the theme file at ``path`` (it exists), or None: a font file that isn't a whole TrueType /
    OpenType font (its header and table directory checked, not each glyph), a frame image that can't be read as the
    game reads it. What ``mesh check`` and export refuse."""
    try:
        if path.suffix.lower() in FONT_SUFFIXES:
            data = path.read_bytes()
            count = int.from_bytes(data[4:6], "big") if len(data) >= 12 else 0
            tables = [(int.from_bytes(data[at + 8:at + 12], "big"), int.from_bytes(data[at + 12:at + 16], "big"))
                      for at in range(12, 12 + 16 * count, 16)]
            if data[:4] not in _FONT_MAGIC or not count or len(data) < 12 + 16 * count or any(
                    offset + length > len(data) for offset, length in tables):
                return "it is not a whole TrueType or OpenType font"
            return None
        from PIL import Image  # noqa: PLC0415

        with Image.open(path) as opened:
            opened.convert("RGBA")  # (as engine.ui_overlays.game_theme reads a frame)
    except (OSError, ValueError) as exc:
        return f"it can't be read ({exc})"
    return None


def unknown_frames(raw: Any) -> list[str]:
    """Each element key of ``raw`` naming a frame that ``ui_theme.frames`` hasn't, as "ui_theme.<element>.<key>"."""
    if not isinstance(raw, dict):
        return []
    frames = parse_frames(raw)
    return [f"ui_theme.{element}.{key} names the frame {own[key]!r}, which ui_theme.frames hasn't"
            for element in ELEMENTS if isinstance(own := raw.get(element), dict)
            for key in FRAME_KEYS if key in own and not (isinstance(own[key], str) and own[key] in frames)]


def _parse(key: str, value: Any, frames: dict[str, Frame]) -> tuple[bool, Any]:
    """(valid, the value as UiStyle keeps it)."""
    if key == "font":
        font = _font(value)
        return font is not None, font
    if key in ("font_size", "speaker_font_size", "choice_font_size"):
        size = _number(value, 1.0, 200.0)
        return size is not None, size
    if key == "outline_width":
        width = _number(value, 0.0, 64.0)
        return width is not None, width
    if key == "top":
        top = _number(value, -10000.0, 10000.0)
        return top is not None, top
    if key in ("fill", "outline", "selected_fill", "selected_outline", "backdrop", "row_fill"):
        if value is None:
            return True, None  # (none drawn)
        color = _color(value)
        return color is not None, color
    if key in ("text", "text_dim", "accent", "hp_fill", "xp_fill", "speaker", "disabled", "slider_track", "slider_fill",
               "slider_knob"):
        color = _color(value)
        return color is not None, color
    if key in FRAME_KEYS:
        frame = frames.get(value) if isinstance(value, str) else None
        return frame is not None, frame
    if key == "pad":
        pad = [_number(v, 0.0, 1000.0) for v in value] if isinstance(value, (list, tuple)) and len(value) == 2 else []
        return len(pad) == 2 and None not in pad, tuple(pad)
    if key == "anchor":
        return value in ("default", "bottom_center"), value
    if key == "keycap":
        return isinstance(value, bool), value
    return False, None


def resolve(raw: Any, element: str) -> UiStyle:
    """``element``'s style from ``raw`` (config ``ui_theme``): each key the element's, else the top level's, else
    DEFAULTS[element]. No ``ui_theme`` (None, ``{}``) is DEFAULTS[element] itself."""
    default = DEFAULTS[element]
    if not isinstance(raw, dict) or not raw:
        return default
    frames = parse_frames(raw)
    own = raw.get(element)
    if own is not None and not isinstance(own, dict):
        _warn(f"ui_theme.{element} must be an object, not {own!r}: the defaults used")
        own = None
    own = own or {}
    changes: dict[str, Any] = {}
    for key in STYLE_KEYS + ELEMENT_KEYS.get(element, ()):
        for where, source in ((f"ui_theme.{element}", own), ("ui_theme", raw if key in TOP_LEVEL_STYLE_KEYS else {})):
            if key not in source:
                continue
            ok, value = _parse(key, source[key], frames)
            if ok:
                changes[key] = value
                break
            _warn(f"{where}.{key} = {source[key]!r} is not valid"
                  + (" (no such frame in ui_theme.frames)" if key in FRAME_KEYS else "")
                  + ": the default used")
    if not changes:
        return default
    return replace(default, explicit=frozenset(changes), **changes)
