"""Pause menu overlay with save/load and settings sub-menus."""

from __future__ import annotations

import textwrap
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import engine.optional_arcade as optional_arcade
from engine.input_runtime.bindings import FIXED_ACTIONS, PLAYER_ACTIONS
from engine.logging_tools import get_logger
from engine.window_pause import set_paused

from ..text_draw import _DEFAULT_FONT_NAME, TextCache, draw_text_cached, get_text_scale
from ..ui_element import _draw_rectangle_filled, _draw_tb_rectangle_outline, ask_about_unsaved_edits
from ..ui_theme import UiStyle
from . import game_theme
from ._settings_data import (
    SETTINGS_ROWS,
    SettingsMenu,
    choice_text,
    cycle_choice,
    settings_rows,
    toast_settings_not_saved,
)
from .widgets import Button, DrawInstruction, Label, Padding, Panel, Rect, ScrollList, Slider, Toggle, VStack

if TYPE_CHECKING:  # pragma: no cover
    from ..game import GameWindow
    from ..settings import SavedKeys

logger = get_logger(__name__)

_MAIN_ACTIONS: tuple[tuple[str, str], ...] = (
    ("pause.main.resume", "Resume"),
    ("pause.main.settings", "Settings"),
    ("pause.main.save", "Save Game"),
    ("pause.main.load", "Load Game"),
    ("pause.main.quit", "Quit"),
)


def slot_label(slot: str) -> str:
    """A save slot as a player reads it: the quick save, a dated save, an older save (D2), or its name."""
    from ..save_manager import OLDER_SAVES  # noqa: PLC0415

    if slot in OLDER_SAVES:
        return OLDER_SAVES[slot]
    if slot == "quicksave":
        return "Quick save (F5)"
    if slot.startswith("save_"):
        import datetime  # noqa: PLC0415

        try:
            when = datetime.datetime.strptime(slot[5:], "%Y%m%d_%H%M%S")
        except ValueError:
            return slot
        return f"Saved {when.day} {when.strftime('%b')}, {when.strftime('%H:%M:%S')}"
    return slot


@dataclass(frozen=True)
class PauseHitTarget:
    action_id: str
    rect: Rect
    index: int
    widget: Any | None = None


@dataclass(frozen=True)
class PauseMenuLayout:
    state: str
    selected_index: int
    selected_save_index: int
    settings_index: int
    window_size: tuple[int, int]
    instructions: list[DrawInstruction] = field(default_factory=list)
    hit_targets: list[PauseHitTarget] = field(default_factory=list)
    list_viewport: Rect | None = None

    def target_at(self, x: float, y: float) -> PauseHitTarget | None:
        for target in self.hit_targets:
            if target.rect.contains(float(x), float(y)):
                return target
        return None

    @property
    def action_ids(self) -> tuple[str, ...]:
        return tuple(target.action_id for target in self.hit_targets)


class PauseMenu(SettingsMenu):
    """Menu displayed when the game is paused."""

    _SETTINGS_ROWS = SETTINGS_ROWS

    def __init__(self, window: "GameWindow") -> None:
        super().__init__(window)
        self.visible = False
        self._over_game_over = False  # opened by ``open_settings``
        self._saved_keys: SavedKeys | None = None
        self.over_title = False  # opened by the title screen (``open_controls``), which draws it
        self._controls: list[tuple[str, str, str]] = []  # the page's rows: (action, its words, its keys)
        self._controls_scroll = ScrollList(items=[], row_height=34, selected_index=0)
        self._waiting_for: str | None = None  # the action whose new key the next press is
        self._controls_note = ""  # what the last press did, or why not
        self._controls_clash = ""  # a saved key two actions have since the game was updated
        self.options = [label for _action_id, label in _MAIN_ACTIONS]
        self.selected_index = 0
        self.state = "main"
        self.save_slots: list[str] = []
        self.selected_save_index = 0
        self._settings_index = 0
        self._SETTINGS_ROWS = settings_rows(window)  # (no window rows in tools or Studio's play-tests)
        self._settings_first = 0  # the first settings row shown, when they don't all fit
        self._text_cache = TextCache()
        self._main_menu_buttons: list[Button] = []
        self._last_layout: PauseMenuLayout | None = None
        self._layout_dirty = True
        self._last_window_size: tuple[int, int] | None = None
        self._last_style: UiStyle | None = None  # (the theme laid out with: a hot reload's lays it out again)

        self._save_scroll = ScrollList(items=[], row_height=34, selected_index=0)
        self._load_scroll = ScrollList(items=[], row_height=34, selected_index=0)
        self._settings_widgets: dict[str, Slider | Toggle | Button] = {
            # label_size: the 16 pt label's line (26 px as drawn) (the bar keeps below it: they overlapped until Milestone 21B.1)
            "music_volume": Slider(label="Music Volume", value=1.0, step=0.01, height=50.0, label_size=26.0),
            "sfx_volume": Slider(label="SFX Volume", value=1.0, step=0.01, height=50.0, label_size=26.0),
            "ambience_volume": Slider(label="Ambience Volume", value=1.0, step=0.01, height=50.0, label_size=26.0),
            "fog_enabled": Toggle(label="Fog", value=False, height=30.0),
            "reduced_flicker": Toggle(label="Calmer Flickering", value=False, height=30.0),
            **{key: Button(text=label, action_id=f"pause.settings.{key}", font_size=16, height=30.0)
               for key, label, kind in SETTINGS_ROWS if kind == "choice"},  # "Window: Windowed": click or Left/Right
            "controls": Button(text="Controls", action_id="pause.settings.controls", font_size=16, height=30.0),
            "back": Button(text="Back", action_id="pause.settings.back", font_size=18, height=34.0),
        }

    @property
    def saved_keys(self) -> SavedKeys | None:
        """The player's own keys, for the Controls page (init_ui_dispatcher sets them). A game that sets None has no such
        page, and keys saved earlier don't count: nobody could put them back."""
        return self._saved_keys

    @saved_keys.setter
    def saved_keys(self, keys: SavedKeys | None) -> None:
        if keys is None and self._saved_keys is not None:
            self._saved_keys.switch_off()
        self._saved_keys = keys

    @property
    def blocks_input(self) -> bool:
        return bool(self.visible)

    def toggle(self) -> bool:
        if self._over_game_over and self.visible:  # (a gamepad's Start, or the game reset: as going back)
            self._leave_settings()
            self._invalidate_layout()
            return self.visible
        if self.over_title and self.visible:
            self._leave_controls()
            return self.visible
        self._over_game_over = self.over_title = False  # (hidden by something else meanwhile, a room load)
        self._waiting_for = None
        self.visible = not self.visible
        if self.visible:
            self.selected_index = 0
            self.state = "main"
            self._settings_index = 0
        self._invalidate_layout()
        return self.visible

    def open_settings(self) -> None:
        """Only the settings page, over the game-over screen: going back closes it (``_leave_settings``)."""
        self.visible = True
        self._show_settings()
        self._over_game_over = self.window.game_over_screen.settings_open = True
        self._invalidate_layout()

    def _show_settings(self) -> None:
        self.state, self._settings_index, self._waiting_for = "settings", 0, None
        self._SETTINGS_ROWS = settings_rows(self.window, controls=self.saved_keys is not None)

    def open_controls(self) -> None:
        """Only the Controls page, over the title screen: going back closes it."""
        self.visible = self.over_title = True
        self._show_controls()

    def _show_controls(self, note: str = "") -> None:
        """The page as the keys are now; a note replaces what the last press said."""
        if self.state != "controls":
            self.state, self._controls_scroll.selected_index, self._controls_scroll.scroll_offset = "controls", 0, 0.0
        self._waiting_for, self._controls_note = None, note
        keys = self.saved_keys
        self._controls_clash = keys.clash() if keys is not None else ""
        self._controls = keys.rows() if keys is not None else []
        if keys is not None and keys.differ():  # (a row only for a player who changed some)
            self._controls.append(("own_keys", "Back to the game's own keys", ""))
        self._controls.append(("back", "Back", ""))
        self._controls_scroll.items = [words for _action, words, _keys in self._controls]
        self._invalidate_layout()

    def _leave_controls(self) -> None:
        """Back to the settings page, or to the title screen's."""
        self._waiting_for = None
        self.state = "settings"
        self._SETTINGS_ROWS = settings_rows(self.window, controls=self.saved_keys is not None)
        if self.over_title:
            self.over_title = self.visible = False
        self._invalidate_layout()

    def _leave_settings(self) -> None:
        """Back to the menu's first page, or to the game-over screen, where there is nothing to resume or save."""
        self.state = "main"
        if self._over_game_over:
            self._over_game_over = self.visible = False
            self.window.game_over_screen.settings_open = None

    def on_resize(self, _width: int, _height: int) -> None:
        self._invalidate_layout()

    def _invalidate_layout(self) -> None:
        self._layout_dirty = True
        self._last_layout = None
        self._main_menu_buttons = []

    def _play_ui_sound(self, path: str) -> None:
        audio = getattr(self.window, "audio", None)
        if audio is not None:
            audio.play_sound(path)

    def _apply_runtime_settings(self) -> None:
        settings = self._runtime_settings()
        settings.apply(self.window)
        saver = getattr(self, "_save_runtime_settings", None)
        if callable(saver):
            saver()
        self._invalidate_layout()

    def _window_size(self) -> tuple[int, int]:
        return (int(self.window.width or 800), int(self.window.height or 600))

    def _panel_bounds(self, *, height_scale: float = 0.58, min_height: float = 300.0, max_height: float = 460.0) -> Rect:
        width, height = self._window_size()
        panel_width = min(600.0, max(360.0, float(width) * 0.52))
        panel_height = min(max_height, max(min_height, float(height) * height_scale))
        return Rect(
            x=(float(width) - panel_width) / 2.0,
            y=(float(height) - panel_height) / 2.0,
            width=panel_width,
            height=panel_height,
        )

    def _style(self) -> UiStyle:
        """The menu's look: config ``ui_theme.pause_menu`` (its defaults are the engine's own)."""
        return game_theme.style(self.window, "pause_menu")

    def _padding(self, default: float, bounds: Rect) -> Padding:
        """The panel's padding: ``default`` (each page has its own), or the theme's ``pad`` [x, y] when it sets one
        (at most what leaves 80 px of ``bounds`` inside)."""
        style = self._style()
        if "pad" not in style.explicit:
            return Padding.uniform(default)
        x = max(0.0, min(style.pad[0], (bounds.width - 80.0) / 2.0))
        y = max(0.0, min(style.pad[1], (bounds.height - 80.0) / 2.0))
        return Padding(left=x, right=x, top=y, bottom=y)

    def layout_current_state(self) -> PauseMenuLayout:
        size = self._window_size()
        style = self._style()
        if not self._layout_dirty and self._last_layout is not None and self._last_window_size == size \
                and self._last_style is style:
            return self._last_layout
        if self.state == "save":
            layout = self._layout_save()
        elif self.state == "load":
            layout = self._layout_load()
        elif self.state == "settings":
            layout = self._layout_settings()
        elif self.state == "controls":
            layout = self._layout_controls()
        else:
            layout = self._layout_main()
        self._last_layout = layout
        self._last_window_size = size
        self._last_style = style
        self._layout_dirty = False
        return layout

    def _main_actions(self) -> tuple[tuple[str, str], ...]:
        # In a Mesh Studio play-test, "Quit" would close the Studio: it ends the play-test instead.
        if getattr(self.window, "studio", None) is not None:
            return tuple((a, "Exit Play-Test" if a == "pause.main.quit" else label) for a, label in _MAIN_ACTIONS)
        return _MAIN_ACTIONS

    def _layout_main(self) -> PauseMenuLayout:
        panel_bounds = self._panel_bounds()
        title = Label(text="PAUSED", font_size=30, color_token="white", height=48.0)
        buttons: list[Button] = []
        hit_targets: list[PauseHitTarget] = []
        for index, (action_id, label) in enumerate(self._main_actions()):
            selected = index == self.selected_index
            button = Button(
                text=label,
                action_id=action_id,
                font_size=20,
                height=36.0,
                text_color_token="yellow" if selected else "gray",
                bg_style_token="selected" if selected else "idle",
            )
            buttons.append(button)
        stack = VStack(children=[title, *buttons], spacing=8.0, align="stretch")
        result = Panel(children=[stack], padding=self._padding(16.0, panel_bounds), bg_style_token="pause_panel").layout(panel_bounds)
        self._main_menu_buttons = buttons
        for index, button in enumerate(buttons):
            if button.last_rect is not None:
                hit_targets.append(PauseHitTarget(_MAIN_ACTIONS[index][0], button.last_rect, index, button))
        return PauseMenuLayout(
            state="main",
            selected_index=self.selected_index,
            selected_save_index=self.selected_save_index,
            settings_index=self._settings_index,
            window_size=self._window_size(),
            instructions=result.instructions,
            hit_targets=hit_targets,
        )

    def _layout_save(self) -> PauseMenuLayout:
        panel_bounds = self._panel_bounds(height_scale=0.64, min_height=330.0, max_height=500.0)
        inner = panel_bounds.inset(self._padding(18.0, panel_bounds))
        title_bounds = Rect(inner.x, inner.top - 44.0, inner.width, 44.0)
        footer_bounds = Rect(inner.x, inner.y, inner.width, 34.0)
        list_bounds = Rect(inner.x, footer_bounds.top + 12.0, inner.width, max(80.0, title_bounds.bottom - footer_bounds.top - 24.0))
        items = [*(slot_label(s) for s in self.save_slots), "New save", "Back"]
        self.selected_save_index = self._clamp_index(self.selected_save_index, len(items))
        self._save_scroll.items = items
        self._save_scroll.selected_index = self.selected_save_index
        list_layout = self._save_scroll.layout(list_bounds)
        instructions = [
            DrawInstruction("panel_bg", {"rect": panel_bounds, "style_token": "pause_panel"}),
            *Label(text="SAVE GAME", font_size=28, height=44.0).layout(title_bounds).instructions,
            *list_layout.instructions,
            *Label(text="Esc/B: Back", font_size=14, color_token="gray", height=34.0).layout(footer_bounds).instructions,
        ]
        hit_targets: list[PauseHitTarget] = []
        for row_index, _text, rect, _selected in self._save_scroll.visible_rows:
            hit_targets.append(PauseHitTarget(self._save_action_id(row_index), rect, row_index, self._save_scroll))
        return PauseMenuLayout(
            state="save",
            selected_index=self.selected_index,
            selected_save_index=self.selected_save_index,
            settings_index=self._settings_index,
            window_size=self._window_size(),
            instructions=instructions,
            hit_targets=hit_targets,
            list_viewport=list_bounds,
        )

    def _layout_load(self) -> PauseMenuLayout:
        panel_bounds = self._panel_bounds(height_scale=0.64, min_height=330.0, max_height=500.0)
        inner = panel_bounds.inset(self._padding(18.0, panel_bounds))
        title_bounds = Rect(inner.x, inner.top - 44.0, inner.width, 44.0)
        footer_bounds = Rect(inner.x, inner.y, inner.width, 34.0)
        list_bounds = Rect(inner.x, footer_bounds.top + 12.0, inner.width, max(80.0, title_bounds.bottom - footer_bounds.top - 24.0))
        content_items = [slot_label(s) for s in self.save_slots] if self.save_slots else ["No saved games yet"]
        items = [*content_items, "Back"]
        back_index = len(items) - 1
        if not self.save_slots and self.selected_save_index == 0:
            self.selected_save_index = back_index
        self.selected_save_index = self._clamp_index(self.selected_save_index, len(items))
        self._load_scroll.items = items
        self._load_scroll.selected_index = self.selected_save_index
        list_layout = self._load_scroll.layout(list_bounds)
        instructions = [
            DrawInstruction("panel_bg", {"rect": panel_bounds, "style_token": "pause_panel"}),
            *Label(text="LOAD GAME", font_size=28, height=44.0).layout(title_bounds).instructions,
            *list_layout.instructions,
            *Label(text="Esc/B: Back", font_size=14, color_token="gray", height=34.0).layout(footer_bounds).instructions,
        ]
        hit_targets: list[PauseHitTarget] = []
        for row_index, _text, rect, _selected in self._load_scroll.visible_rows:
            if not self.save_slots and row_index == 0:
                continue
            hit_targets.append(PauseHitTarget(self._load_action_id(row_index), rect, row_index, self._load_scroll))
        return PauseMenuLayout(
            state="load",
            selected_index=self.selected_index,
            selected_save_index=self.selected_save_index,
            settings_index=self._settings_index,
            window_size=self._window_size(),
            instructions=instructions,
            hit_targets=hit_targets,
            list_viewport=list_bounds,
        )

    def _layout_settings(self) -> PauseMenuLayout:
        panel_bounds = self._panel_bounds(height_scale=0.84, min_height=400.0, max_height=560.0)  # all rows at 600 px
        settings = self._runtime_settings()
        self._sync_settings_widgets(settings)
        title = Label(text="SETTINGS", font_size=28, color_token="white", height=44.0)
        rows: list[Any] = [title]
        hit_targets: list[PauseHitTarget] = []
        padding = self._padding(18.0, panel_bounds)
        shown = self._shown_settings(panel_bounds.height - padding.top - padding.bottom - title.preferred_height())
        for index, (key, _label, kind) in shown:
            widget = self._settings_widgets[key]
            if isinstance(widget, Button):
                widget.text_color_token = "yellow" if index == self._settings_index else "gray"
                widget.bg_style_token = "selected" if index == self._settings_index else "idle"
            rows.append(widget)
        stack = VStack(children=rows, spacing=10.0, align="stretch")
        result = Panel(children=[stack], padding=padding, bg_style_token="pause_panel").layout(panel_bounds)
        instructions = list(result.instructions)
        for index, (key, _label, _kind) in shown:
            widget = self._settings_widgets[key]
            rect = getattr(widget, "last_rect", None)
            if isinstance(rect, Rect):
                action_id = self._settings_action_id(key)
                self._decorate_settings_row(instructions, action_id=action_id, rect=rect, selected=index == self._settings_index)
                hit_targets.append(PauseHitTarget(action_id, rect, index, widget))
        return PauseMenuLayout(
            state="settings",
            selected_index=self.selected_index,
            selected_save_index=self.selected_save_index,
            settings_index=self._settings_index,
            window_size=self._window_size(),
            instructions=instructions,
            hit_targets=hit_targets,
        )

    def _layout_controls(self) -> PauseMenuLayout:
        """A list as Save and Load have it, each action's keys at the right, with room for two lines of notes below."""
        width, height = self._window_size()
        style = self._style()
        scale = get_text_scale() * (style.font_size / 20.0 if "font_size" in style.explicit else 1.0)  # (as it is drawn)
        font = style.font or _DEFAULT_FONT_NAME
        panel_width, panel_height = min(600.0, width - 32.0), min(640.0, height - 24.0)
        panel_bounds = Rect((width - panel_width) / 2.0, (height - panel_height) / 2.0, panel_width, panel_height)
        inner = panel_bounds.inset(self._padding(18.0, panel_bounds))
        line = 20.0 * max(1.0, scale)
        title_bounds = Rect(inner.x, inner.top - 44.0, inner.width, 44.0)
        list_bottom = inner.y + 2.0 * line + 6.0
        list_bounds = Rect(inner.x, list_bottom, inner.width, max(34.0, title_bounds.bottom - 6.0 - list_bottom))
        self._controls_scroll.row_height = int(28.0 * max(1.0, scale))
        self._controls_scroll.layout(list_bounds)
        self._controls_scroll.ensure_visible(self._controls_scroll.selected_index)
        rows = self._controls_scroll.layout(list_bounds)
        instructions = [
            DrawInstruction("panel_bg", {"rect": panel_bounds, "style_token": "pause_panel"}),
            *Label(text="CONTROLS", font_size=28, height=44.0).layout(title_bounds).instructions,
            *(row for row in rows.instructions if row.kind == "scroll_row_bg"),
        ]
        hit_targets: list[PauseHitTarget] = []
        for index, words, rect, selected in self._controls_scroll.visible_rows:
            action, _words, keys = self._controls[index]
            keys = "press a key" if action == self._waiting_for else keys
            needs = game_theme.measure(self.window, f"{words}   {keys}", font, 16 * scale)[0]
            size = min(16, max(8, int(16 * (rect.width - 28.0) / max(1.0, needs))))  # (a wide font at a big Text Size)
            for text, x, anchor in ((words, rect.left + 14.0, "left"), (keys, rect.right - 14.0, "right")):
                if text:
                    instructions.append(DrawInstruction("text", {
                        "text": text, "x": x, "y": rect.center_y, "font_size": size, "anchor_x": anchor, "anchor_y": "center",
                        "color_token": "gray" if action in FIXED_ACTIONS else "white", "selected": selected}))
            hit_targets.append(PauseHitTarget(f"pause.controls.{action}", rect, index, self._controls_scroll))
        note = self._controls_note or self._controls_clash or "Enter/A: Change a key   Esc/B: Back"
        size, letter = 14, game_theme.measure(self.window, note, font, 14 * scale)[0] * 1.05 / 14 / len(note)
        while len(lines := textwrap.wrap(note, int(inner.width / (size * letter)) or 1)) > 2 and size > 8:
            size -= 1  # (a big Text Size in a small window: the whole note, in smaller letters)
        for n, text in enumerate(lines[:2]):
            bounds = Rect(inner.x, inner.y + (1 - n) * line, inner.width, line)
            instructions += Label(text=text, font_size=size, color_token="white" if self._controls_note or self._controls_clash else "gray",
                                  height=line).layout(bounds).instructions
        return PauseMenuLayout(
            state="controls",
            selected_index=self.selected_index,
            selected_save_index=self.selected_save_index,
            settings_index=self._settings_index,
            window_size=(width, height),
            instructions=instructions,
            hit_targets=hit_targets,
            list_viewport=list_bounds,
        )

    def _shown_settings(self, room: float) -> list[tuple[int, tuple[str, str, str]]]:
        """The settings rows that fit ``room`` (below the title): all of them when there's room, else a run of them
        that holds the chosen one. The run stays put while the chosen row is in it (a click never moves the row under
        the pointer) and moves only as far as needed when the choice leaves it."""
        heights = [self._settings_widgets[key].preferred_height() + 10.0 for key, _label, _kind in self._SETTINGS_ROWS]
        chosen = self._clamp_index(self._settings_index, len(heights))
        first = min(self._settings_first, chosen)
        while first < chosen and sum(heights[first:chosen + 1]) > room + 1e-6:
            first += 1
        while first > 0 and sum(heights[first - 1:]) <= room + 1e-6:  # (room for more: no gap left below the last)
            first -= 1
        last = chosen + 1
        while last < len(heights) and sum(heights[first:last + 1]) <= room + 1e-6:
            last += 1
        self._settings_first = first
        return list(enumerate(self._SETTINGS_ROWS))[first:last]

    def _decorate_settings_row(
        self,
        instructions: list[DrawInstruction],
        *,
        action_id: str,
        rect: Rect,
        selected: bool,
    ) -> None:
        if selected:
            instructions.insert(
                1,
                DrawInstruction(
                    "button_bg",
                    {
                        "rect": rect,
                        "style_token": "selected",
                        "selected": True,
                        "action_id": action_id,
                    },
                ),
            )
        for instruction in instructions:
            payload = instruction.payload if isinstance(instruction.payload, dict) else {}
            if instruction.kind == "button_bg" and payload.get("action_id") == action_id:
                payload["selected"] = bool(selected)
                continue
            instruction_rect = payload.get("rect")
            if instruction_rect == rect or (
                isinstance(instruction_rect, Rect)
                and rect.left <= instruction_rect.center_x <= rect.right
                and rect.bottom <= instruction_rect.center_y <= rect.top
            ):
                payload["selected"] = bool(selected)
                payload["action_id"] = action_id

    def _sync_settings_widgets(self, settings: Any) -> None:
        music = self._settings_widgets["music_volume"]
        sfx = self._settings_widgets["sfx_volume"]
        fog = self._settings_widgets["fog_enabled"]
        if isinstance(music, Slider):
            music.value = float(settings.music_volume)
        if isinstance(sfx, Slider):
            sfx.value = float(settings.sfx_volume)
        ambience = self._settings_widgets["ambience_volume"]
        if isinstance(ambience, Slider):
            ambience.value = float(getattr(settings, "ambience_volume", 1.0))
        if isinstance(fog, Toggle):
            fog.value = bool(settings.fog_enabled)
        calm = self._settings_widgets["reduced_flicker"]
        if isinstance(calm, Toggle):
            calm.value = bool(getattr(settings, "reduced_flicker", False))
        for key, label, kind in self._SETTINGS_ROWS:
            widget = self._settings_widgets[key]
            if kind == "choice" and isinstance(widget, Button):
                widget.text = f"{label}: {choice_text(self.window, settings, key)}"

    def _save_action_id(self, row_index: int) -> str:
        if row_index < len(self.save_slots):
            return f"pause.save.slot.{row_index}"
        if row_index == len(self.save_slots):
            return "pause.save.new"
        return "pause.save.back"

    def _load_action_id(self, row_index: int) -> str:
        if row_index < len(self.save_slots):
            return f"pause.load.slot.{row_index}"
        return "pause.load.back"

    def _settings_action_id(self, key: str) -> str:
        return f"pause.settings.{key}"

    def _current_action_id(self) -> str | None:
        if self.state == "main":
            return _MAIN_ACTIONS[self._clamp_index(self.selected_index, len(_MAIN_ACTIONS))][0]
        if self.state == "save":
            count = len(self.save_slots) + 2
            return self._save_action_id(self._clamp_index(self.selected_save_index, count))
        if self.state == "load":
            count = len(self.save_slots) + 1 if self.save_slots else 2
            return self._load_action_id(self._clamp_index(self.selected_save_index, count))
        if self.state == "settings":
            key, _label, _kind = self._SETTINGS_ROWS[self._clamp_index(self._settings_index, len(self._SETTINGS_ROWS))]
            return self._settings_action_id(key)
        if self.state == "controls":
            return f"pause.controls.{self._controls[self._controls_scroll.selected_index][0]}"
        return None

    @staticmethod
    def _clamp_index(index: int, count: int) -> int:
        if count <= 0:
            return 0
        return max(0, min(int(index), count - 1))

    def _resolve_widget_color(self, token: str, *, selected: bool = False) -> tuple[int, int, int] | tuple[int, int, int, int]:
        """A text's colour token as drawn: chosen and "yellow" in the theme's accent, "gray" in its text_dim, the rest
        in its text (config ``ui_theme.pause_menu``; unthemed: yellow, gray and white as always)."""
        normalized = str(token or "").strip().lower()
        if game_theme.configured(self.window):
            style = self._style()
            if selected or normalized == "yellow":
                return style.accent
            if normalized == "gray":
                return style.text_dim
            if normalized not in ("light_gray", "black"):
                return style.text
        if selected:
            return (255, 255, 0)
        if normalized == "yellow":
            return (255, 255, 0)
        if normalized == "gray":
            return (170, 170, 170)
        if normalized == "light_gray":
            return (211, 211, 211)
        if normalized == "black":
            return (0, 0, 0)
        return (255, 255, 255)

    def _safe_draw_rectangle_filled(
        self,
        center_x: float,
        center_y: float,
        width: float,
        height: float,
        color: Any,
    ) -> None:
        try:
            _draw_rectangle_filled(center_x, center_y, width, height, color)
        except (AttributeError, RuntimeError):
            return

    def _safe_draw_text(
        self,
        text: str,
        x: float,
        y: float,
        *,
        color: Any,
        font_size: float,
        anchor_x: str,
        anchor_y: str,
        font_name: str | tuple[str, ...] | None = None,
    ) -> None:
        try:
            draw_text_cached(
                text,
                x,
                y,
                color=color,
                font_size=font_size,
                font_name=font_name,
                anchor_x=anchor_x,
                anchor_y=anchor_y,
                cache=self._text_cache,
            )
        except (AttributeError, RuntimeError):
            return

    def _draw_row_bg(self, rect: Rect, color: Any, *, selected: bool, style: UiStyle) -> None:
        """A button's or save row's background (None: none), outlined in ``selected_outline`` when chosen."""
        if color is not None:
            self._safe_draw_rectangle_filled(rect.center_x, rect.center_y, rect.width, rect.height, color)
        if selected and style.selected_outline is not None:
            _draw_tb_rectangle_outline(rect.left, rect.right, rect.top, rect.bottom, style.selected_outline,
                                       style.outline_width)

    def _draw_widget_instructions(self, instructions: list[DrawInstruction]) -> None:
        """The laid-out menu drawn in config ``ui_theme.pause_menu`` (a game may replace this: the instructions and
        their payloads are as they always were)."""
        style = self._style()
        scale = style.font_size / 20.0 if "font_size" in style.explicit else 1.0  # (the buttons' 20 pt: the rest kept in step)
        for instruction in instructions:
            kind = str(getattr(instruction, "kind", "") or "")
            payload = instruction.payload if isinstance(instruction.payload, dict) else {}
            rect = payload.get("rect")
            if kind == "panel_bg" and isinstance(rect, Rect):
                if game_theme.draw_panel(self.window, style, rect.left, rect.bottom, rect.right, rect.top):
                    continue
                if style.fill is not None:
                    self._safe_draw_rectangle_filled(rect.center_x, rect.center_y, rect.width, rect.height, style.fill)
                if style.outline is not None:
                    _draw_tb_rectangle_outline(rect.left, rect.right, rect.top, rect.bottom, style.outline,
                                               style.outline_width)
                continue
            if kind == "button_bg" and isinstance(rect, Rect):
                chosen = str(payload.get("style_token", "") or "").strip().lower() == "selected"
                self._draw_row_bg(rect, style.selected_fill if chosen else (0, 0, 0, 0), selected=chosen, style=style)
                continue
            if kind == "scroll_row_bg" and isinstance(rect, Rect):
                chosen = bool(payload.get("selected", False))
                self._draw_row_bg(rect, style.selected_fill if chosen else style.row_fill, selected=chosen, style=style)
                continue
            if kind in {"slider_track", "slider_fill", "slider_knob"} and isinstance(rect, Rect):
                if kind == "slider_track":
                    color = style.slider_track
                elif kind == "slider_fill":
                    color = style.slider_fill
                else:
                    color = style.slider_knob
                self._safe_draw_rectangle_filled(rect.center_x, rect.center_y, rect.width, rect.height, color)
                continue
            if kind in {"text", "button_text", "slider_label_text", "slider_value_text", "toggle_text", "scroll_row_text"}:
                selected = bool(payload.get("selected", False))
                text = str(payload.get("text", "") or "")
                if kind == "scroll_row_text" and isinstance(rect, Rect):
                    x = rect.left + 14.0
                    y = rect.center_y
                    anchor_x = "left"
                    anchor_y = "center"
                    font_size = 18
                else:
                    x = float(payload.get("x", 0.0) or 0.0)
                    y = float(payload.get("y", 0.0) or 0.0)
                    anchor_x = str(payload.get("anchor_x", "center") or "center")
                    anchor_y = str(payload.get("anchor_y", "center") or "center")
                    font_size = int(payload.get("font_size", 16) or 16)
                self._safe_draw_text(
                    text,
                    x,
                    y,
                    color=self._resolve_widget_color(str(payload.get("color_token", "white") or "white"), selected=selected),
                    font_size=font_size * scale if scale != 1.0 else font_size,
                    anchor_x=anchor_x,
                    anchor_y=anchor_y,
                    font_name=style.font,
                )

    def update(self, dt: float) -> None:  # noqa: ARG002
        if not self.visible:
            return
        manager = self.window.input
        if manager is None:
            return
        if getattr(manager, "input_source", "keyboard_mouse") != "gamepad":
            return
        if manager.was_action_pressed("move_up"):
            self._handle_action("up")
        if manager.was_action_pressed("move_down"):
            self._handle_action("down")
        if manager.was_action_pressed("move_left"):
            self._handle_action("left")
        if manager.was_action_pressed("move_right"):
            self._handle_action("right")
        if manager.was_action_pressed("interact"):
            self._handle_action("confirm")
        if manager.was_action_pressed("toggle_help"):
            self._handle_action("back")

    def draw(self) -> None:
        if not self.visible:
            return
        width, height = self._window_size()
        backdrop = self._style().backdrop
        if backdrop is not None:
            self._safe_draw_rectangle_filled(width / 2.0, height / 2.0, width, height, backdrop)
        layout = self.layout_current_state()
        self._draw_widget_instructions(layout.instructions)

    def _handle_action(self, action: str, *, large_step: bool = False) -> bool:
        action = str(action)
        if self._waiting_for is not None:  # (a gamepad: only a key of the keyboard can be chosen, B takes it back)
            if action == "back":
                self._show_controls()
            return True
        if action == "up":
            return self._move_selection(-1)
        if action == "down":
            return self._move_selection(1)
        if action in ("left", "right"):
            if self.state != "settings":
                return True
            delta = 0.1 if large_step else 0.05
            if action == "left":
                delta = -delta
            return self._adjust_setting(delta)
        if action == "confirm":
            action_id = self._current_action_id()
            return self._activate_action(action_id) if action_id is not None else True
        if action == "back":
            return self._activate_back()
        return False

    def _move_selection(self, delta: int) -> bool:
        if self.state == "main":
            self.selected_index = (self.selected_index + int(delta)) % len(_MAIN_ACTIONS)
        elif self.state == "save":
            count = len(self.save_slots) + 2
            self.selected_save_index = (self.selected_save_index + int(delta)) % count
            self._save_scroll.ensure_visible(self.selected_save_index)
        elif self.state == "load":
            count = len(self.save_slots) + 1 if self.save_slots else 2
            self.selected_save_index = (self.selected_save_index + int(delta)) % count
            self._load_scroll.ensure_visible(self.selected_save_index)
        elif self.state == "settings":
            self._settings_index = (self._settings_index + int(delta)) % len(self._SETTINGS_ROWS)
        elif self.state == "controls":
            self._controls_scroll.selected_index = (self._controls_scroll.selected_index + int(delta)) % len(self._controls)
            self._controls_note = ""
        else:
            return False
        self._play_ui_sound("assets/sounds/ui_hover.wav")
        self._invalidate_layout()
        return True

    def _activate_back(self) -> bool:
        if self.state == "main":
            self._play_ui_sound("assets/sounds/ui_close.wav")
            set_paused(self.window, False, "pause menu resume")
            self.visible = False
        elif self.state == "controls":
            self._leave_controls()
        else:
            self._leave_settings()
        self._invalidate_layout()
        return True

    def _activate_action(self, action_id: str | None, *, value: float | bool | None = None) -> bool:
        if action_id is None:
            return False
        action_id = str(action_id)
        if action_id.startswith("pause.main."):
            self._play_ui_sound("assets/sounds/ui_click.wav")
        if action_id == "pause.main.resume":
            set_paused(self.window, False, "pause menu resume")
            self.visible = False
        elif action_id == "pause.main.settings":
            self._show_settings()
        elif action_id == "pause.main.save":
            self.state = "save"
            self.save_slots = list(self.window.save_manager.list_saves())
            self.selected_save_index = 0
            self._save_scroll.scroll_offset = 0.0
        elif action_id == "pause.main.load":
            self.state = "load"
            manager = self.window.save_manager
            self.save_slots = [*manager.list_saves(), *manager.older_saves()]  # (older saves: load only, D2)
            self.selected_save_index = 0
            self._load_scroll.scroll_offset = 0.0
        elif action_id == "pause.main.quit":
            studio = getattr(self.window, "studio", None)
            if studio is not None and callable(getattr(studio, "stop", None)):
                self.visible = False
                set_paused(self.window, False, "pause menu resume")
                studio.stop()
            else:
                optional_arcade.arcade.close_window()
        elif action_id.startswith("pause.save.slot."):
            self._play_ui_sound("assets/sounds/ui_click.wav")
            index = int(action_id.rsplit(".", 1)[1])
            self.selected_save_index = self._clamp_index(index, len(self.save_slots) + 2)
            self._save_to_slot(self.save_slots[self.selected_save_index])
        elif action_id == "pause.save.new":
            self._play_ui_sound("assets/sounds/ui_click.wav")
            self.selected_save_index = len(self.save_slots)
            self._save_to_slot(self._new_save_slot_name())
        elif action_id == "pause.save.back":
            self.state = "main"
        elif action_id.startswith("pause.load.slot."):
            self._play_ui_sound("assets/sounds/ui_click.wav")
            index = int(action_id.rsplit(".", 1)[1])
            self.selected_save_index = self._clamp_index(index, len(self.save_slots))
            self._load_slot(self.save_slots[self.selected_save_index])
        elif action_id == "pause.load.back":
            self.state = "main"
        elif action_id.startswith("pause.settings."):
            return self._activate_setting(action_id, value=value)
        elif action_id.startswith("pause.controls."):
            self._activate_control(action_id.removeprefix("pause.controls."))
        else:
            return False
        self._invalidate_layout()
        return True

    def _activate_setting(self, action_id: str, *, value: float | bool | None = None) -> bool:
        key = action_id.removeprefix("pause.settings.")
        if key == "back":
            self._leave_settings()
            self._invalidate_layout()
            return True
        if key == "controls" and self.saved_keys is not None:
            self._show_controls()
            return True
        row = next((row for row in self._SETTINGS_ROWS if row[0] == key), None)
        if row is None:
            return False
        _key, _label, kind = row
        settings = self._runtime_settings()
        if kind == "slider":
            if value is None:
                return False
            setattr(settings, key, max(0.0, min(1.0, float(value))))
            self._apply_runtime_settings()
            return True
        if kind == "toggle":
            next_value = (not bool(getattr(settings, key, False))) if value is None else bool(value)
            setattr(settings, key, next_value)
            self._apply_runtime_settings()
            return True
        if kind == "choice":
            cycle_choice(self.window, settings, key, -1 if value is not None and float(value) < 0 else 1)
            self._apply_runtime_settings()
            return True
        return False

    def _activate_control(self, action: str) -> None:
        if action == "back":
            self._leave_controls()
        elif action == "own_keys" and self.saved_keys is not None:
            saved = self.saved_keys.forget()
            if not saved:
                toast_settings_not_saved(self.window)
            self._show_controls("The game's own keys are back." if saved
                                else "The game's own keys are back, but not saved: only until you close the game.")
        elif action in FIXED_ACTIONS:
            self._show_controls(f"{PLAYER_ACTIONS[action]} always keeps its key.")
        else:
            self._show_controls(f"Press the new key for: {PLAYER_ACTIONS[action]}. Esc: Cancel")
            self._waiting_for = action

    def _choose_key(self, key: int) -> None:
        """The press that ``_waiting_for`` waited for. A refused key keeps waiting."""
        action = self._waiting_for
        if action is None or self.saved_keys is None or key == optional_arcade.arcade.key.ESCAPE:
            self._show_controls()
            return
        done, note = self.saved_keys.choose(action, key, self._fight_keys())
        self._show_controls(note)
        if not done:
            self._waiting_for = action

    def _fight_keys(self) -> dict[int, str]:
        """The keys an AutoAttack listens to itself, which are no actions: as the game's files say, and as the player in
        the room has them now."""
        from ..behaviours.auto_attack import skill_keys_of_the_game  # noqa: PLC0415
        from ..hud_model import find_player  # noqa: PLC0415

        keys = skill_keys_of_the_game()
        for behaviour in getattr(find_player(self.window), "mesh_behaviours_runtime", None) or ():
            for name, whose in (("heavy_key", "Heavy Strike"), ("guard_key", "Guard")):
                key = getattr(behaviour, name, None)
                if isinstance(key, int):
                    keys[key] = whose
        return keys

    def _new_save_slot_name(self) -> str:
        import datetime

        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        return f"save_{timestamp}"

    def _save_to_slot(self, slot_name: str) -> bool:
        self.window.save_manager.save_game(slot_name)
        logger.info("Saved game to '%s'", slot_name)
        self.state = "main"
        return True

    def _load_slot(self, slot_name: str) -> bool:
        from ..game_runtime.scene_flow import continue_game  # noqa: PLC0415

        if ask_about_unsaved_edits(self.window, "Load Game", lambda: continue_game(self.window.save_manager, slot_name)):
            return True
        continue_game(self.window.save_manager, slot_name)
        set_paused(self.window, False, "pause menu resume")
        self.visible = False
        return True

    def _adjust_setting(self, delta: float) -> bool:
        key, _label, kind = self._SETTINGS_ROWS[self._settings_index]
        if kind == "choice":  # (Left/Right: the previous/next option; the value is only its direction)
            return self._activate_action(self._settings_action_id(key), value=-1.0 if delta < 0 else 1.0)
        if kind != "slider":
            return True
        settings = self._runtime_settings()
        current = float(getattr(settings, key, 0.0))
        return self._activate_action(self._settings_action_id(key), value=current + float(delta))

    def _confirm_setting(self) -> bool:
        action_id = self._current_action_id()
        return self._activate_action(action_id) if action_id is not None else True

    def on_key_press(self, key: int, modifiers: int = 0) -> bool:
        if not self.visible:
            return False
        arcade_key = optional_arcade.arcade.key
        if self._waiting_for is not None:
            self._choose_key(int(key))
            return True
        if key in (arcade_key.UP, arcade_key.W):
            return self._handle_action("up")
        if key in (arcade_key.DOWN, arcade_key.S):
            return self._handle_action("down")
        if self.state == "settings" and key in (arcade_key.LEFT, arcade_key.MINUS):
            return self._handle_action("left", large_step=bool(modifiers & arcade_key.MOD_SHIFT))
        if self.state == "settings" and key in (arcade_key.RIGHT, arcade_key.EQUAL):
            return self._handle_action("right", large_step=bool(modifiers & arcade_key.MOD_SHIFT))
        if key in (arcade_key.ENTER, arcade_key.RETURN, arcade_key.SPACE):
            return self._handle_action("confirm")
        if key == arcade_key.ESCAPE:
            return self._handle_action("back")
        return True

    def on_mouse_press(self, x: float, y: float, button: int, modifiers: int = 0) -> bool:  # noqa: ARG002
        if not self.visible:
            return False
        if int(button) != int(optional_arcade.arcade.MOUSE_BUTTON_LEFT):
            return True
        layout = self.layout_current_state()
        target = layout.target_at(float(x), float(y))
        if target is None:
            if self._waiting_for is not None:  # (a click beside the list: never mind)
                self._show_controls()
            return True
        if self.state == "main":
            self.selected_index = target.index
            return self._activate_action(target.action_id)
        if self.state in {"save", "load"}:
            self.selected_save_index = target.index
            return self._activate_action(target.action_id)
        if self.state == "controls":
            self._controls_scroll.selected_index = target.index
            return self._activate_action(target.action_id)
        if self.state == "settings":
            self._settings_index = target.index
            widget = target.widget
            if isinstance(widget, Slider):
                if widget.on_mouse_press(float(x), float(y)):
                    widget.on_mouse_release(float(x), float(y))
                    return self._activate_action(target.action_id, value=widget.value)
                return True
            if isinstance(widget, Toggle):
                return self._activate_action(target.action_id)
            return self._activate_action(target.action_id)
        return True

    def on_mouse_scroll(self, x: float, y: float, scroll_x: float, scroll_y: float) -> bool:  # noqa: ARG002
        if not self.visible:
            return False
        layout = self.layout_current_state()
        if self.state == "settings" and scroll_y:
            # (rows that don't all fit: the wheel walks through them, stopping at the first and last rather than
            # wrapping as the arrow keys do: a wheel spun on past Back would jump to the top)
            step = -1 if scroll_y > 0 else 1
            if 0 <= self._settings_index + step < len(self._SETTINGS_ROWS):
                return self._move_selection(step)
            return True
        if self.state == "controls" and scroll_y and self._waiting_for is None:
            step = -1 if scroll_y > 0 else 1
            if 0 <= self._controls_scroll.selected_index + step < len(self._controls):
                return self._move_selection(step)
        if self.state not in {"save", "load"}:
            return True
        viewport = layout.list_viewport
        if viewport is None or not viewport.contains(float(x), float(y)):
            return True
        scroll = self._save_scroll if self.state == "save" else self._load_scroll
        if scroll.on_mouse_wheel(float(scroll_y)):
            self._invalidate_layout()
        return True
