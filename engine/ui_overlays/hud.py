from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Callable, Optional, Sequence, overload
import engine.optional_arcade as optional_arcade

from ..hud_model import HudViewModel, build_hud_view_model, find_player, merge_event_histories
from engine.swallowed_exceptions import _log_swallow
from ..text_draw import _DEFAULT_FONT_NAME, TextCache, draw_text_cached, get_text_scale
from ..ui_theme import UiStyle
from . import game_theme
from .common import (
    UIElement,
    _draw_tb_rectangle_outline,
    _draw_rectangle_filled,
)

_HUD_PROVIDER_EXCEPTIONS: tuple[type[Exception], ...] = (
    AttributeError,
    RuntimeError,
    TypeError,
    ValueError,
)

# Toasts ("Game saved", the controls hint...): one layout gives the text its lines and the box its size, both from the
# text's measured width (#422 H8: the box was estimated from the character count and capped at 360 px while the text
# was drawn unbounded, so the controls hint ran far past its border).
TOAST_LEFT = 20.0  # from the window's left edge; the box keeps the same margin from its right edge
TOAST_TOP = 110.0  # the first toast's top, down from the window's top (the next ones stack below it)
TOAST_PAD_X, TOAST_PAD_Y = 12.0, 6.0
TOAST_MIN_WIDTH, TOAST_MAX_WIDTH = 180.0, 640.0  # (a short message keeps its box; a long one wraps before 640 px)
TOAST_LINE_HEIGHT = 22.0  # the line pitch at text scale 1, as before; a taller font or text scale gets more
TOAST_FONT, TOAST_FONT_SIZE = "Consolas", 12.0  # (the defaults; config ui_theme.toast sets others: engine.ui_theme)
ELLIPSIS = "\u2026"  # ends the last Quest Log line that fits when more of its text doesn't
HUD_GAP = 6.0  # between a HUD box and what it keeps clear of (Studio's play bar, the open Quest Log)
# The HUD counter (config ``hud_counter``: gold...): "on_change" shows it this long after its value changes, then fades.
COUNTER_SHOW_S, COUNTER_FADE_S = 2.0, 0.5
COUNTER_ICON = 20.0  # the icon's square side, at text scale 1
KEYCAP_HEIGHT = 27.0  # the prompt's keycap at 14 pt (ui_theme.prompt.keycap; scaled by its font_size)


@dataclass(frozen=True, slots=True)
class HudCounter:
    """Config ``hud_counter``, read: which game-state counter, its icon (a project image path) and when it shows."""
    counter: str = "gold"
    icon: str | None = None
    show: str = "always"  # or "on_change"


def parse_hud_counter(raw: Any) -> HudCounter | None:
    """``hud_counter`` as a HudCounter (an object, its keys over the defaults: ``{}`` shows gold), None when off."""
    if not isinstance(raw, dict):
        return None
    counter = str(raw.get("counter") or "").strip() or "gold"
    icon = str(raw.get("icon") or "").strip() or None
    return HudCounter(counter, icon, "on_change" if raw.get("show") == "on_change" else "always")


class CounterFade:
    """How visible an "on_change" counter is: fully for COUNTER_SHOW_S after its value changes, then fading out over
    COUNTER_FADE_S. The first value seen (the game starting, a save loading into a fresh HUD) is not a change."""

    def __init__(self) -> None:
        self.value: float | None = None
        self.age = math.inf

    def tick(self, value: float, dt: float) -> float:
        """Advance by ``dt`` seconds with the counter now at ``value``; the alpha, 0..1."""
        self.age = 0.0 if self.value is not None and value != self.value else self.age + dt
        self.value = value
        if self.age <= COUNTER_SHOW_S:
            return 1.0
        return max(0.0, 1.0 - (self.age - COUNTER_SHOW_S) / COUNTER_FADE_S)


def format_counter(value: float) -> str:
    """A counter's value as the HUD writes it: whole numbers without a point (counters are floats)."""
    return str(int(value)) if float(value).is_integer() else f"{value:.1f}"


@dataclass(frozen=True, slots=True)
class ToastLayout:
    lines: tuple[str, ...]
    width: float  # the box, padding included
    height: float
    line_height: float


def _wrap(text: str, fits: Callable[[str], bool]) -> list[str]:
    """``text`` in lines that each ``fits``: broken where it has two spaces (between "Q: Quest Log" and "Tab:
    Inventory"), else between words, else, for a word too long on its own, between letters."""
    lines: list[str] = []

    def add(piece: str, sep: str) -> None:
        if lines and fits(f"{lines[-1]}{sep}{piece}"):
            lines[-1] = f"{lines[-1]}{sep}{piece}"
        else:
            lines.append(piece)

    for group in (g.strip() for g in text.split("  ") if g.strip()):
        if fits(group):
            add(group, "  ")
            continue
        for n, word in enumerate(group.split()):
            while len(word) > 1 and not fits(word):
                cut = next((i for i in range(len(word) - 1, 0, -1) if fits(word[:i])), 1)
                lines.append(word[:cut])
                word = word[cut:]
            add(word, "  " if n == 0 else " ")
    return lines or [text]


def layout_toast(text: str, *, measure: Callable[[str], float], line_height: float, max_width: float,
                 pad: tuple[float, float] = (TOAST_PAD_X, TOAST_PAD_Y)) -> ToastLayout:
    """The lines and box of a toast at most ``max_width`` wide (padding included): ``measure`` gives a line's width as
    the font draws it; ``pad`` is the text's distance from the box's sides and from its top and bottom."""
    pad_x, pad_y = pad
    # In whole pixels: a box edge between two pixels smears its outline over both.
    max_width, line_height = float(math.floor(max_width)), float(math.ceil(line_height))
    inner = max(1.0, max_width - 2 * pad_x)
    lines = tuple(_wrap(text, lambda s: measure(s) <= inner))
    text_width = math.ceil(max(measure(line) for line in lines) + 2 * pad_x)
    width = min(max_width, max(TOAST_MIN_WIDTH, float(text_width)))
    return ToastLayout(lines, width, len(lines) * line_height + 2 * pad_y, line_height)


@overload
def _faded(color: tuple[int, int, int, int], fade: float) -> tuple[int, int, int, int]: ...
@overload
def _faded(color: None, fade: float) -> None: ...
@overload
def _faded(color: tuple[int, int, int, int] | None, fade: float) -> tuple[int, int, int, int] | None: ...
def _faded(color: tuple[int, int, int, int] | None, fade: float) -> tuple[int, int, int, int] | None:
    """``color`` with its alpha times ``fade`` (None stays None: nothing drawn)."""
    return None if color is None else (color[0], color[1], color[2], int(round(color[3] * fade)))


def _box(window: Any, style: UiStyle, left: float, bottom: float, right: float, top: float, *, width: float,
         height: float, fill: Any, outline: Any, alpha: float = 1.0) -> None:
    """A game overlay's box: its theme frame (config ``ui_theme``) when it has one, else the plain box as always,
    filled then outlined (either None: not drawn)."""
    if game_theme.draw_panel(window, style, left, bottom, right, top, alpha=alpha):
        return
    if fill is not None:
        _draw_rectangle_filled(center_x=(left + right) / 2.0, center_y=(top + bottom) / 2.0, width=width,
                               height=height, color=fill)
    if outline is not None:
        _draw_tb_rectangle_outline(left, right, top, bottom, outline, style.outline_width)


_toast_cache: tuple[UiStyle | None, Any, Any, Any, UiStyle] = (None, None, None, None, UiStyle())  # (style, constants, result)


def _toast_style(window: Any) -> UiStyle:
    """The toasts' style (config ``ui_theme.toast``; the HUD counter's too). What the theme leaves unset of the font,
    its size and the first toast's top follows TOAST_FONT, TOAST_FONT_SIZE and TOAST_TOP as they are now: a game that
    reassigns them (before ui_theme it was the only way) gets what it got before."""
    global _toast_cache
    style = game_theme.style(window, "toast")
    cached = _toast_cache
    if cached[0] is style and cached[1] == TOAST_FONT and cached[2] == TOAST_FONT_SIZE and cached[3] == TOAST_TOP:
        return cached[4]  # (once a frame per toast: no new objects while nothing changed)
    engine: dict[str, Any] = {"font": TOAST_FONT, "font_size": TOAST_FONT_SIZE, "top": TOAST_TOP}
    changes = {key: value for key, value in engine.items() if key not in style.explicit and getattr(style, key) != value}
    result = replace(style, **changes) if changes else style
    _toast_cache = (style, TOAST_FONT, TOAST_FONT_SIZE, TOAST_TOP, result)
    return result


def _restyle(text: Any, font: Any, size: float, color: Any) -> None:
    """A Text an overlay keeps, in its theme's font, size and colour (only what differs is set: each set lays it out
    again). Called only for a project with a ``ui_theme``: without one these Texts are left exactly as made."""
    font = font if font is not None else _DEFAULT_FONT_NAME
    if text.font_name != font:
        text.font_name = font
    if text.font_size != size:
        text.font_size = size
    if tuple(text.color) != tuple(color):
        text.color = color


def _below(play_bar: Any, left: float, right: float, top: float) -> float:
    """``top``, or just under Studio's play bar (Stop, Flags, Menu; ``Studio.play_bar_rect``) when a play-test has it
    over ``left``..``right``: a small window, or a bar widened by the AI permissions, put it over the HP bar and the
    objective (#769)."""
    if play_bar is None or play_bar[2] <= left or play_bar[0] >= right:
        return top
    return min(top, float(play_bar[1]) - HUD_GAP)


if TYPE_CHECKING:  # pragma: no cover
    from arcade import Sprite

    from ..behaviours.health import Health
    from ..game import GameWindow
    from ..ui_toasts import ToastManager


def _collect_hud_history_entries(
    getter: Callable[[int], Any],
    *,
    limit: int,
    tag: str,
    source: str,
) -> list[Any]:
    try:
        return list(getter(limit))
    except (TypeError, ValueError):  # REASON: HUD history adapters should only fail on bad limit/coercion inputs
        _log_swallow(tag, source)
        return []


def _touched(entry: dict[str, Any]) -> int:
    """How recently a quest listing entry was progressed (higher: later; 0: unknown)."""
    value = entry.get("touched")
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _read_active_quest_entries(
    quest_manager: Any,
    *,
    once_key: str,
    context: str,
) -> list[Any] | None:
    try:
        entries = quest_manager.list_active_quests()
    except (AttributeError, KeyError, TypeError, ValueError):  # REASON: quest overlay fallbacks only expect quest state shape/coercion failures
        _log_swallow(once_key, context)
        return None
    return entries if isinstance(entries, list) else None


class InteractPromptOverlay(UIElement):
    def __init__(self, window: "GameWindow", *, provider: Any | None = None) -> None:
        super().__init__(window)
        self.provider = provider

    def draw(self) -> None:
        payload = None
        provider = self.provider
        has_provider = callable(provider)
        if provider is not None and has_provider:
            try:
                payload = provider(self.window)
            except _HUD_PROVIDER_EXCEPTIONS:
                _log_swallow("HUD-001", "engine.ui_overlays.hud.InteractPromptOverlay.draw provider")
                return
            if payload is None:
                return

        from ..interaction import get_interact_prompt  # noqa: PLC0415

        text = get_interact_prompt(self.window, payload if has_provider else None)
        if not text:
            return

        style = game_theme.style(self.window, "prompt")
        key, label = None, text
        if style.keycap:  # ("E: Interact: Chest" as the key E on a keycap, then "Interact: Chest")
            from ..interaction import get_interact_hint  # noqa: PLC0415

            hint = get_interact_hint(self.window)
            if hint and text.startswith(f"{hint}: "):
                key, label = hint, text[len(hint) + 2:]
        pad_x, pad_y = style.pad
        cap_height = KEYCAP_HEIGHT * style.font_size / 14.0
        height = 40.0
        if key is None and "font" not in style.explicit and "font_size" not in style.explicit:
            # The box grows to fit the label (the font is monospaced, ~10.5 px a character at 14 pt):
            # a fixed width let long names spill off the screen's left edge.
            width = max(220.0, len(text) * 10.5 + 2 * pad_x)
        else:  # (a theme's font, or a keycap: measured)
            text_width, line_height = game_theme.measure(self.window, label, style.font, style.font_size)
            cap_width = game_theme.measure(self.window, key, style.font, style.font_size)[0] + 16 if key else 0.0
            height = max(height, line_height + 2 * pad_y, cap_height + 2 * pad_y if key else 0.0)
            width = max(220.0, math.ceil(text_width + 2 * pad_x + (max(cap_height - 2, cap_width) + 10 if key else 0)))
        left = 20.0 if style.anchor != "bottom_center" else float((int(self.window.width) - int(width)) // 2)
        bottom = 150.0
        right = left + width
        top = bottom + height

        _box(self.window, style, left, bottom, right, top, width=width, height=height, fill=style.fill,
             outline=style.outline)

        font = {"font_name": style.font} if style.font is not None else {}
        if key is None:
            optional_arcade.arcade.draw_text(
                text,
                (left + right) / 2.0,
                (top + bottom) / 2.0,
                style.text,
                style.font_size,
                anchor_x="center",
                anchor_y="center",
                **font,
            )
            return
        cap = game_theme.draw_keycap(self.window, style, key, left + pad_x, (top + bottom - cap_height) / 2.0,
                                     cap_height, style.font_size)
        optional_arcade.arcade.draw_text(label, left + pad_x + cap + 10, (top + bottom) / 2.0, style.text,
                                         style.font_size, anchor_x="left", anchor_y="center", **font)


def compute_objective_tracker_lines(
    get_flag: Callable[[str, bool], bool],
    *,
    demo_complete_visible: bool = False,
) -> list[str]:
    if bool(demo_complete_visible):
        return []

    reached_cellar = bool(get_flag("demo.reached_cellar", False))
    if reached_cellar:
        return []

    lines: list[str] = []

    reached_interior = bool(get_flag("demo.reached_interior", False))
    objective_started = bool(get_flag("demo.objective_started", False))

    if reached_interior:
        lines.append("Objective: Find the cellar")
    elif objective_started:
        lines.append("Objective: Enter the cellar")

    upper_started = bool(get_flag("demo.objective_upper_started", False))
    if upper_started:
        reached_upper = bool(get_flag("demo.reached_upper_hall", False))
        lever_pulled = bool(get_flag("demo.upper_hall_lever_pulled", False))
        reached_vault = bool(get_flag("demo.reached_upper_hall_vault", False))
        if not reached_upper:
            lines.append("Optional: Visit the upper hall")
        elif not lever_pulled:
            lines.append("Optional: Pull the lever")
        elif not reached_vault:
            lines.append("Optional: Enter the vault")

    return lines[:2]


class ObjectiveTrackerOverlay(UIElement):
    def __init__(
        self,
        window: "GameWindow",
        *,
        provider: Callable[[Any], Sequence[str]] | None = None,
    ) -> None:
        super().__init__(window)
        self.provider = provider

    def draw(self) -> None:
        demo_complete_overlay = getattr(self.window, "demo_complete_overlay", None)
        if bool(getattr(demo_complete_overlay, "visible", False)):
            return

        lines: list[str] = []
        if callable(self.provider):
            try:
                value = self.provider(self.window)
            except _HUD_PROVIDER_EXCEPTIONS:
                _log_swallow("HUD-002", "engine.ui_overlays.hud.ObjectiveTrackerOverlay.draw provider")
                value = None
            if isinstance(value, (list, tuple)):
                lines = [str(line) for line in value if str(line)]
            elif isinstance(value, str):
                if value:
                    lines = [value]

        lines = lines[:2]
        if not lines:
            return

        max_len = max(len(line) for line in lines)
        width = min(520.0, max(260.0, 40.0 + (max_len * 7.5)))
        height = 22.0 + (len(lines) * 18.0)
        left = 20.0
        bottom = 200.0
        right = left + width
        top = bottom + height

        _draw_rectangle_filled(
            center_x=(left + right) / 2.0,
            center_y=(top + bottom) / 2.0,
            width=width,
            height=height,
            color=(0, 0, 0, 170),
        )
        _draw_tb_rectangle_outline(left, right, top, bottom, optional_arcade.arcade.color.SKY_BLUE, 2)

        y = top - 12.0
        for line in lines:
            optional_arcade.arcade.draw_text(
                line,
                left + 12.0,
                y,
                optional_arcade.arcade.color.WHITE,
                14,
                anchor_y="top",
                font_name=("Consolas", "Courier New", "Courier"),
            )
            y -= 18.0


class HealthBar(UIElement):
    """Simple bar rendered above a sprite that exposes a Health behaviour."""

    def __init__(self, window: "GameWindow", target: "Sprite") -> None:
        super().__init__(window)
        self.target = target
        self._health: Optional["Health"] = None

    def _ensure_health(self) -> None:
        if self._health is not None:
            return

        behaviours = getattr(self.target, "mesh_behaviours_runtime", [])
        if not behaviours:
            return

        from ..behaviours.health import Health

        for behaviour in behaviours:
            if isinstance(behaviour, Health):
                self._health = behaviour
                break

    def update(self, dt: float) -> None:  # noqa: D401 ARG002
        if getattr(self.target, "_sprite_list", None) is None:
            return
        if self._health is None:
            self._ensure_health()

    def draw(self) -> None:
        if getattr(self.target, "_sprite_list", None) is None:
            return

        if self._health is None:
            self._ensure_health()
        if self._health is None or self._health.max_hp <= 0:
            return

        hp = max(self._health.hp, 0.0)
        ratio = hp / self._health.max_hp if self._health.max_hp > 0 else 0.0
        if ratio <= 0.0:
            return

        sprite_width = getattr(self.target, "width", 32)
        bar_width = float(sprite_width)
        bar_height = 6.0

        x = float(self.target.center_x)
        top = getattr(self.target, "top", self.target.center_y + sprite_width / 2)
        y = float(top + 6.0)

        _draw_rectangle_filled(
            center_x=x,
            center_y=y,
            width=bar_width,
            height=bar_height,
            color=optional_arcade.arcade.color.BLACK,
        )

        filled_width = bar_width * ratio
        _draw_rectangle_filled(
            center_x=x - (bar_width - filled_width) / 2,
            center_y=y,
            width=filled_width,
            height=bar_height,
            color=optional_arcade.arcade.color.LIME_GREEN,
        )


class QuestLog(UIElement):
    """Side panel overlay that lists tracked quests and their objectives.

    Tracked = started (``quest_ui.get_active_quests``): active quests, and completed ones greyed with "Status:
    Complete"; quests not yet accepted aren't listed. The HUD's pinned objective shows the first active one only."""

    def __init__(self, window: "GameWindow") -> None:
        super().__init__(window)
        self._visible = False
        self._selection_index = 0
        self._title_text = optional_arcade.arcade.Text(
            text="Quest Log",
            x=0,
            y=0,
            color=optional_arcade.arcade.color.WHITE,
            font_size=20,
            anchor_y="top",
        )
        self._hint_text = optional_arcade.arcade.Text(
            text="Press Q to close",
            x=0,
            y=0,
            color=optional_arcade.arcade.color.LIGHT_GRAY,
            font_size=12,
            anchor_y="top",
        )
        self._probes: dict[tuple[float, Any], Any] = {}  # (font size, font) -> a Text that measures lines in it
        self._layouts: dict[tuple[str, float, float, Any], tuple[list[tuple[str, float]], float]] = {}
        self._ellipses: dict[tuple[str, float, float, Any], tuple[str, float]] = {}
        self._text_cache = TextCache()  # one Text a line drawn
        # What the last draw put on screen: (kind, line, left, top, width, height); kind "title:<n>" or "detail".
        self.drawn_lines: list[tuple[str, str, float, float, float, float]] = []
        self.drawn_panel: tuple[float, float, float, float] | None = None  # (left, bottom, right, top) last drawn

    def on_resize(self, width: int, height: int) -> None:  # noqa: ARG002
        """QuestLog computes layout per draw; no persistent cache to update."""
        return

    def is_visible(self) -> bool:
        return self._visible

    @property
    def blocks_input(self) -> bool:
        return self._visible

    def set_visible(self, value: bool) -> None:
        self._visible = bool(value)

    def close(self) -> None:
        self._visible = False

    def toggle(self) -> bool:
        self._visible = not self._visible
        if hasattr(self.window, "audio"):
            sound = "assets/sounds/ui_open.wav" if self._visible else "assets/sounds/ui_close.wav"
            self.window.audio.play_sound(sound)
        if self._visible:
            self._selection_index = 0
        return self._visible

    def update(self, dt: float) -> None:  # noqa: ARG002
        if not self._visible:
            return
        manager = getattr(self.window, "input", None)
        if manager is None:
            return
        if getattr(manager, "input_source", "keyboard_mouse") != "gamepad":
            return
        if manager.was_action_pressed("move_up"):
            self._move_selection(-1)
        if manager.was_action_pressed("move_down"):
            self._move_selection(1)
        if manager.was_action_pressed("toggle_help"):
            self.close()

    def on_key_press(self, key: int, modifiers: int = 0) -> bool:  # noqa: ARG002
        if not self._visible:
            return False
        if key in (optional_arcade.arcade.key.ESCAPE, optional_arcade.arcade.key.Q, optional_arcade.arcade.key.J):
            self.close()
            return True
        if key in (optional_arcade.arcade.key.UP, optional_arcade.arcade.key.W):
            self._move_selection(-1)
            return True
        if key in (optional_arcade.arcade.key.DOWN, optional_arcade.arcade.key.S):
            self._move_selection(1)
            return True
        return True

    def draw(self) -> None:
        if not self._visible:
            return

        entries = self._collect_entries()
        style = game_theme.style(self.window, "quest_log")
        font, size = style.font, style.font_size  # (the quests' titles; the heading 6 pt bigger, details 2 smaller)
        pad_x, pad_y = style.pad
        left, bottom, right, top = self.panel_rect()
        width, height = right - left, top - bottom
        self.drawn_panel = (left, bottom, right, top)  # (the box drawn here, from these same numbers)
        _box(self.window, style, left, bottom, right, top, width=width, height=height, fill=style.fill,
             outline=style.outline)

        if game_theme.configured(self.window):
            _restyle(self._title_text, font, size + 6, style.text)
            _restyle(self._hint_text, font, size - 2, style.text_dim)
        self._title_text.x = left + pad_x
        self._title_text.y = top - pad_y
        self._title_text.draw()
        self._hint_text.x = left + pad_x
        self._hint_text.y = bottom + (pad_y + 4.0)
        self._hint_text.draw()

        content_y = top - (pad_y + 32.0)
        padding = pad_x
        content_width = width - padding * 1.5
        floor = bottom + (pad_y + 20.0)  # (text stops above the "Press Q to close" hint)
        self.drawn_lines = []
        if not entries:
            self._draw_wrapped("No tracked quests yet.", left + padding, content_y, content_width, floor,
                               font_size=size - 1, color=style.text_dim, font=font)
            return

        left_width = max(180.0, content_width * 0.45)
        right_left = left + padding + left_width + 16.0
        right_width = right - right_left - padding
        entries = entries[:50]
        self._selection_index = selected_index = min(max(0, self._selection_index), max(0, len(entries) - 1))

        # The list starts at the first title that keeps the selected one in view (it doesn't scroll otherwise).
        heights = []
        for entry in entries[: selected_index + 1]:
            lines, pitch = self._layout(str(entry.get("title", "<quest>")), size, left_width, font)
            heights.append(len(lines) * pitch)
        first = 0
        while first < selected_index and sum(heights[first:]) > content_y - floor:
            first += 1
        if style.selected_fill is not None or style.selected_outline is not None:  # (behind the chosen quest)
            row_top = content_y - sum(heights[first:selected_index])
            row_bottom = max(floor, row_top - heights[selected_index])
            row = (left + padding - 6.0, row_bottom - 2.0, left + padding + left_width + 6.0, row_top + 2.0)
            _box(self.window, UiStyle(outline_width=style.outline_width), *row, width=row[2] - row[0],
                 height=row[3] - row[1], fill=style.selected_fill, outline=style.selected_outline)
        # (done quests: the theme's dim colour; grey without one)
        done_color = style.text_dim if "text_dim" in style.explicit else optional_arcade.arcade.color.GRAY
        y = content_y
        for idx in range(first, len(entries)):
            entry = entries[idx]
            title_color = style.accent if idx == selected_index else style.text
            if entry.get("completed"):
                title_color = done_color
            y = self._draw_wrapped(str(entry.get("title", "<quest>")), left + padding, y, left_width, floor,
                                   font_size=size, color=title_color, kind=f"title:{idx}", font=font)

        selected = entries[selected_index]
        detail_color = style.text_dim
        status = "Complete" if selected.get("completed") else "Active"
        objective = selected.get("current_objective") or selected.get("text") or "-"
        y = self._draw_wrapped(f"Status: {status}", right_left, content_y, right_width, floor,
                               font_size=size - 2, color=detail_color, kind="detail", font=font)
        self._draw_wrapped(f"Objective: {objective}", right_left, min(y, content_y - 20.0), right_width, floor,
                           font_size=size - 2, color=detail_color, kind="detail", font=font)

    def panel_rect(self) -> tuple[float, float, float, float]:
        """The panel's left, bottom, right and top edges in this window (toasts keep to its left while it's open)."""
        width = min(420.0, max(280.0, self.window.width * 0.4))
        left = self.window.width - width - 24.0
        return left, 72.0, left + width, 72.0 + max(220.0, self.window.height - 160.0)

    def _measure(self, line: str, size: float, font: Any = None) -> float:
        """``line``'s width in the Quest Log's font (None: the default) at ``size`` (text scale applied)."""
        probe = self._probes.get((size, font))
        if probe is None:
            probe = self._probes[(size, font)] = optional_arcade.arcade.Text(
                "Ag", 0, 0, font_size=size, **({"font_name": font} if font is not None else {}))
        probe.text = line
        return float(getattr(probe, "content_width", 0.6 * size * len(line)))

    def _layout(self, text: str, font_size: float, width: float,
                font: Any = None) -> tuple[list[tuple[str, float]], float]:
        """``text`` in lines no wider than ``width`` (each with its width), broken at its newlines too, and the line
        pitch: measured once in the font it is drawn in, at the text scale."""
        size = font_size * get_text_scale()
        key = (text, size, width, font)
        layout = self._layouts.get(key)
        if layout is None:
            self._measure("Ag", size, font)  # (the font's line height, whatever the probe measured last)
            pitch = float(getattr(self._probes[(size, font)], "content_height", 1.5 * size))
            lines = [line for part in text.split("\n")
                     for line in _wrap(part, lambda s: self._measure(s, size, font) <= width)]
            if len(self._layouts) > 128:
                self._layouts.clear()
            layout = self._layouts[key] = ([(line, self._measure(line, size, font)) for line in lines], pitch)
        return layout

    def _ellipsized(self, line: str, size: float, width: float, font: Any = None) -> tuple[str, float]:
        """``line`` shortened to end in an ellipsis within ``width``, and its width."""
        key = (line, size, width, font)
        cached = self._ellipses.get(key)
        if cached is None:
            cut = line.rstrip()
            while cut and self._measure(cut + ELLIPSIS, size, font) > width:
                cut = cut[:-1].rstrip()
            if len(self._ellipses) > 128:
                self._ellipses.clear()
            cached = self._ellipses[key] = (cut + ELLIPSIS, self._measure(cut + ELLIPSIS, size, font))
        return cached

    def _draw_wrapped(self, text: str, x: float, top: float, width: float, floor: float, *, font_size: float,
                      color: Any, kind: str = "text", font: Any = None) -> float:
        """Draw ``text`` from ``top`` down in lines no wider than ``width``, one cached Text a line (arcade's
        draw_text keeps one label for every call with the same font and width, and its ``multiline`` isn't part of
        that key, so a single-line call before it left a multiline one unwrapped). Lines that would reach below
        ``floor`` are left out, the last one kept ending in an ellipsis. Returns the top of the next line."""
        lines, pitch = self._layout(text, font_size, width, font)
        for n, (line, line_width) in enumerate(lines):
            if top - pitch < floor:
                break
            if n + 1 < len(lines) and top - 2 * pitch < floor:  # (the last line with room, and more to come)
                line, line_width = self._ellipsized(line, font_size * get_text_scale(), width, font)
            draw_text_cached(line, x, top, color=color, font_size=font_size, font_name=font, anchor_y="top",
                             cache=self._text_cache)
            self.drawn_lines.append((kind, line, x, top, line_width, pitch))
            top -= pitch
        return top

    def _collect_entries(self) -> list[dict[str, Any]]:
        from ..quest_ui import get_active_quests  # noqa: PLC0415

        entries: list[dict[str, Any]] = []
        for summary in get_active_quests(self.window):
            entries.append(
                {
                    "id": summary.quest_id,
                    "title": summary.title,
                    "current_objective": summary.current_objective,
                    "completed": bool(summary.is_complete),
                }
            )
        return entries

    def _move_selection(self, delta: int) -> None:
        entries = self._collect_entries()
        if not entries:
            self._selection_index = 0
            return
        next_index = self._selection_index + int(delta)
        if next_index < 0:
            next_index = 0
        if next_index >= len(entries):
            next_index = len(entries) - 1
        self._selection_index = next_index


@dataclass(slots=True)
class ToastQueue:
    current_text: str = ""
    _seconds_remaining: float = 0.0
    _queue: deque[tuple[str, float]] = field(default_factory=deque)

    def enqueue(self, message: str, *, seconds: float = 4.0) -> None:
        text = str(message or "").strip()
        if not text:
            return
        duration = float(seconds)
        if duration <= 0.0:
            duration = 0.1
        self._queue.append((text, duration))
        if not self.current_text:
            self._pop_next()

    def update(self, dt: float) -> None:
        if not self.current_text:
            if self._queue:
                self._pop_next()
            return
        self._seconds_remaining = max(0.0, self._seconds_remaining - float(dt))
        if self._seconds_remaining <= 0.0:
            self._pop_next()

    def _pop_next(self) -> None:
        if not self._queue:
            self.current_text = ""
            self._seconds_remaining = 0.0
            return
        text, duration = self._queue.popleft()
        self.current_text = text
        self._seconds_remaining = duration

    def clear(self) -> None:
        self._queue.clear()
        self.current_text = ""
        self._seconds_remaining = 0.0


class PlayerHUD(UIElement):
    """Heads-up display for the player (Health, etc)."""

    def __init__(self, window: "GameWindow") -> None:
        super().__init__(window)
        from ..ui_toasts import ToastManager  # noqa: PLC0415

        self._toast_manager: ToastManager = ToastManager()
        self._toast_layouts: dict[tuple[Any, ...], ToastLayout] = {}
        self._hud_frame: int = 0
        self._latest_view_model: HudViewModel | None = None
        self._counter_fade = CounterFade()
        self._counter_player: Any = None  # (whose game the fade watches: a new player sprite = a room load, a new game)
        self._counter_alpha = 0.0  # (the HUD counter's, set each update: 1 for "always")
        # What the last draw put on screen: kind ("hp", "objective", "counter", "toast:<n>") -> (text, left, bottom, right, top).
        self.drawn: dict[str, tuple[str, float, float, float, float]] = {}
        self._health_text = optional_arcade.arcade.Text(
            text="",
            x=20,
            y=window.height - 20,
            color=optional_arcade.arcade.color.WHITE,
            font_size=14,
            anchor_y="top",
        )
        self._xp_text = optional_arcade.arcade.Text(
            text="",
            x=20,
            y=self.window.height - 60,
            color=optional_arcade.arcade.color.WHITE,
            font_size=12,
            anchor_y="top",
        )
        self._level_text = optional_arcade.arcade.Text(
            text="",
            x=20,
            y=self.window.height - 80,
            color=optional_arcade.arcade.color.WHITE,
            font_size=12,
            anchor_y="top",
        )
        self._quest_text = optional_arcade.arcade.Text(
            text="",
            x=self.window.width - 20,
            y=self.window.height - 20,
            color=optional_arcade.arcade.color.YELLOW,
            font_size=12,
            anchor_x="right",
            anchor_y="top",
            multiline=True,
            width=300
        )

    def clear_toasts(self) -> None:
        self._toast_manager.clear()

    @staticmethod
    def build_pinned_objective_text(quest_manager: Any, *, max_chars: int = 220) -> str | None:
        if quest_manager is None or not hasattr(quest_manager, "list_active_quests"):
            return None
        entries = _read_active_quest_entries(
            quest_manager,
            once_key="ui_pinned_objective",
            context="Error reading active quests for pinned objective",
        )
        if not entries:
            return None

        # An active quest's, or none: the listing has every quest, not yet accepted and completed ones too, and
        # falling back to any of them showed an objective before its quest was accepted and after it was done (#768).
        # Of the active ones, the one progressed last (``touched``), so a quest left hanging doesn't hide the story's
        # next (#799); with none touched (a save from before), the first.
        active = [entry for entry in entries if isinstance(entry, dict) and not entry.get("completed")
                  and str(entry.get("status") or "").strip().lower() in {"active", "in_progress", "started"}]
        if not active:
            return None
        picked = max(active, key=_touched)  # (max keeps the first of equals)

        stage_title = str(picked.get("stage_title") or "").strip()
        stage_text = str(picked.get("stage_text") or picked.get("description") or "").strip()
        if not stage_title:
            stage_title = str(picked.get("title") or "Objective").strip() or "Objective"

        stage_text = " ".join(stage_text.split())
        if stage_text and len(stage_text) > max_chars:
            stage_text = stage_text[: max(0, max_chars - 3)].rstrip() + "..."

        if stage_text:
            return f"Objective: {stage_title}\n{stage_text}"
        return f"Objective: {stage_title}"

    @staticmethod
    def maybe_show_quest_log_hint(window: Any, quest_manager: Any = None, scene_id: str | None = None) -> str | None:
        """
        Return the quest log hint text if it should be shown now, otherwise None.

        Persists the shown state via the game state's flags when available.
        """
        flag_name = "hint_shown_quest_log"
        getter = getattr(window, "get_flag", None)
        if callable(getter) and getter(flag_name, False):
            return None
        if getattr(window, "_mesh_hint_shown_quest_log", False):
            return None

        qm = quest_manager or getattr(window, "quest_manager", None)
        if qm is None:
            gs = getattr(window, "game_state_controller", None)
            qm = getattr(gs, "quest_manager", None) if gs is not None else None

        if qm is None:
            return None

        entries = _read_active_quest_entries(
            qm,
            once_key="ui_quest_log_hint",
            context="Error reading active quests for quest log hint",
        )
        if entries is None:
            return None
        active_statuses = {"active", "in_progress", "started"}
        has_active = False
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            status = str(entry.get("status") or "").strip().lower()
            if status in active_statuses:
                has_active = True
                break
        if not has_active:
            return None

        hint = "Press Q to open Quest Log"
        setter = getattr(window, "set_flag", None)
        if callable(setter):
            setter(flag_name, True)
        else:
            setattr(window, "_mesh_hint_shown_quest_log", True)
        return hint

    @staticmethod
    def maybe_show_controls_hint(window: Any, *, scene_id: str | None = None) -> str | None:
        """
        Return a one-time controls hint banner for hub scenes, otherwise None.

        Persists the shown state via the game state's flags when available.
        """
        if getattr(window, "studio", None) is not None:
            return None  # a Studio play-test: these keys (F2 editor, I inspector...) are not that game's
        flag_name = "hint_shown_controls"
        getter = getattr(window, "get_flag", None)
        if callable(getter) and getter(flag_name, False):
            return None
        if getattr(window, "_mesh_hint_shown_controls", False):
            return None

        sid = scene_id or getattr(getattr(window, "scene_controller", None), "current_scene_path", None)
        sid_text = str(sid or "").replace("\\", "/")

        cfg = getattr(window, "engine_config", None)
        hub_scene = getattr(cfg, "start_scene", None) if cfg is not None else None
        hub_text = str(hub_scene or "").replace("\\", "/")
        if hub_text:
            if sid_text != hub_text:
                return None
        else:
            filename = sid_text.rsplit("/", 1)[-1].lower()
            if "hub" not in filename:
                return None

        hint = "Q: Quest Log  Tab: Inventory  I: Inspector  C: Character  H: Help"
        setter = getattr(window, "set_flag", None)
        if callable(setter):
            setter(flag_name, True)
        else:
            setattr(window, "_mesh_hint_shown_controls", True)
        return hint

    def enqueue_toast(self, message: str, *, seconds: float = 4.0) -> None:
        self._toast_manager.push_toast(message, ttl_s=seconds)

    def active_toasts(self) -> list[str]:
        """The messages showing now."""
        return self._toast_manager.get_active_toasts()

    def update(self, dt: float) -> None:
        self._hud_frame += 1
        self._toast_manager.tick(float(dt))
        self._update_counter(float(dt))

        if getattr(getattr(self.window, "editor_controller", None), "active", False):
            return

        hint = self.maybe_show_quest_log_hint(
            self.window,
            quest_manager=getattr(self.window, "quest_manager", None),
            scene_id=getattr(getattr(self.window, "scene_controller", None), "current_scene_path", None),
        )
        if hint:
            self.enqueue_toast(hint, seconds=4.0)

    def draw(self) -> None:
        self.drawn = {}
        if getattr(getattr(self.window, "editor_controller", None), "active", False):
            return
        self._draw_stats()
        self._draw_counter()
        # Toasts ("Game saved", ...) show even for a player without health stats, as in most Studio games.
        self._draw_toasts()

    def _counter_config(self) -> HudCounter | None:
        return parse_hud_counter(getattr(getattr(self.window, "engine_config", None), "hud_counter", None))

    def _update_counter(self, dt: float) -> None:
        config = self._counter_config()
        get_counter = getattr(self.window, "get_counter", None)
        if config is None or not callable(get_counter):
            self._counter_alpha = 0.0
            return
        player = find_player(self.window)
        if player is not self._counter_player:  # (every room load builds its player anew: New Game, a load, Play, a
            self._counter_player = player  # door; the gold it starts with is no change, so nothing flashes)
            self._counter_fade = CounterFade()
        alpha = self._counter_fade.tick(float(get_counter(config.counter, 0.0)), dt)
        self._counter_alpha = 1.0 if config.show == "always" else alpha

    def _draw_counter(self) -> None:
        """The HUD counter (config ``hud_counter``): its icon and value in a toast-styled box at the top right, below
        the objective (and Studio's play bar). Only in a room with a player; hidden while the Quest Log is open."""
        config = self._counter_config()
        if config is None:  # (off: nothing of the counter's is read)
            return
        fade = self._counter_alpha
        if fade <= 0.0 or self._counter_fade.value is None or find_player(self.window) is None:
            return
        is_visible = getattr(getattr(self.window, "ui_controller", None), "is_quest_log_visible", None)
        if callable(is_visible) and is_visible():
            return
        text = format_counter(self._counter_fade.value)
        scale = get_text_scale()
        icon = None
        if config.icon:
            assets = getattr(self.window, "assets", None)
            icon = assets.get_texture(config.icon) if assets is not None else None
        icon_side = COUNTER_ICON * scale if icon is not None else 0.0
        style = _toast_style(self.window)  # (the counter is drawn as a toast: ui_theme.toast)
        pad_x, pad_y = style.pad
        layout = self.toast_layout(text)  # (measured in the toasts' font)
        width = layout.width + (icon_side + pad_x / 2 if icon is not None else 0.0)
        height = max(layout.height, icon_side + 2 * pad_y)
        right = float(self.window.width) - 20.0
        left = right - width
        objective = self.drawn.get("objective")
        if objective is not None and objective[1] < right and objective[3] > left:
            top = objective[2] - HUD_GAP
        else:
            rect_of = getattr(getattr(self.window, "studio", None), "play_bar_rect", None)
            top = _below(rect_of() if callable(rect_of) else None, left, right, float(self.window.height) - 20.0)
        bottom = top - height
        _box(self.window, style, left, bottom, right, top, width=width, height=height, fill=_faded(style.fill, fade),
             outline=_faded(style.outline, fade), alpha=fade)  # (the outline fades with the box)
        x = left + pad_x
        if icon is not None:
            optional_arcade.draw_texture_rect_compat(x + icon_side / 2.0, (top + bottom) / 2.0, icon_side, icon_side,
                                                     icon, alpha=int(round(255 * fade)), pixelated=True)
            x += icon_side + pad_x / 2
        draw_text_cached(text, x, (top + bottom) / 2.0, color=_faded(style.text, fade),
                         font_size=style.font_size, anchor_y="center", font_name=style.font,
                         cache=getattr(self.window, "text_cache", None))
        self.drawn["counter"] = (text, left, bottom, right, top)

    def toast_layout(self, text: str) -> ToastLayout:
        """``text``'s toast in this window, now: its lines measured in the font it is drawn in (at the text scale),
        the box as wide as the widest line plus padding, never wider than the window less a margin each side."""
        from ..text_draw import get_text_scale  # noqa: PLC0415

        scale = get_text_scale()
        style = _toast_style(self.window)
        max_width = min(TOAST_MAX_WIDTH, float(self.window.width) - 2 * TOAST_LEFT)
        log = getattr(getattr(self.window, "ui_controller", None), "quest_log", None)
        if log is not None and log.is_visible():  # (wrapped to the open Quest Log's left, not run under it)
            max_width = min(max_width, log.panel_rect()[0] - HUD_GAP - TOAST_LEFT)
        objective = self.drawn.get("objective")  # (this frame's: a long one reaches down past the toasts' top)
        if objective is not None and objective[2] < float(self.window.height) - style.top:
            max_width = min(max_width, objective[1] - HUD_GAP - TOAST_LEFT)
        key = (text, max_width, scale, style.font, style.font_size, style.pad)
        layout = self._toast_layouts.get(key)
        if layout is None:
            text_class = getattr(optional_arcade.arcade, "Text", None)
            if text_class is None:  # (a stand-in arcade, no fonts: the old estimate)
                def measure(line: str) -> float:
                    return 7.5 * scale * len(line)
                pitch = TOAST_LINE_HEIGHT * scale
            else:
                probe = text_class("Ag", 0, 0, font_size=style.font_size * scale,
                                   **({"font_name": style.font} if style.font is not None else {}))

                def measure(line: str) -> float:
                    probe.text = line
                    return float(probe.content_width)
                pitch = max(TOAST_LINE_HEIGHT * scale, float(probe.content_height))
            if len(self._toast_layouts) > 64:
                self._toast_layouts.clear()
            layout = self._toast_layouts[key] = layout_toast(text, measure=measure, line_height=pitch,
                                                             max_width=max_width, pad=style.pad)
        return layout

    def _draw_toasts(self) -> None:
        toasts = self._toast_manager.get_active_entries()
        if toasts:
            from ..text_draw import draw_text_cached  # noqa: PLC0415

            style = _toast_style(self.window)
            top = self.window.height - style.top
            cache = getattr(self.window, "text_cache", None)
            for index, (toast_text, alpha) in enumerate(toasts):
                if not toast_text:
                    continue
                fade = max(0.0, min(1.0, float(alpha)))
                if fade <= 0.0:
                    continue
                layout = self.toast_layout(toast_text)
                left, right, bottom = TOAST_LEFT, TOAST_LEFT + layout.width, top - layout.height
                self.drawn[f"toast:{index}"] = (toast_text, left, bottom, right, top)
                # (the plain box's outline never faded; a frame fades with the text)
                _box(self.window, style, left, bottom, right, top, width=layout.width, height=layout.height,
                     fill=_faded(style.fill, fade), outline=style.outline, alpha=fade)
                for n, line in enumerate(layout.lines):
                    draw_text_cached(
                        line,
                        left + style.pad[0],
                        top - style.pad[1] - n * layout.line_height,
                        color=_faded(style.text, fade),
                        font_size=style.font_size,
                        anchor_y="top",
                        font_name=style.font,
                        cache=cache,
                    )
                top = bottom - 6.0

    def _draw_objective(self, play_bar: Any) -> None:
        """The pinned objective, at the top right (below the play bar in Studio); hidden while the quest log shows."""
        cfg = getattr(self.window, "engine_config", None)
        if cfg is not None and not getattr(cfg, "hud_show_objective", True):
            return
        is_visible = getattr(getattr(self.window, "ui_controller", None), "is_quest_log_visible", None)
        if callable(is_visible) and is_visible():
            return
        objective = self.build_pinned_objective_text(getattr(self.window, "quest_manager", None))
        if not objective:
            return
        style = game_theme.style(self.window, "objective")
        text = self._quest_text
        if game_theme.configured(self.window):
            _restyle(text, style.font, style.font_size, style.text)
        boxed = style.frame is not None or style.fill is not None or style.outline is not None  # (none by default)
        pad_x, pad_y = style.pad if boxed else (0.0, 0.0)
        text.text = objective
        text.x = self.window.width - 20.0 - pad_x  # (its 300 px box's right edge: the lines start at its left)
        left = float(getattr(text, "left", text.x - 300.0))  # (a stand-in arcade's Text: the box)
        right = left + float(getattr(text, "content_width", 300.0))
        if not boxed:
            text.y = _below(play_bar, left, right, self.window.height - 20.0)
            text.draw()
            bottom = text.y - float(getattr(text, "content_height", 0.0))
            self.drawn["objective"] = (objective, left, bottom, right, text.y)
            return
        left, right = left - pad_x, right + pad_x
        top = _below(play_bar, left, right, self.window.height - 20.0)
        text.y = top - pad_y
        bottom = text.y - float(getattr(text, "content_height", 0.0)) - pad_y
        _box(self.window, style, left, bottom, right, top, width=right - left, height=top - bottom, fill=style.fill,
             outline=style.outline)
        text.draw()
        self.drawn["objective"] = (objective, left, bottom, right, top)

    def _draw_stats(self) -> None:
        player = find_player(self.window)
        if player is None:
            self._latest_view_model = None
            return

        self._latest_view_model = build_hud_view_model(
            player,
            self._collect_hud_history(limit=200),
            now_frame_or_time=float(self._hud_frame),
        )
        health_state = self._latest_view_model.health_state
        rect_of = getattr(getattr(self.window, "studio", None), "play_bar_rect", None)
        play_bar = rect_of() if callable(rect_of) else None  # (once a frame: it lays the bar out)
        if health_state.max_hp <= 0:
            self._draw_objective(play_bar)  # (a player without Health still has quests, #806 E19)
            return

        style = game_theme.style(self.window, "hud")
        themed = game_theme.configured(self.window)
        frame = style.bar_frame  # (config ui_theme.hud.bar_frame: around each bar, its slice outside the bar)
        # Draw Health Bar
        bar_x = 20
        bar_width = 200
        bar_height = 20
        edge = frame.slice if frame is not None else (2, 2, 2, 2)  # (its border: left, right, top, bottom)
        bar_y = _below(play_bar, bar_x - edge[0], bar_x + bar_width + edge[1], self.window.height - 28) - edge[2]

        ratio = max(0.0, min(1.0, health_state.hp / health_state.max_hp)) if health_state.max_hp > 0 else 0
        if frame is not None:
            game_theme.draw_bar(self.window, frame, bar_x, bar_y - bar_height, bar_width, bar_height, ratio,
                                style.hp_fill, style.fill)
        else:
            if style.fill is not None:  # (null: no background)
                _draw_rectangle_filled(
                    center_x=bar_x + bar_width / 2,
                    center_y=bar_y - bar_height / 2,
                    width=bar_width + 4,
                    height=bar_height + 4,
                    color=style.fill
                )

            # Fill
            if ratio > 0:
                fill_width = bar_width * ratio
                _draw_rectangle_filled(
                    center_x=bar_x + fill_width / 2,
                    center_y=bar_y - bar_height / 2,
                    width=fill_width,
                    height=bar_height,
                    color=style.hp_fill
                )

        # Text overlay
        if themed:
            _restyle(self._health_text, style.font, style.font_size, style.text)
        self._health_text.text = f"{int(health_state.hp)} / {int(health_state.max_hp)}"
        self._health_text.x = bar_x + bar_width / 2
        self._health_text.y = bar_y - bar_height / 2
        self._health_text.anchor_x = "center"
        self._health_text.anchor_y = "center"
        self._health_text.draw()
        self.drawn["hp"] = (self._health_text.text, bar_x - edge[0], bar_y - bar_height - edge[3],
                            bar_x + bar_width + edge[1], bar_y + edge[2])

        self._draw_objective(play_bar)

        cfg = getattr(self.window, "engine_config", None)
        if cfg is not None and not getattr(cfg, "hud_show_xp_bar", True):
            return

        gs = getattr(self.window, "game_state_controller", None)
        if gs is None:
            return

        stats = gs.get_player_stats()
        xp = float(stats.get("xp", 0) or 0)
        xp_to_next = float(stats.get("xp_to_next", 0) or 0)
        xp_needed = max(1.0, xp + max(0.0, xp_to_next))
        xp_ratio = max(0.0, min(1.0, xp / xp_needed))

        xp_bar_width = 200
        xp_bar_height = 10
        xp_bar_x = 20
        # (the frames 9 px apart, as the plain bars' 2 and 1 px borders are)
        xp_bar_y = bar_y - bar_height - (12 if frame is None else edge[3] + 9 + edge[2])

        if frame is not None:
            game_theme.draw_bar(self.window, frame, xp_bar_x, xp_bar_y - xp_bar_height, xp_bar_width, xp_bar_height,
                                xp_ratio, style.xp_fill, style.fill)
        else:
            if style.fill is not None:  # (null: no background)
                _draw_rectangle_filled(
                    center_x=xp_bar_x + xp_bar_width / 2,
                    center_y=xp_bar_y - xp_bar_height / 2,
                    width=xp_bar_width + 2,
                    height=xp_bar_height + 2,
                    color=style.fill,
                )
            if xp_ratio > 0:
                fill_width = xp_bar_width * xp_ratio
                _draw_rectangle_filled(
                    center_x=xp_bar_x + fill_width / 2,
                    center_y=xp_bar_y - xp_bar_height / 2,
                    width=fill_width,
                    height=xp_bar_height,
                    color=style.xp_fill,
                )
        if themed:
            _restyle(self._xp_text, style.font, style.font_size - 2, style.text)
            _restyle(self._level_text, style.font, style.font_size - 2, style.text)
        self._xp_text.text = f"XP: {int(xp)}/{int(xp_needed)}"
        self._xp_text.x = xp_bar_x + xp_bar_width / 2
        self._xp_text.y = xp_bar_y - xp_bar_height / 2
        self._xp_text.anchor_x = "center"
        self._xp_text.anchor_y = "center"
        self._xp_text.draw()

        self._level_text.text = f"Lv {int(stats.get('level', 1))}"
        self._level_text.x = xp_bar_x + xp_bar_width + (12 if frame is None else edge[1] + 11)
        self._level_text.y = xp_bar_y - xp_bar_height / 2
        self._level_text.anchor_x = "left"
        self._level_text.anchor_y = "center"
        self._level_text.draw()

    def get_hud_view_model(self) -> HudViewModel | None:
        return self._latest_view_model

    def _collect_hud_history(self, *, limit: int) -> tuple[Any, ...]:
        gameplay_history: list[Any] = []
        gameplay_bus = getattr(self.window, "gameplay_event_bus", None)
        gameplay_getter = getattr(gameplay_bus, "get_history", None) if gameplay_bus is not None else None
        if callable(gameplay_getter):
            gameplay_history = _collect_hud_history_entries(
                gameplay_getter,
                limit=limit,
                tag="HUD-003",
                source="engine.ui_overlays.hud.PlayerHUD._collect_hud_history gameplay_history",
            )

        mesh_history: list[Any] = []
        event_bus = getattr(self.window, "event_bus", None)
        mesh_getter = getattr(event_bus, "get_recent_events", None) if event_bus is not None else None
        if callable(mesh_getter):
            mesh_history = _collect_hud_history_entries(
                mesh_getter,
                limit=limit,
                tag="HUD-004",
                source="engine.ui_overlays.hud.PlayerHUD._collect_hud_history mesh_history",
            )

        return tuple(merge_event_histories(gameplay_history, mesh_history))


def maybe_enqueue_controls_hint_toast(
    window: Any,
    *,
    scene_id: str | None = None,
    seconds: float = 4.0,
) -> bool:
    hud = getattr(window, "player_hud", None)
    enqueue = getattr(hud, "enqueue_toast", None) if hud is not None else None
    if not callable(enqueue):
        return False
    hint = PlayerHUD.maybe_show_controls_hint(window, scene_id=scene_id)
    if not hint:
        return False
    enqueue(hint, seconds=float(seconds))
    return True


def maybe_enqueue_quest_progress_toast(
    window: Any,
    quest_manager: Any = None,
    *,
    seconds: float = 4.0,
) -> bool:
    hud = getattr(window, "player_hud", None)
    enqueue = getattr(hud, "enqueue_toast", None) if hud is not None else None
    if not callable(enqueue):
        return False

    qm = quest_manager or getattr(window, "quest_manager", None)
    if qm is None:
        gs = getattr(window, "game_state_controller", None)
        qm = getattr(gs, "quest_manager", None) if gs is not None else None

    if qm is None:
        return False

    entries = _read_active_quest_entries(
        qm,
        once_key="ui_quest_progress_toast",
        context="Error reading active quests for progress toast",
    )
    if entries is None:
        return False

    key = "hud_last_quest_progress"
    get_var = getattr(window, "get_var", None)
    set_var = getattr(window, "set_var", None)
    if not callable(get_var) or not callable(set_var):
        gs = getattr(window, "game_state_controller", None)
        get_var = getattr(gs, "get_var", None) if gs is not None else None
        set_var = getattr(gs, "set_var", None) if gs is not None else None

    last_map = get_var(key, {}) if callable(get_var) else {}
    if not isinstance(last_map, dict):
        last_map = {}
    new_map = dict(last_map)

    active_statuses = {"active", "in_progress", "started"}
    interesting_statuses = set(active_statuses) | {"completed"}
    did_toast = False
    # Deterministic toast ordering: emit completion toasts before new objective/start toasts
    # so chained quests (complete -> next quest starts on same event) read naturally regardless
    # of quest definition ordering.
    ordered_entries = sorted(
        entries,
        key=lambda e: 0 if isinstance(e, dict) and (e.get("completed") or str(e.get("status") or "").lower() == "completed") else 1,
    )

    for entry in ordered_entries:
        if not isinstance(entry, dict):
            continue
        quest_id = str(entry.get("id") or "").strip()
        if not quest_id:
            continue
        status = str(entry.get("status") or "").strip().lower()
        if status not in interesting_statuses:
            continue

        stage_id_raw = entry.get("stage_id") or entry.get("current_stage") or entry.get("awaiting_stage")
        stage_id = str(stage_id_raw).strip() if stage_id_raw is not None else None
        completed = bool(entry.get("completed")) or status == "completed"

        previous = last_map.get(quest_id)
        prev_completed = bool(previous.get("completed")) if isinstance(previous, dict) else False
        prev_stage_id = (
            str(previous.get("stage_id")).strip()
            if isinstance(previous, dict) and previous.get("stage_id") is not None
            else None
        )

        quest_title = str(entry.get("title") or quest_id).strip() or quest_id
        stage_title = str(entry.get("stage_title") or "").strip()
        complete_toast = entry.get("complete_toast")

        if completed:
            if previous is not None and not prev_completed:
                if isinstance(complete_toast, str) and complete_toast.strip():
                    enqueue(complete_toast.strip(), seconds=float(seconds))
                else:
                    enqueue(f"Quest complete: {quest_title}", seconds=float(seconds))
                did_toast = True
        elif status in active_statuses:
            if stage_title and (previous is None or stage_id != prev_stage_id):
                start_toast = entry.get("start_toast")
                if previous is None and isinstance(start_toast, str) and start_toast.strip():
                    enqueue(start_toast.strip(), seconds=float(seconds))
                else:
                    enqueue(f"Objective updated: {stage_title}", seconds=float(seconds))
                did_toast = True

        new_map[quest_id] = {"stage_id": stage_id, "completed": completed}

    if new_map != last_map and callable(set_var):
        set_var(key, new_map)
    return did_toast


def maybe_auto_open_quest_log(window: Any, quest_manager: Any = None) -> bool:
    """
    Auto-open the Quest Log once when the first quest becomes active.

    Uses the same action dispatch path as pressing Q ("show_quests").
    Persists the shown state via the game state's flags when available.
    """
    engine_config = getattr(window, "engine_config", None)
    if not bool(getattr(engine_config, "auto_open_quest_log", False)):
        return False

    flag_name = "auto_opened_quest_log"
    getter = getattr(window, "get_flag", None)
    if callable(getter) and getter(flag_name, False):
        return False
    if getattr(window, "_mesh_auto_opened_quest_log", False):
        return False

    is_visible = getattr(window, "is_quest_log_visible", None)
    if callable(is_visible) and is_visible():
        setter = getattr(window, "set_flag", None)
        if callable(setter):
            setter(flag_name, True)
        else:
            setattr(window, "_mesh_auto_opened_quest_log", True)
        return False

    qm = quest_manager or getattr(window, "quest_manager", None)
    if qm is None:
        gs = getattr(window, "game_state_controller", None)
        qm = getattr(gs, "quest_manager", None) if gs is not None else None

    if qm is None:
        return False

    entries = _read_active_quest_entries(
        qm,
        once_key="ui_auto_open_quest_log",
        context="Error reading active quests for auto-open",
    )
    if entries is None:
        return False
    if not isinstance(entries, list) or not entries:
        return False

    active_statuses = {"active", "in_progress", "started"}
    has_active = False
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        status = str(entry.get("status") or "").strip().lower()
        if status in active_statuses and not bool(entry.get("completed")):
            has_active = True
            break
    if not has_active:
        return False

    from ..actions import dispatch_action  # noqa: PLC0415

    if not dispatch_action(window, "show_quests"):
        return False

    setter = getattr(window, "set_flag", None)
    if callable(setter):
        setter(flag_name, True)
    else:
        setattr(window, "_mesh_auto_opened_quest_log", True)
    return True


def _boss_toast_scene_store(window: Any, scene_id: str | None) -> tuple[set[str], str]:
    sid = str(scene_id or "").strip() or "<unknown>"
    prev = getattr(window, "_mesh_boss_toast_scene_id", None)
    if prev != sid:
        setattr(window, "_mesh_boss_toast_scene_id", sid)
        setattr(window, "_mesh_boss_toast_seen", set())
    store = getattr(window, "_mesh_boss_toast_seen", None)
    if not isinstance(store, set):
        store = set()
        setattr(window, "_mesh_boss_toast_seen", store)
    return store, sid


def _boss_toast_entity_id(entity: Any, payload: dict[str, Any]) -> str:
    for key in ("id", "entity_id", "mesh_id", "uuid", "guid", "mesh_name", "prefab_id", "name"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, (int, float)):
            return str(value)
    for attr_key in ("id", "entity_id", "mesh_id"):
        attr = getattr(entity, attr_key, None)
        if isinstance(attr, str) and attr.strip():
            return attr.strip()
        if isinstance(attr, (int, float)):
            return str(attr)
    attr = getattr(entity, "mesh_name", None)
    if isinstance(attr, str) and attr.strip():
        return attr.strip()
    return "boss"


def maybe_enqueue_boss_spawn_toast(
    window: Any,
    entity_dict_or_resolved: Any,
    scene_id: str | None,
    *,
    seconds: float = 3.0,
) -> bool:
    """Enqueue a one-time per boss per scene-load spawn toast."""

    hud = getattr(window, "player_hud", None)
    enqueue = getattr(hud, "enqueue_toast", None) if hud is not None else None
    if not callable(enqueue):
        return False

    payload = getattr(entity_dict_or_resolved, "mesh_entity_data", None) if entity_dict_or_resolved is not None else None
    if not isinstance(payload, dict):
        payload = entity_dict_or_resolved if isinstance(entity_dict_or_resolved, dict) else None
    if payload is None:
        return False

    from ..elite_labeling import is_boss_entity  # noqa: PLC0415

    if not is_boss_entity(payload):
        return False

    store, sid = _boss_toast_scene_store(window, scene_id)
    boss_id = _boss_toast_entity_id(entity_dict_or_resolved, payload)
    key = f"boss_toast_spawned:{sid}:{boss_id}"
    if key in store:
        return False
    store.add(key)

    name = str(payload.get("name") or getattr(entity_dict_or_resolved, "mesh_name", "") or "Boss").strip() or "Boss"
    enqueue(f"BOSS: {name}", seconds=float(seconds))
    return True


def maybe_enqueue_boss_defeat_toast(
    window: Any,
    entity_name_or_resolved: Any,
    scene_id: str | None,
    *,
    seconds: float = 3.0,
) -> bool:
    """Enqueue a one-time per boss per scene-load defeat toast."""

    hud = getattr(window, "player_hud", None)
    enqueue = getattr(hud, "enqueue_toast", None) if hud is not None else None
    if not callable(enqueue):
        return False

    payload = getattr(entity_name_or_resolved, "mesh_entity_data", None) if entity_name_or_resolved is not None else None
    if not isinstance(payload, dict):
        payload = entity_name_or_resolved if isinstance(entity_name_or_resolved, dict) else None
    if payload is None:
        return False

    from ..elite_labeling import is_boss_entity  # noqa: PLC0415

    if not is_boss_entity(payload):
        return False

    store, sid = _boss_toast_scene_store(window, scene_id)
    boss_id = _boss_toast_entity_id(entity_name_or_resolved, payload)
    key = f"boss_toast_defeated:{sid}:{boss_id}"
    if key in store:
        return False
    store.add(key)

    name = str(payload.get("name") or getattr(entity_name_or_resolved, "mesh_name", "") or "Boss").strip() or "Boss"
    enqueue("Boss defeated!", seconds=float(seconds))
    return True


def maybe_enqueue_miniboss_spawn_toast(
    window: Any,
    entity_dict_or_resolved: Any,
    scene_id: str | None,
    *,
    seconds: float = 3.0,
) -> bool:
    """Enqueue a one-time per mini-boss per scene-load spawn toast."""

    hud = getattr(window, "player_hud", None)
    enqueue = getattr(hud, "enqueue_toast", None) if hud is not None else None
    if not callable(enqueue):
        return False

    payload = getattr(entity_dict_or_resolved, "mesh_entity_data", None) if entity_dict_or_resolved is not None else None
    if not isinstance(payload, dict):
        payload = entity_dict_or_resolved if isinstance(entity_dict_or_resolved, dict) else None
    if payload is None:
        return False

    from ..elite_labeling import is_boss_entity, is_mini_boss_entity  # noqa: PLC0415

    if is_boss_entity(payload):
        return False
    if not is_mini_boss_entity(payload):
        return False

    store, sid = _boss_toast_scene_store(window, scene_id)
    entity_id = _boss_toast_entity_id(entity_dict_or_resolved, payload)
    key = f"miniboss_toast_spawned:{sid}:{entity_id}"
    if key in store:
        return False
    store.add(key)

    name = str(payload.get("name") or getattr(entity_dict_or_resolved, "mesh_name", "") or "Mini-boss").strip() or "Mini-boss"
    enqueue(f"MINI-BOSS: {name}", seconds=float(seconds))
    return True


def maybe_enqueue_miniboss_defeat_toast(
    window: Any,
    entity_name_or_resolved: Any,
    scene_id: str | None,
    *,
    seconds: float = 3.0,
) -> bool:
    """Enqueue a one-time per mini-boss per scene-load defeat toast."""

    hud = getattr(window, "player_hud", None)
    enqueue = getattr(hud, "enqueue_toast", None) if hud is not None else None
    if not callable(enqueue):
        return False

    payload = getattr(entity_name_or_resolved, "mesh_entity_data", None) if entity_name_or_resolved is not None else None
    if not isinstance(payload, dict):
        payload = entity_name_or_resolved if isinstance(entity_name_or_resolved, dict) else None
    if payload is None:
        return False

    from ..elite_labeling import is_boss_entity, is_mini_boss_entity  # noqa: PLC0415

    if is_boss_entity(payload):
        return False
    if not is_mini_boss_entity(payload):
        return False

    store, sid = _boss_toast_scene_store(window, scene_id)
    entity_id = _boss_toast_entity_id(entity_name_or_resolved, payload)
    key = f"miniboss_toast_defeated:{sid}:{entity_id}"
    if key in store:
        return False
    store.add(key)

    enqueue("Mini-boss defeated!", seconds=float(seconds))
    return True


DEMO_INTERIOR_HINT_SECONDS = 45.0
DEMO_INTERIOR_HINT_TOAST = "Hint: Head inside the building."


def maybe_enqueue_demo_interior_hint(
    window: Any,
    *,
    dt: float,
    seconds: float = DEMO_INTERIOR_HINT_SECONDS,
    toast: str = DEMO_INTERIOR_HINT_TOAST,
) -> bool:
    """Enqueue a one-time hint toast if the player starts the demo objective but doesn't reach the interior."""

    getter = getattr(window, "get_flag", None)
    setter = getattr(window, "set_flag", None)
    if not callable(getter):
        return False

    started = bool(getter("demo.objective_started", False))
    reached_interior = bool(getter("demo.reached_interior", False))
    already_shown = bool(getter("demo.interior_hint_shown", False)) or bool(
        getattr(window, "_mesh_demo_interior_hint_shown", False)
    )

    if already_shown:
        return False

    if not started or reached_interior:
        setattr(window, "_mesh_demo_interior_hint_remaining", None)
        setattr(window, "_mesh_demo_interior_hint_started", False)
        return False

    if not bool(getattr(window, "_mesh_demo_interior_hint_started", False)):
        setattr(window, "_mesh_demo_interior_hint_started", True)
        setattr(window, "_mesh_demo_interior_hint_remaining", float(seconds))

    remaining = getattr(window, "_mesh_demo_interior_hint_remaining", None)
    if not isinstance(remaining, (int, float)) or isinstance(remaining, bool):
        remaining = float(seconds)
    remaining = float(remaining) - float(dt)
    setattr(window, "_mesh_demo_interior_hint_remaining", remaining)

    if remaining > 0.0:
        return False

    hud = getattr(window, "player_hud", None)
    enqueue = getattr(hud, "enqueue_toast", None) if hud is not None else None
    if not callable(enqueue):
        return False

    enqueue(str(toast), seconds=4.0)
    setattr(window, "_mesh_demo_interior_hint_shown", True)
    if callable(setter):
        setter("demo.interior_hint_shown", True)
    return True


def maybe_enqueue_preset_mode_toast(
    window: Any,
    scene_id: str | None,
    *,
    seconds: float = 4.0,
) -> bool:
    """Enqueue a one-time mode tag toast when entering the dungeon in a variant preset."""
    import os

    preset = os.environ.get("MESH_ACTIVE_PRESET")
    if not preset or preset == "golden_slice":
        return False

    # Check if scene is a dungeon scene
    sid = str(scene_id or "").strip()
    if "Ridge Outpost_dungeon" not in sid:
        return False

    # Check persistence (once per run)
    store_attr = "_mesh_preset_mode_toasts_seen"
    store = getattr(window, store_attr, None)
    if not isinstance(store, set):
        store = set()
        setattr(window, store_attr, store)

    key = f"{preset}:{sid}"
    if key in store:
        return False
    store.add(key)

    desc = os.environ.get("MESH_PRESET_DESCRIPTION", "")
    notes = os.environ.get("MESH_PRESET_NOTES", "")

    # Extract variant letter
    variant_letter = preset
    if "variant_b" in preset:
        variant_letter = "Variant B"
    elif "variant_c" in preset:
        variant_letter = "Variant C"
    elif "variant_d" in preset:
        variant_letter = "Variant D"

    # Extract short info
    info = notes if notes else desc
    if len(info) > 30:
        info = info[:27] + "..."

    msg = f"Mode: {variant_letter} ({info})"

    hud = getattr(window, "player_hud", None)
    enqueue = getattr(hud, "enqueue_toast", None) if hud is not None else None
    if callable(enqueue):
        enqueue(msg, seconds=float(seconds))
        return True
    return False


def maybe_enqueue_shadowmask_enabled_toast(
    window: Any,
    *,
    seconds: float = 4.0,
) -> bool:
    """Enqueue a one-time toast if shadow mask is enabled."""
    import os

    if os.environ.get("MESH_SHADOWCAST_MASK") != "1":
        return False

    # Check persistence (once per run)
    store_attr = "_mesh_shadowmask_toast_seen"
    if getattr(window, store_attr, False):
        return False
    setattr(window, store_attr, True)

    hud = getattr(window, "player_hud", None)
    enqueue = getattr(hud, "enqueue_toast", None) if hud is not None else None
    if callable(enqueue):
        enqueue("Lighting: Shadow mask enabled", seconds=float(seconds))
        return True
    return False


def maybe_enqueue_lighting_toggle_tip(
    window: Any,
    *,
    seconds: float = 4.0,
) -> bool:
    """Enqueue a one-time hint about lighting toggles."""
    # Check persistence (once per run)
    store_attr = "_mesh_lighting_toggle_tip_seen"
    if getattr(window, store_attr, False):
        return False
    setattr(window, store_attr, True)

    hud = getattr(window, "player_hud", None)
    enqueue = getattr(hud, "enqueue_toast", None) if hud is not None else None
    if callable(enqueue):
        enqueue("Tip: F6 Shadow mask", seconds=float(seconds))
        return True
    return False


def begin_boss_gold_reward_tracking(
    window: Any,
    entity_name_or_resolved: Any,
    scene_id: str | None,
) -> bool:
    """Capture the gold counter before a boss reward is applied.

    Intended to be called from the boss 'died' handler before other listeners
    (like DropTable) apply rewards.
    """

    payload = getattr(entity_name_or_resolved, "mesh_entity_data", None) if entity_name_or_resolved is not None else None
    if not isinstance(payload, dict):
        payload = entity_name_or_resolved if isinstance(entity_name_or_resolved, dict) else None
    if payload is None:
        return False

    from ..elite_labeling import is_boss_entity  # noqa: PLC0415

    if not is_boss_entity(payload):
        return False

    _, sid = _boss_toast_scene_store(window, scene_id)
    boss_id = _boss_toast_entity_id(entity_name_or_resolved, payload)
    pending_key = f"boss_reward_gold_pending:{sid}:{boss_id}"

    pending = getattr(window, "_mesh_boss_reward_pending", None)
    if not isinstance(pending, dict):
        pending = {}

    if pending_key in pending:
        return False

    getter = getattr(window, "get_counter", None)
    if callable(getter):
        gold_before = float(getter("gold", 0.0))
    else:
        gs = getattr(window, "game_state_controller", None)
        gold_before = float(getattr(gs, "get_counter", lambda *_a, **_k: 0.0)("gold", 0.0)) if gs is not None else 0.0

    pending[pending_key] = gold_before
    setattr(window, "_mesh_boss_reward_pending", pending)
    return True


def maybe_enqueue_exit_unlocked_toast(
    window: Any,
    scene_id: str | None,
    boss_entity: Any,
    *,
    seconds: float = 2.5,
) -> bool:
    """Enqueue 'Exit unlocked' if boss defeat unlocks a forward exit."""
    
    hud = getattr(window, "player_hud", None)
    enqueue = getattr(hud, "enqueue_toast", None) if hud is not None else None
    if not callable(enqueue):
        return False

    # Check idempotency
    store, sid = _boss_toast_scene_store(window, scene_id)
    key = f"exit_unlocked:{sid}"
    if key in store:
        return False

    # Resolve boss position
    boss_x = getattr(boss_entity, "center_x", None)
    if boss_x is None:
        # Fallback to payload x if available
        payload = getattr(boss_entity, "mesh_entity_data", {}) or {}
        boss_x = payload.get("x")
    
    if boss_x is None:
        return False

    # Find exit in current scene
    # We need access to scene entities. Try scene_controller.
    scene_ctrl = getattr(window, "scene_controller", None)
    if not scene_ctrl:
        return False
    
    # Try to find Exit entity in loaded scene data or entities layer
    # Prefer loaded_scene_data for raw config, or entities layer for runtime
    # Let's look at _loaded_scene_data first as it's the source of truth for "Exit" name usually
    scene_data = getattr(scene_ctrl, "_loaded_scene_data", {})
    entities = scene_data.get("entities", [])
    
    exit_found = False
    for ent in entities:
        if ent.get("name") == "Exit":
            ex = ent.get("x")
            if ex is not None and ex > boss_x:
                exit_found = True
                break
    
    if not exit_found:
        return False

    store.add(key)
    enqueue("Exit unlocked", seconds=float(seconds))
    return True


def maybe_finish_boss_gold_reward_toast(
    window: Any,
    entity_name_or_resolved: Any,
    scene_id: str | None,
    *,
    seconds: float = 3.0,
) -> bool:
    """If gold increased due to boss rewards, enqueue a "+<N>g" toast."""

    hud = getattr(window, "player_hud", None)
    enqueue = getattr(hud, "enqueue_toast", None) if hud is not None else None
    if not callable(enqueue):
        return False

    payload = getattr(entity_name_or_resolved, "mesh_entity_data", None) if entity_name_or_resolved is not None else None
    if not isinstance(payload, dict):
        payload = entity_name_or_resolved if isinstance(entity_name_or_resolved, dict) else None
    if payload is None:
        return False

    from ..elite_labeling import is_boss_entity  # noqa: PLC0415

    if not is_boss_entity(payload):
        return False

    store, sid = _boss_toast_scene_store(window, scene_id)
    boss_id = _boss_toast_entity_id(entity_name_or_resolved, payload)
    toast_key = f"boss_reward_gold:{sid}:{boss_id}"
    if toast_key in store:
        return False

    pending_key = f"boss_reward_gold_pending:{sid}:{boss_id}"
    pending = getattr(window, "_mesh_boss_reward_pending", None)
    if not isinstance(pending, dict) or pending_key not in pending:
        return False
    try:
        gold_before = float(pending.pop(pending_key))
    except (TypeError, ValueError):
        return False

    getter = getattr(window, "get_counter", None)
    if callable(getter):
        gold_after = float(getter("gold", 0.0))
    else:
        gs = getattr(window, "game_state_controller", None)
        gold_after = float(getattr(gs, "get_counter", lambda *_a, **_k: 0.0)("gold", 0.0)) if gs is not None else 0.0

    delta = int(gold_after - gold_before)
    if delta > 0:
        store.add(toast_key)
        enqueue(f"+{delta}g", seconds=float(seconds))
    
    # Check for exit unlock (after rewards)
    maybe_enqueue_exit_unlocked_toast(window, scene_id, entity_name_or_resolved, seconds=2.5)
    
    return delta > 0
