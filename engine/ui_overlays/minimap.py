from __future__ import annotations

from typing import Any

import engine.optional_arcade as optional_arcade

from .. import minimap as model
from ..hd2d.world import World
from ..hud_model import find_player
from ..i18n import tr
from ..pathfinding import build_nav_grid_from_tilemap_instance
from ..room_name_card import world_label
from ..scene_entity_gating import entity_hidden_by_show_when
from ..text_draw import TextCache, draw_text_cached
from . import game_theme
from .combat_events import CombatEventOverlay
from .common import _draw_rectangle_filled
from .hud import HUD_GAP, _box

MARGIN = 12.0  # from the window's right and bottom edges
DOORS = ("SceneTransition", "SceneExit")

Mark = tuple[str, float, float, str]  # (kind "player" or "door", 0..1 across the picture, 0..1 down it, label)


def label_x(x: float, text_w: float, left: float, right: float) -> float:
    """The middle of a ``text_w`` wide label wanted at ``x``, kept inside ``left``..``right``; one wider than that
    overflows to the left (onto the screen: the map is at the window's right)."""
    return max(min(x, right - text_w / 2), min(left + text_w / 2, right - text_w / 2))


class MinimapOverlay(CombatEventOverlay):
    """The room's minimap (config ``minimap``, room ``settings.minimap: false``: engine.minimap): its collision picture
    at the bottom right, the player and the doors on it, kept clear of the boxes the HUD drew (``player_hud.drawn``) and
    the room-name card. Baked when a room loads and again when ``World.set_hidden`` changes (a ``show_when``). Never
    blocks input; nothing while editing, in a room without a player or without collision data. A game reskins it by
    replacing ``MinimapOverlay.draw_minimap``; ``ui_theme.minimap`` styles the box."""

    CONFIG_KEY = model.KEY

    def __init__(self, window: Any) -> None:
        super().__init__(window)
        self.bake: model.Bake | None = None
        self.drawn: tuple[float, float, float, float] | None = None  # (left, bottom, right, top) last drawn
        self._seen: tuple[Any, Any, Any] = (None, None, None)  # (room, World, its hidden structures) baked
        self._doors: list[tuple[Any, str]] = []  # (door sprite, its label)
        self._texture: tuple[Any, Any] = (None, None)  # (bake, its texture)
        self._text_cache = TextCache()

    def _on(self) -> bool:
        settings = getattr(getattr(self.window, "scene_controller", None), "scene_settings", None)
        menu = getattr(self.window, "main_menu_overlay", None)
        ui = getattr(self.window, "ui_controller", None)
        dialogue = getattr(ui, "dialogue_box", None)  # (its box covers the map)
        panel = getattr(ui, "character_panel", None)  # (it and the quest log open at the bottom right too, over the map)
        log = getattr(ui, "quest_log", None)
        return (self._enabled() and not (isinstance(settings, dict) and settings.get(model.KEY) is False)
                and not getattr(menu, "visible", False) and not (dialogue is not None and dialogue.is_active())
                and not getattr(panel, "visible", False) and not (log is not None and log.is_visible())
                and find_player(self.window) is not None)

    def update(self, dt: float) -> None:  # noqa: ARG002
        self._track(subscribe=False)
        if not self._on():
            self.bake, self._seen = None, (None, None, None)
            return
        world = getattr(self.window, "hd2d_world", None)
        seen = (self._room, world, getattr(world, "hidden", None))
        if seen[0] is self._seen[0] and seen[1] is self._seen[1] and seen[2] == self._seen[2]:
            return
        self._seen = seen
        controller = self.window.scene_controller
        if isinstance(world, World):
            self.bake = model.bake_hd2d(world)
        else:
            self.bake = model.bake_grid(build_nav_grid_from_tilemap_instance(getattr(controller, "tilemap_instance", None)))
        wc = getattr(self.window, "world_controller", None)
        self._doors = []
        for sprite in getattr(controller, "all_sprites", ()):
            for name in DOORS:
                if name in (getattr(sprite, "mesh_behaviours", None) or ()):
                    data = getattr(sprite, "mesh_entity_data", None) or {}
                    target = ((data.get("behaviour_config") or {}).get(name) or {}).get("target_scene")
                    self._doors.append((sprite, tr(world_label(wc, target)) if isinstance(target, str) and target else ""))
                    break

    def marks(self) -> list[Mark]:
        """What stands on the picture now: the doors the flags leave there, then the player."""
        if self.bake is None:
            return []
        from ..scene_entity_gating import runtime_entity_passes_flag_gates  # noqa: PLC0415

        get_flag = getattr(self.window, "get_flag", None)
        out: list[Mark] = []
        for sprite, label in self._doors:
            if entity_hidden_by_show_when(sprite) or (
                    callable(get_flag) and not runtime_entity_passes_flag_gates(sprite, get_flag=get_flag)):
                continue
            out.append(("door", *self.bake.to_image(float(sprite.center_x), float(sprite.center_y)), label))
        player = find_player(self.window)
        if player is not None:
            out.append(("player", *self.bake.to_image(float(player.center_x), float(player.center_y)), ""))
        return out

    def draw(self) -> None:
        self.drawn = None
        if self.bake is None or not self._on() or getattr(self.window, "game_over", False):
            return
        self.draw_minimap(self.bake, self.marks())

    def place(self, width: float, height: float) -> tuple[float, float, float, float] | None:
        """A ``width`` x ``height`` box's (left, bottom, right, top) at the bottom right, raised above every box the HUD
        and the room-name card drew (None: no room for it in the window)."""
        window = self.window
        right = float(window.width) - MARGIN
        left, bottom = right - width, MARGIN
        hud = getattr(getattr(window, "player_hud", None), "drawn", None) or {}
        boxes = [rect[1:] for rect in hud.values()]
        card = getattr(getattr(window, "room_name_card_overlay", None), "drawn", None)
        boxes += [card] if card else []
        moved = True
        while moved:
            moved = False
            for b_left, b_bottom, b_right, b_top in boxes:
                if b_left < right and b_right > left and b_bottom < bottom + height and b_top > bottom:
                    bottom, moved = b_top + HUD_GAP, True
        if bottom + height > float(window.height) or left < 0:
            return None
        return left, bottom, right, bottom + height

    def draw_minimap(self, bake: model.Bake, marks: list[Mark]) -> None:
        """Draw the picture ``bake`` and ``marks`` (see ``marks``). Replace it to give a game its own minimap; set
        ``self.drawn`` to the box taken."""
        window = self.window
        style = game_theme.style(window, "minimap")
        pad_x, pad_y = style.pad
        long_side = max(32.0, min(160.0, 0.3 * float(window.width), 0.3 * float(window.height)))
        aspect = bake.image.width / bake.image.height
        pic_w, pic_h = (long_side, long_side / aspect) if aspect >= 1 else (long_side * aspect, long_side)
        width, height = float(round(pic_w + 2 * pad_x)), float(round(pic_h + 2 * pad_y))
        box = self.place(width, height)
        if box is None:
            return
        left, bottom, right, top = box
        _box(window, style, left, bottom, right, top, width=width, height=height, fill=style.fill, outline=style.outline)
        texture_class = getattr(optional_arcade.arcade, "Texture", None)
        if self._texture[0] is not bake:
            self._texture = (bake, texture_class(bake.image) if texture_class is not None else None)
        pic_left, pic_top = left + pad_x, top - pad_y
        if self._texture[1] is not None:
            optional_arcade.draw_texture_rect_compat(pic_left + pic_w / 2, pic_top - pic_h / 2, pic_w, pic_h,
                                                     self._texture[1], pixelated=True)
        for kind, u, v, label in marks:
            if not (0.0 <= u <= 1.0 and 0.0 <= v <= 1.0):
                continue
            x, y = pic_left + u * pic_w, pic_top - v * pic_h
            half = 3.0 if kind == "player" else 2.0
            _draw_rectangle_filled(center_x=x, center_y=y, width=2 * half, height=2 * half,
                                   color=style.accent if kind == "player" else style.text)
            if label:  # (kept inside the box: its middle clamped by its measured width, below the mark at the top)
                text_w, text_h = game_theme.measure(window, label, style.font, style.font_size)
                lx = label_x(x, text_w, pic_left, pic_left + pic_w)
                above = y + half + 2
                ly = above if above + text_h <= pic_top else y - half - 2 - text_h
                draw_text_cached(label, lx, max(ly, pic_top - pic_h), color=style.text, font_size=style.font_size,
                                 anchor_x="center", anchor_y="bottom", font_name=style.font, cache=self._text_cache)
        self.drawn = box
