"""Mesh Studio's lighting editor (TD3-T3d U3): a room's lights and how the room is lit, in the Lighting panel.

A 2D room: lighting on or off, the room light (away from lamps), shadows and their edges, and each light's colour,
size, flicker and shadows. An HD-2D room: only what its renderer reads (shadows on or off, their edges and strength,
each lamp's height and brightness) and which lights get one of the room's shadow maps
(``engine.hd2d.settings.scene_shadow_allocation``). Placing (``arm_light`` then a click), selecting, dragging a
light's middle or size handle (Studio's handle drag, ``handles`` / ``preview``), duplicating and deleting a light.
Every change is one catalogue edit (``add_light``, ``set_light``, ``duplicate_light``, ``remove_light``,
``set_room_lighting``, ``set_hd2d_shadows``) through Studio's ``_edit`` (one undo step).

The editor is owned by the Studio (``Studio.lighting``) and keeps its own state (the selected light, ``light``: an
index into the room's lights; lights are not objects); the Studio members it uses are pinned in
``tests/test_studio_units.py``.
"""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Any

import engine.optional_arcade as optional_arcade
from engine import project_ops as ops
from engine.hd2d import settings as hd2d_settings
from engine.studio_ui import C_MUTED, C_WARN, S_ACTIVE, S_BUTTON, gui

if TYPE_CHECKING:
    from engine.studio import Studio
    from engine.studio_inspector import Rows


_FLICKER_HELP = {
    "steady": "No flicker: a lamp, a magic light.",
    "candle": "A gentle, uneven waver; the lit area hardly moves.",
    "torch": "A lively flame with now and then a brighter moment.",
    "fire": "A restless blaze: a fireplace, a bonfire.",
    "faulty": "Steady, then now and then it stutters or drops out.",
    "custom": "Your own: set speed, brightness, reach and irregularity under More settings.",
}


def _brightness(light: dict[str, Any]) -> float:
    """An HD-2D lamp's brightness as its renderer reads it (``intensity``: 1 unless set; below 0 reads as 0)."""
    try:
        return max(0.0, float(light.get("intensity", 1.0)))
    except (TypeError, ValueError):  # (a light the renderer can't read: it skips it)
        return 1.0


def _dimmer(level: float) -> float:
    """One "Dimmer" step: x0.8 (to 2 places); from the smallest step (0.05) or anything that would not go lower, 0."""
    down = round(level * 0.8, 2)
    return down if 0.05 <= down < level else 0.0


def _brighter(level: float) -> float:
    """One "Brighter" step: x1.25 (to 2 places), from 0 too, up to 10."""
    return min(10.0, round(max(level, 0.05) * 1.25, 2))


def _colour_name(value: Any) -> str:
    rgb = ops.rgb(value)
    return next((name for name, hex_ in ops.LIGHT_COLOURS.items() if ops.rgb(hex_) == rgb), "custom")


# What an HD-2D room does with each light (engine.hd2d.settings.shadow_allocation), in Studio's words: a tag on the
# light's row in the list, and a note under its "Casts shadows" switch.
HD2D_SHADOW_TAGS = {hd2d_settings.SHADOW_MAP: " - shadows", hd2d_settings.OVER_SHADOW_LIMIT: " - no shadow map",
                    hd2d_settings.OVER_LIGHT_LIMIT: " - not lit", hd2d_settings.LIGHT_OFF: " - off"}
HD2D_SHADOW_NOTES = {
    hd2d_settings.SHADOW_MAP: (f"It casts shadows: one of the room's {hd2d_settings.MAX_SHADOW_LIGHTS} shadow maps "
                               "is its."),
    hd2d_settings.NO_SHADOWS: "It shines through walls (its shadows are off).",
    hd2d_settings.OVER_SHADOW_LIMIT: (f"It is set to cast shadows, but a room has {hd2d_settings.MAX_SHADOW_LIGHTS} "
                                      "shadow maps and lights earlier in the list have them: this one shines through "
                                      "walls. Turn shadows off on one of those to give it one."),
    hd2d_settings.OVER_LIGHT_LIMIT: (f"It gives no light: a room lights its first {hd2d_settings.MAX_LIGHTS} lamps "
                                     "and this one comes after them."),
    hd2d_settings.ROOM_SHADOWS_OFF: "The room's shadows are off (Shadows on, above, turns them on): it shines through "
                                    "walls.",
}
# The room's 2D lighting settings an HD-2D room keeps but doesn't use (hd2d_settings.IGNORED_ROOM_SETTINGS), named.
HD2D_UNUSED_NAMES = {"lighting_enabled": "lighting on/off", "lighting_ambient_color": "room light",
                     "lighting_shadows_mode": "shadows on/off", "lighting_shadow_edge": "edge width",
                     "lighting_shadow_quality": "shadow quality", "lighting_character_shadows": "characters' shadows"}


def hd2d_shadow_summary(allocation: list[str], room_shadows: bool = True) -> str:
    """One line for an HD-2D room's lights: how many of its shadow maps are in use, and who asks without getting one
    (with the room's shadows off, that none are drawn)."""
    used = allocation.count(hd2d_settings.SHADOW_MAP)
    left_out = allocation.count(hd2d_settings.OVER_SHADOW_LIMIT)
    text = (f"Shadow maps: {used} of {hd2d_settings.MAX_SHADOW_LIGHTS} in use." if room_shadows else
            "Shadows are off in this room: every light shines through walls.")
    if left_out:
        text += (f" {left_out} more light{'s' if left_out > 1 else ''} set to cast shadows "
                 f"{'get' if left_out > 1 else 'gets'} none and {'shine' if left_out > 1 else 'shines'} through walls.")
    unlit = allocation.count(hd2d_settings.OVER_LIGHT_LIMIT)
    if unlit:
        text += f" {unlit} light{'s' if unlit > 1 else ''} past the first {hd2d_settings.MAX_LIGHTS} give no light."
    return text


class LightingEditor:
    def __init__(self, studio: Studio) -> None:
        self.studio = studio
        self.light: int | None = None  # the selected light (Lighting panel); lights are not objects

    def open_lighting(self) -> None:
        self.studio._flush_fields()
        self.studio.panel = "inspect" if self.studio.panel == "lighting" else "lighting"
        self.light, self.studio.selected = None, None
        if (self.studio.place_prefab or {}).get("built_in") != "pickup":  # (an item to put in the room: _rebuild ends that, and says so)
            self.studio.place_prefab = None
        if self.studio.tool == "light" or self.studio.panel == "lighting":
            self.studio.tool = "select"
        self.studio._rebuild()

    def _room_settings(self) -> dict[str, Any]:
        settings = self.studio.project.scene().get("settings")
        return settings if isinstance(settings, dict) else {}

    def _lit(self) -> bool:
        return bool(getattr(getattr(self.studio.window, "lighting", None), "enabled", False))

    def set_room_lighting(self, ok: str, **change: Any) -> None:
        # Switching a room's lighting on from a dark project default would show a black room: give it night light.
        if change.get("enabled") and "lighting_ambient_color" not in self._room_settings() and "ambient" not in change:
            change["ambient"] = "Night"
        self.studio._edit(lambda s: ops.set_room_lighting(s, **change), ok)

    def _shift_ambient(self, factor: float) -> None:
        now = self._room_settings().get("lighting_ambient_color") or list(getattr(self.studio.window.lighting, "ambient_color", (10, 10, 10)))
        value = [max(0, min(255, round(max(c, 4) * factor))) for c in ops.rgb(now)]
        self.set_room_lighting("Room light changed.", ambient=value)

    def arm_light(self) -> None:
        self.studio._flush_fields()
        self.studio.tool, self.studio.place_prefab, self.light = "light", None, None
        self.studio._rebuild()
        self.studio._say("Click the map to place a light. Esc cancels.")

    def place_light(self, wx: float, wy: float) -> None:
        self.studio.tool = "select"
        turn_on = not self.studio.hd2d.active and not self._lit()  # (an HD-2D room's lights are always lit)

        def change(scene: dict[str, Any]) -> dict[str, Any]:
            out, self.light = ops.add_light(scene, wx, wy)
            if turn_on:
                extra = {} if "lighting_ambient_color" in (out.get("settings") or {}) else {"ambient": "Night"}
                out = ops.set_room_lighting(out, enabled=True, **extra)
            return out

        self.studio._edit(change, "Light placed" + (" and lighting turned on for this room" if turn_on else "")
                          + ". Drag its middle to move it, its edge handle to resize it.")

    def set_light(self, ok: str, **fields: Any) -> None:
        index = self.light
        if index is not None:
            self.studio._edit(lambda s: ops.set_light(s, index, **fields), ok)

    def duplicate_light(self) -> None:
        index = self.light
        if index is None:
            return

        def change(scene: dict[str, Any]) -> dict[str, Any]:
            out, self.light = ops.duplicate_light(scene, index)
            return out

        self.studio._edit(change, "Light duplicated.")

    def delete_light(self) -> None:
        index, self.light = self.light, None
        if index is not None:
            self.studio._edit(lambda s: ops.remove_light(s, index), "Light deleted.")

    def handles(self) -> list[dict[str, Any]]:
        """The selected light's size handle first (it sits on the ring), then every light's middle."""
        out: list[dict[str, Any]] = []
        drag = self.studio.handle_drag
        items = [dict(drag["cfg"]) if drag and drag.get("light") == i else light
                 for i, light in enumerate(ops.lights(self.studio.project.scene()))]
        order = sorted(range(len(items)), key=lambda i: i != self.light)
        for i in order:
            light = items[i]
            if not isinstance(light, dict) or "x" not in light:
                continue
            x, y = float(light.get("x", 0)), float(light.get("y", 0))
            if i == self.light:
                out.append({"name": "light_size", "light": i, "x": x + float(light.get("radius", 100)), "y": y})
            out.append({"name": "light_move", "light": i, "x": x, "y": y})
        return out

    def preview(self) -> None:
        """Show a light being dragged straight away, without making an undo step per mouse move."""
        drag = self.studio.handle_drag
        lighting = getattr(self.studio.window, "lighting", None)
        if drag is None or lighting is None:
            return
        items = [dict(drag["cfg"]) if i == drag["light"] else light for i, light in enumerate(ops.lights(self.studio.project.scene()))]
        lighting.configure_scene_lights(items)

    def draw(self) -> None:
        a = optional_arcade.arcade
        drag = self.studio.handle_drag
        for i, light in enumerate(ops.lights(self.studio.project.scene())):
            if not isinstance(light, dict) or "x" not in light:
                continue
            if drag and drag.get("light") == i:
                light = drag["cfg"]
            r, g, b = ops.rgb(light.get("color"))
            x, y, radius = float(light.get("x", 0)), float(light.get("y", 0)), float(light.get("radius", 100))
            chosen = i == self.light
            a.draw_circle_outline(x, y, radius, (r, g, b, 230 if chosen else 120), (3 if chosen else 1) / self.studio.zoom)
            a.draw_circle_filled(x, y, 9 / self.studio.zoom, (r, g, b))
            self.studio._text(f"light:{i}", f"Light {i + 1}" + (" (flickers)" if light.get("flicker_enabled") else ""),
                       x, y + 14 / self.studio.zoom, (255, 230, 150))

    def section(self, rows: Rows, width: int) -> None:
        settings, scene = self._room_settings(), self.studio.project.scene()
        rows.add(self.studio._label("Lighting", bold=True, size=12))
        if self.studio.hd2d.active:  # (M17-L3 C3: only what the HD-2D renderer reads)
            self._hd2d_room_lighting(rows, settings, width)
        else:
            self._room_lighting(rows, settings, scene, width)
        rows.add(gui.UISpace(height=6))
        items = ops.lights(scene)
        row = gui.UIBoxLayout(vertical=False, space_between=6)
        row.add(self.studio._label(f"Lights ({len(items)})", bold=True, size=11, width=width - 110))
        row.add(self.studio._button("+ Add light", self.arm_light, width=104, style=S_ACTIVE if self.studio.tool == "light" else S_BUTTON))
        rows.add(row)
        allocation = self._hd2d_shadow_allocation()
        if allocation:
            summary = hd2d_shadow_summary(allocation, hd2d_settings.room_shadows(scene))
            rows.add(self.studio._label(summary, color=C_WARN if hd2d_settings.OVER_SHADOW_LIMIT in allocation else C_MUTED,
                                 size=9, width=width))
        for i, light in enumerate(items):
            if isinstance(light, dict):
                text = f"Light {i + 1}: {_colour_name(light.get('color'))}, size {float(light.get('radius', 0)):g}"
                if allocation and light.get("type") == "ambient":  # (no size: it tints the room's light)
                    text = f"Light {i + 1}: room light colour ({_colour_name(light.get('color'))})"
                if allocation:
                    text += HD2D_SHADOW_TAGS.get(allocation[i], "")
                rows.add(self.studio._button(text, partial(self._select_light, i), width=width,
                                      style=S_ACTIVE if i == self.light else S_BUTTON))
        if self.light is not None and self.light < len(items):
            self._light_inspector(rows, items[self.light], width, allocation[self.light] if allocation else None)
        rows.add(self.studio._label("While this panel is open, clicks on the map work on lights.", color=C_MUTED, size=9, width=width))
        rows.add(self.studio._button("Done", self.open_lighting, width=80))

    def _room_lighting(self, rows: Rows, settings: dict[str, Any], scene: dict[str, Any], width: int) -> None:
        """A 2D room's lighting: on/off, the room light, shadows (engine.lighting)."""
        third, fifth = (width - 8) // 3, (width - 16) // 5
        own = settings.get("lighting_enabled")
        state = "On: dark away from lights." if self._lit() else "Off: everything is fully lit."
        rows.add(self.studio._label(state + ("" if own is not None else " (the project's setting)"), color=C_MUTED, size=9, width=width))
        row = gui.UIBoxLayout(vertical=False, space_between=4)
        for text, enabled, said in (("On", True, "Lighting on in this room."), ("Off", False, "Lighting off in this room."),
                                    ("As project", None, "Lighting follows the project.")):
            row.add(self.studio._button(text, partial(self.set_room_lighting, said, enabled=enabled), width=third,
                                 style=S_ACTIVE if own is enabled else S_BUTTON))
        rows.add(row)
        rows.add(self.studio._label("Room light (away from lamps)", color=C_MUTED, size=10))
        ambient = settings.get("lighting_ambient_color")
        row = gui.UIBoxLayout(vertical=False, space_between=4)
        for name, preset in ops.AMBIENT_PRESETS.items():
            row.add(self.studio._button(name, partial(self.set_room_lighting, f"Room light: {name}.", ambient=name), width=fifth,
                                 style=S_ACTIVE if ambient == preset else S_BUTTON))
        rows.add(row)
        row = gui.UIBoxLayout(vertical=False, space_between=4)
        row.add(self.studio._button("Darker", lambda: self._shift_ambient(0.7), width=third))
        row.add(self.studio._button("Brighter", lambda: self._shift_ambient(1.4), width=third))
        row.add(self.studio._button("Project's", lambda: self.set_room_lighting("Room light follows the project.", ambient=None),
                             width=third, style=S_ACTIVE if ambient is None else S_BUTTON))
        rows.add(row)
        shadows = settings.get("lighting_shadows_mode")
        row = gui.UIBoxLayout(vertical=False, space_between=4)
        for text, mode, said in (("Shadows on", "hard", "Shadows on."), ("Shadows off", "none", "Shadows off."),
                                 ("Project's", None, "Shadows follow the project.")):
            row.add(self.studio._button(text, partial(self.set_room_lighting, said, shadows=mode), width=third,
                                 style=S_ACTIVE if shadows == mode else S_BUTTON))
        rows.add(row)
        if shadows != "none":
            softness = settings.get("lighting_shadow_softness")
            project_softness = getattr(getattr(self.studio.window, "engine_config", None), "lighting_shadow_softness", "sharp")
            rows.add(self.studio._label("Shadow edges", color=C_MUTED, size=10))
            row = gui.UIBoxLayout(vertical=False, space_between=4)
            for text, value in (("Sharp", "sharp"), ("Soft", "soft"), ("Softer", "softer")):
                active = (softness or project_softness) == value
                row.add(self.studio._button(text, partial(self.set_room_lighting, f"Shadow edges: {text.lower()}.", softness=value),
                                     width=third, style=S_ACTIVE if active else S_BUTTON))
            rows.add(row)
            rows.add(self.studio._label({"sharp": "Sharp: crisp boundaries.", "soft": "Soft: gently feathered boundaries.",
                                  "softer": "Softer: broad, atmospheric boundaries."}[softness or project_softness],
                                 color=C_MUTED, size=9, width=width))
            self._shadow_fine_tune(rows, settings, width)
        if isinstance(scene.get("occluders"), list):
            rows.add(self.studio._label(f"Shadows come from {len(scene['occluders'])} hand-drawn shape(s) made in the classic editor, "
                                 "not from the map's walls.", color=C_MUTED, size=9, width=width))
        else:
            rows.add(self.studio._label("Walls on the map block each light: a wall's shadow takes away only that light, "
                                 "never the room light.", color=C_MUTED, size=9, width=width))

    def _hd2d_room_lighting(self, rows: Rows, settings: dict[str, Any], width: int) -> None:
        """An HD-2D room's lighting, as its renderer reads it: shadows on or off (settings.hd2d.shadows), their edges
        and strength. Its lights are always lit, its daylight and ambient light are Sun and sky's (Environment), and
        the 2D settings it doesn't use are named, their values kept (engine.hd2d.settings.IGNORED_ROOM_SETTINGS)."""
        third = (width - 8) // 3
        rows.add(self.studio._label("An HD-2D room's lights are always lit (each light has its own On switch). Its daylight "
                             "and the light away from lamps are set in Environment > Sun and sky.",
                             color=C_MUTED, size=9, width=width))
        on = hd2d_settings.room_shadows(self.studio.project.scene())
        row = gui.UIBoxLayout(vertical=False, space_between=4)
        for text, value, said in (("Shadows on", True, "Shadows on: the sun and the lamps with shadow maps cast them."),
                                  ("Shadows off", False, "Shadows off: no shadows in this room, from the sun or "
                                                         "any lamp.")):
            row.add(self.studio._button(text, partial(self._set_hd2d_shadows, value, said), width=(width - 4) // 2,
                                 style=S_ACTIVE if on is value else S_BUTTON))
        rows.add(row)
        if on:
            softness = settings.get("lighting_shadow_softness")
            softness = softness if softness in ops.SHADOW_SOFTNESS else "sharp"  # (as the renderer reads it)
            rows.add(self.studio._label("Shadow edges", color=C_MUTED, size=10))
            row = gui.UIBoxLayout(vertical=False, space_between=4)
            for text, preset in (("Sharp", "sharp"), ("Soft", "soft"), ("Softer", "softer")):
                row.add(self.studio._button(text, partial(self.set_room_lighting, f"Shadow edges: {text.lower()}.", softness=preset),
                                     width=third, style=S_ACTIVE if softness == preset else S_BUTTON))
            rows.add(row)
            rows.add(self.studio._label({"sharp": "Sharp: crisp edges.", "soft": "Soft: feathered edges.",
                                  "softer": "Softer: the sun's shadows broader still; lamps' as Soft."}[softness],
                                 color=C_MUTED, size=9, width=width))
            self.studio._labeled(rows, "Strength (0-1, 1: full)", self.studio._field(
                f"{float(settings.get('lighting_shadow_strength', 1.0)):g}",
                lambda v: self.set_room_lighting("Shadow strength changed.", shadow_strength=v), width=width - 122,
                key="shadow_strength_room", number=True), width)
        rows.add(self.studio._label("The room's structures block the sun and each lamp that has a shadow map; characters "
                             "cast the sun's shadows only.", color=C_MUTED, size=9, width=width))
        kept = [HD2D_UNUSED_NAMES[key] for key in hd2d_settings.IGNORED_ROOM_SETTINGS if key in settings]
        rows.add(self.studio._label("Not in HD-2D rooms: lighting on/off, room light presets, shadow edge width and quality, "
                             "characters' lamp shadows, flicker." + (f" This room keeps its 2D {', '.join(kept)} "
                                                                     "for 2D lighting; unused here." if kept else ""),
                             color=C_MUTED, size=9, width=width))

    def _set_hd2d_shadows(self, on: bool, said: str) -> None:
        self.studio._edit(lambda s: ops.set_hd2d_shadows(s, on), said)

    def _shadow_fine_tune(self, rows: Rows, settings: dict[str, Any], width: int) -> None:
        """The collapsed "Fine-tune shadows": edge width, strength, quality, characters' shadows."""
        more = self.studio.expanded == "shadow_fine"
        rows.add(self.studio._button(("v " if more else "> ") + "Fine-tune shadows", lambda: self.studio._toggle_expand("shadow_fine"),
                              width=width))
        if not more:
            return
        field_w, third = width - 122, (width - 8) // 3
        edge = settings.get("lighting_shadow_edge")
        self.studio._labeled(rows, "Edge width (px, empty: as the preset)", self.studio._field(
            "" if edge is None else f"{float(edge):g}",
            lambda v: self.set_room_lighting("Shadow edge changed.", edge=v.strip() or None), width=field_w, key="shadow_edge", number=True), width)
        self.studio._labeled(rows, "Strength (0-1, 1: walls block all)", self.studio._field(
            f"{float(settings.get('lighting_shadow_strength', 1.0)):g}",
            lambda v: self.set_room_lighting("Shadow strength changed.", shadow_strength=v), width=field_w,
            key="shadow_strength_room", number=True), width)
        quality = settings.get("lighting_shadow_quality", "normal")
        row = gui.UIBoxLayout(vertical=False, space_between=4)
        for name in ("low", "normal", "high"):
            row.add(self.studio._button(name.capitalize(), partial(self.set_room_lighting, f"Shadow quality: {name}.", quality=name),
                                 width=third, style=S_ACTIVE if quality == name else S_BUTTON))
        rows.add(row)
        rows.add(self.studio._label("Quality: smoother soft edges cost a little more each frame.", color=C_MUTED, size=9, width=width))
        rows.add(self.studio._toggle("Characters cast shadows", settings.get("lighting_character_shadows") is not False,
                              lambda on: self.set_room_lighting("Characters cast shadows." if on else "No character shadows here.",
                                                                character_shadows=on), width))

    def _set_light_field(self, key: str, text: str) -> None:
        self.set_light("Changed.", **{key: text})

    def _set_light_height(self, text: str) -> None:
        try:
            metres = float(text)
        except ValueError:
            self.studio._say("The height is a number of metres, like 2.5.", ok=False)
            return
        self.set_light(f"The lamp now hangs {metres:g} m up.", elevation=metres * 32.0)

    def _flicker_rows(self, rows: Rows, light: dict[str, Any], width: int) -> None:
        """Flicker: a preset (what a creator usually wants), then how strong; fine values under More settings."""
        from engine.lighting.flicker import FLICKER_LABELS  # noqa: PLC0415

        third = (width - 8) // 3
        current = ops.flicker_name(light)
        rows.add(self.studio._label("Flicker", color=C_MUTED, size=10))
        for names in (("steady", "candle", "torch"), ("fire", "faulty", "custom")):
            row = gui.UIBoxLayout(vertical=False, space_between=4)
            for name in names:
                row.add(self.studio._button(FLICKER_LABELS[name], partial(self.set_light, f"Flicker: {FLICKER_LABELS[name].lower()}.",
                                                                   flicker=name),
                                     width=third, style=S_ACTIVE if current == name else S_BUTTON))
            rows.add(row)
        rows.add(self.studio._label(_FLICKER_HELP[current], color=C_MUTED, size=9, width=width))
        if current == "steady":
            return
        strength = float(light.get("flicker_strength", 1.0))
        row = gui.UIBoxLayout(vertical=False, space_between=4)
        row.add(self.studio._button("Calmer", lambda: self.set_light("Calmer.", flicker_strength=max(0.1, round(strength * 0.75, 2))),
                             width=third))
        row.add(self.studio._label(f"strength {strength:g}x", color=C_MUTED, size=10, width=third))
        row.add(self.studio._button("Livelier", lambda: self.set_light("Livelier.", flicker_strength=min(3.0, round(strength * 1.33, 2))),
                             width=third))
        rows.add(row)

    def _select_light(self, index: int) -> None:
        self.studio._flush_fields()
        self.light = None if self.light == index else index
        self.studio._rebuild()

    def _hd2d_shadow_allocation(self) -> list[str]:
        """In an HD-2D room, what the room does with each light (engine.hd2d.settings.scene_shadow_allocation: the
        reading the renderer gets); in a 2D room, nothing (its lighting has its own rules)."""
        return hd2d_settings.scene_shadow_allocation(self.studio.project.scene()) if self.studio.hd2d.active else []

    def _light_inspector(self, rows: Rows, light: dict[str, Any], width: int, allocation: str | None = None) -> None:
        third = (width - 8) // 3
        rows.add(gui.UISpace(height=4))
        rows.add(self.studio._label(f"Light {(self.light or 0) + 1}", bold=True, size=12))
        hd2d = self.studio.hd2d.active
        current = ops.rgb(light.get("color"))
        names = list(ops.LIGHT_COLOURS)
        for start in (0, 3):
            row = gui.UIBoxLayout(vertical=False, space_between=4)
            for name in names[start:start + 3]:
                row.add(self.studio._button(name, partial(self.set_light, f"{name} light.", color=name), width=third,
                                     style=S_ACTIVE if ops.rgb(ops.LIGHT_COLOURS[name]) == current else S_BUTTON))
            rows.add(row)
        if hd2d and light.get("type") == "ambient":  # the room light's colour: no place, size, brightness or shadows
            self._hd2d_room_light_inspector(rows, light, width, current)
            return
        radius = float(light.get("radius", 100))
        row = gui.UIBoxLayout(vertical=False, space_between=4)
        row.add(self.studio._button("Smaller", lambda: self.set_light("Smaller.", radius=max(8, round(radius * 0.8))), width=third))
        row.add(self.studio._label(f"size {radius:g}", color=C_MUTED, size=10, width=third))
        row.add(self.studio._button("Bigger", lambda: self.set_light("Bigger.", radius=min(4000, round(radius * 1.25))), width=third))
        rows.add(row)
        if hd2d:
            self._hd2d_lamp_rows(rows, light, width, allocation)
        else:
            self._flicker_rows(rows, light, width)
        half = (width - 6) // 2
        row = gui.UIBoxLayout(vertical=False, space_between=6)
        row.add(self.studio._toggle("On", light.get("enabled", True) is not False,
                             lambda on: self.set_light("Light on." if on else "Light off (kept, not deleted).", enabled=on), half))
        said = (("Set to cast shadows.", "Set not to cast shadows: it shines through walls.") if hd2d else
                ("Walls block it.", "It shines through walls."))  # (HD-2D: the note below says what it gets)
        row.add(self.studio._toggle("Casts shadows", light.get("shadows", True) is not False,
                             lambda on: self.set_light(said[0] if on else said[1], shadows=on), half))
        rows.add(row)
        if allocation in HD2D_SHADOW_NOTES:  # (an HD-2D room: what the renderer actually does with this light)
            warn = allocation in (hd2d_settings.OVER_SHADOW_LIMIT, hd2d_settings.OVER_LIGHT_LIMIT)
            rows.add(self.studio._label(HD2D_SHADOW_NOTES[allocation], color=C_WARN if warn else C_MUTED, size=9, width=width))
        row = gui.UIBoxLayout(vertical=False, space_between=6)
        row.add(self.studio._button("Duplicate", self.duplicate_light, width=(width - 6) // 2))
        row.add(self.studio._button("Delete", self.delete_light, width=(width - 6) // 2))
        rows.add(row)
        more = self.studio.expanded == "light_more"
        rows.add(self.studio._button(("v " if more else "> ") + "More settings", lambda: self.studio._toggle_expand("light_more"), width=width))
        if not more:
            return
        field_w = width - 122
        for label, key in (("X", "x"), ("Y", "y"), ("Size", "radius")):
            self.studio._labeled(rows, label, self.studio._field(f"{float(light.get(key) or 0):g}", partial(self._set_light_field, key),
                                                   width=field_w, key=f"light_{key}", number=True), width)
        if hd2d:  # an HD-2D lamp hangs above the ground (1.5 m unless set) and shines this brightly
            height = float(light.get("elevation", 48.0) or 0.0) / 32.0
            self.studio._labeled(rows, "Height (m)", self.studio._field(f"{height:g}", self._set_light_height, width=field_w,
                                                          key="light_height", number=True), width)
            self.studio._labeled(rows, "Brightness (0-10)", self.studio._field(
                f"{_brightness(light):g}", lambda v: self.set_light(f"Brightness {v.strip()}x.", intensity=v.strip()),
                width=field_w, key="light_intensity", number=True), width)
        elif light.get("flicker_enabled"):  # (HD-2D lamps don't flicker: _hd2d_lamp_rows says so)
            from engine.lighting.flicker import FLICKER_PRESETS, flicker_profile  # noqa: PLC0415

            profile = flicker_profile(light) or FLICKER_PRESETS["torch"]
            rows.add(self.studio._label("Flicker (changing one makes a custom flicker)", color=C_MUTED, size=10, width=width))
            for label, key, value in (("Speed (wavers/s)", "flicker_speed", profile.speed),
                                      ("Brightness (0-1)", "flicker_brightness", profile.brightness),
                                      ("Reach (0-0.5)", "flicker_reach", profile.reach),
                                      ("Irregularity (0-1)", "flicker_irregularity", profile.irregularity)):
                self.studio._labeled(rows, label, self.studio._field(f"{float(value):g}", partial(self._set_light_field, key),
                                                       width=field_w, key=f"light_{key}", number=True), width)
        self.studio._labeled(rows, "Colour (R, G, B)", self.studio._field(", ".join(str(c) for c in current),
                      lambda v: self.set_light("Colour changed.", color=[p.strip() for p in v.split(",")]),
                      width=field_w, key="light_rgb"), width)

    def _hd2d_lamp_rows(self, rows: Rows, light: dict[str, Any], width: int, allocation: str | None) -> None:
        """An HD-2D lamp's brightness (its ``intensity``, 0-10: 1 normal), and its flicker named as not shown (HD-2D
        lamps shine steadily; a 2D flicker is kept for 2D rooms)."""
        from engine.lighting.flicker import FLICKER_LABELS  # noqa: PLC0415

        third = (width - 8) // 3
        level = _brightness(light)
        row = gui.UIBoxLayout(vertical=False, space_between=4)
        down, up = _dimmer(level), _brighter(level)
        row.add(self.studio._button("Dimmer", lambda: self.set_light(f"Brightness {down:g}x.", intensity=down), width=third,
                             disabled=level <= 0.0))
        row.add(self.studio._label(f"brightness {level:g}x", color=C_MUTED, size=10, width=third))
        row.add(self.studio._button("Brighter", lambda: self.set_light(f"Brightness {up:g}x.", intensity=up), width=third,
                             disabled=level >= 10.0))
        rows.add(row)
        if level <= 0.0:
            rows.add(self.studio._label("At brightness 0 it gives no light" + (", but still holds one of the room's shadow "
                                 "maps." if allocation == hd2d_settings.SHADOW_MAP else "."), color=C_WARN, size=9,
                                 width=width))
        flicker = ops.flicker_name(light)
        rows.add(self.studio._label("Flicker: none in HD-2D rooms, lamps shine steadily." + (
            f" This light keeps its {FLICKER_LABELS[flicker].lower()} flicker for 2D." if flicker != "steady" else ""),
            color=C_MUTED, size=9, width=width))

    def _hd2d_room_light_inspector(self, rows: Rows, light: dict[str, Any], width: int, current: list[int]) -> None:
        """An HD-2D room's ``"type": "ambient"`` light: its colour tints the light away from lamps (how bright that
        is: Sun and sky's Ambient light). Colour and on/off only: it has no place, size or shadows."""
        rows.add(self.studio._label("The room light's colour: it tints the light away from lamps. How bright that is: "
                             "Environment > Sun and sky > Ambient light.", color=C_MUTED, size=9, width=width))
        rows.add(self.studio._toggle("On", light.get("enabled", True) is not False, lambda on: self.set_light(
            "Room light colour on." if on else "Room light colour off (kept, not deleted).", enabled=on), width))
        rows.add(self.studio._button("Delete", self.delete_light, width=(width - 6) // 2))
        self.studio._labeled(rows, "Colour (R, G, B)", self.studio._field(", ".join(str(c) for c in current),
                      lambda v: self.set_light("Colour changed.", color=[p.strip() for p in v.split(",")]),
                      width=width - 122, key="light_rgb"), width)
