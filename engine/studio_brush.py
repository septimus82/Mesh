"""Mesh Studio's ground brush in the HD-2D view (TD3-T3d U2, moved out of ``engine.studio_hd2d.Hd2dView``):
sculpting the ground (Milestone 20A/20B), painting it (20C) and scattering decoration over it (20D), with the brush's
settings, a live stroke (begin, dabs, flush, end, cancel), clearing paint and scatter, the edges, settling what a
stroke left out of place, and their panel sections.

``Hd2dView`` owns one ``TerrainBrush`` (``view.brush``). It keeps a reference to the view (for ``renderer``,
``ground_hit``, ``river``, ``timings``, ``_button`` and the two calls that keep the view's own state
right after a stroke: ``ground_changed`` and ``refresh_buried``) and to the view's Studio; ``tests/test_studio_units.py``
pins exactly which of their members it uses. One stroke is one checked catalogue edit and one undo step
(``sculpt_terrain_stroke``, ``set_terrain_paint``, ``set_scatter``), shown live before it is saved, without a reload."""

from __future__ import annotations

import math
import time
from typing import TYPE_CHECKING, Any

import engine.optional_arcade as optional_arcade
from engine import project_ops as ops
from engine.hd2d.placement import PIXELS_PER_METRE
from engine.logging_tools import get_logger
from engine.studio_ui import C_MUTED, S_ACTIVE, S_BUTTON, gui

if TYPE_CHECKING:
    from engine.studio import Studio
    from engine.studio_hd2d import Hd2dView

logger = get_logger(__name__)


def _row() -> Any:
    return gui.UIBoxLayout(vertical=False, space_between=4)


def _scatter_note(scene: dict[str, Any], models: Any) -> str:
    """After sculpting or painting under scattered decoration: it followed the ground (never moved sideways); how many
    now stand where their own rules wouldn't put them (too steep, the wrong material, in water), kept and said."""
    if not (((scene.get("settings") or {}).get("hd2d") or {}).get("scatter")):
        return ""
    _blocked, out = ops.scatter_report(scene, models)
    n = sum(out.values())
    return (f" {n} scattered thing{'s' if n != 1 else ''} now stand{'s' if n == 1 else ''} where {'they' if n != 1 else 'it'}"
            " wouldn't be put (kept; Scatter with Ctrl thins, Shift removes)." if n else "")


def _steps(stroke: dict[str, Any]) -> str:
    """A finished stroke's dabs and undo steps, in words (a very long one is saved in parts)."""
    parts = stroke.get("parts", 1)
    return (f"{len(stroke['dabs'])} dabs, one undo step" if parts == 1
            else f"a long stroke, saved in {parts} parts: {parts} undo steps")


class TerrainBrush:
    def __init__(self, view: Hd2dView) -> None:
        self.view = view
        self.studio: Studio = view.studio
        # Milestone 20A (prototype): sculpting the ground, a click at a time; None: not sculpting
        self.sculpt: dict[str, Any] | None = None  # {"tool", "radius" px, "rate" (a second's worth), "target" px}
        self.stroke: dict[str, Any] | None = None  # a live stroke while the mouse is held (Milestone 20B)
        self._redraw: set[tuple[int, int]] = set()  # chunks a cancelled stroke changed, still to be drawn again
        self.sculpt_at: tuple[float, float, float] | None = None  # the ground under the mouse (m)
        self.unsettled: list[str] = []  # objects the last stroke left off the ground (ids): "Settle on the ground"

    def toggle_sculpt(self, mode: str = "sculpt") -> None:
        """Sculpt, Paint (Milestone 20C) or Scatter (20D) on, or off if it was on already: the ground brush."""
        self.cancel_stroke()
        if self.view.river.on:
            self.view.river.leave()
        was = None if self.sculpt is None else (self.sculpt["tool"] if self.sculpt["tool"] in ("paint", "scatter")
                                                 else "sculpt")
        if was == mode:
            self.sculpt = None
        elif mode == "paint":
            self.sculpt = {"tool": "paint", "material": "earth", "radius": 32.0, "rate": 6.0, "target": None}
        elif mode == "scatter":
            self.sculpt = {"tool": "scatter", "radius": 64.0, "rate": 0.0, "target": None, "singles": False}
            self._choose_collection("Meadow")
        else:
            self.sculpt = {"tool": "raise", "radius": 64.0, "rate": 32.0, "target": None}
        self.sculpt_at = None
        self.studio._say("Sculpting: hold the mouse on the ground and drag (each stroke is one undoable change). "
                         "Shift lowers, Ctrl smooths, Alt+click picks a flatten height, [ ] resizes, Esc cancels."
                         if self.sculpt and mode == "sculpt" else
                         "Painting: hold the mouse on the ground and drag (each stroke is one undoable change). "
                         "Shift paints grass back, Alt+click picks the material under the mouse, [ ] resizes, Esc "
                         "cancels." if self.sculpt and mode == "paint" else
                         "Scattering: drag to fill the ground to the density (one undo step a stroke). Shift removes, "
                         "Ctrl thins, Esc cancels."
                         if self.sculpt else
                         {"sculpt": "Sculpting off.", "paint": "Painting off.", "scatter": "Scattering off."}[was or mode])
        self.studio._rebuild()

    def set_sculpt(self, **change: Any) -> None:
        if self.sculpt is None:
            return
        tool = change.get("tool")
        if tool is not None and (tool in ("smooth", "flatten")) != (self.sculpt["tool"] in ("smooth", "flatten")):
            change.setdefault("rate", 2.0 if tool in ("smooth", "flatten") else 32.0)  # a share a second, or px a second
        self.sculpt.update(change)
        self.studio._rebuild()

    def _choose_collection(self, name: str) -> None:
        """Scatter this collection (or single asset): its density, and the rules its assets go by, as the brush's."""
        from engine.hd2d.scatter import ASSETS, COLLECTIONS, DENSITY, MATERIALS  # noqa: PLC0415

        if self.sculpt is None or name not in COLLECTIONS:
            return
        assets = [ASSETS[a] for a in COLLECTIONS[name]]
        self.sculpt.update(collection=name, density=DENSITY.get(name, 1.0), mode="add", clumping=0.5,
                           on=tuple(m for m in MATERIALS if any(m in a.on for a in assets)),
                           slope=max(a.slope for a in assets), avoid_water=True, avoid_structures=True)

    def set_scatter_rule(self, **change: Any) -> None:
        if self.sculpt is None or self.sculpt["tool"] != "scatter":
            return
        if "collection" in change:
            self._choose_collection(change.pop("collection"))
        if "toggle_on" in change:  # a material on or off (one stays on)
            m = change.pop("toggle_on")
            on = tuple(x for x in self.sculpt["on"] if x != m) if m in self.sculpt["on"] else (*self.sculpt["on"], m)
            change["on"] = on or self.sculpt["on"]
        self.set_sculpt(**change)

    def clear_scatter(self) -> None:
        """All the room's scattered decoration off: one undoable edit."""
        self.cancel_stroke()
        hd2d = ((self.studio.project.scene().get("settings") or {}).get("hd2d") or {})
        if not hd2d.get("scatter"):
            self.studio._say("Nothing is scattered here.")
            return
        self.studio._edit(ops.clear_scatter, "Cleared the scattered decoration.")

    def set_edges(self, edges: str) -> None:
        """The room's material borders, soft or hard: one undoable edit."""
        renderer = self.view.renderer
        if renderer is None or (renderer.terrain.edges if renderer.terrain is not None else "soft") == edges:
            return  # (already so: no edit, no undo step)
        self.cancel_stroke()
        self.studio._edit(lambda s: ops.set_terrain_edges(s, edges),
                          "Soft edges: borders wander a little, bare earth along cliff tops." if edges == "soft"
                          else "Hard edges: borders exactly where they were painted.")

    def clear_paint(self) -> None:
        """All the room's paint off (its heights stay): one undoable edit."""
        self.cancel_stroke()
        raw = ((self.studio.project.scene().get("settings") or {}).get("hd2d") or {}).get("ground")
        terrain = raw.get("terrain") if isinstance(raw, dict) else None
        if not isinstance(terrain, dict) or not terrain.get("materials"):
            self.studio._say("Nothing is painted here.")
            return
        self.studio._edit(ops.clear_terrain_paint, "Cleared the paint: grass everywhere again (heights kept).")

    # ------------------------------------------------------------------ a live stroke (Milestone 20B)
    def _brush_now(self) -> tuple[str, float, float | None]:
        """The tool this stroke uses, given the keys held as it starts: Shift lowers (raises, with Lower), Ctrl
        smooths; its rate; the flatten target (px), if one was picked."""
        assert self.sculpt is not None
        k = optional_arcade.arcade.key
        held = self.studio.keys
        tool = self.sculpt["tool"]
        rate = float(self.sculpt["rate"])
        if tool in ("paint", "scatter"):  # (their Shift and Ctrl are their strokes' own)
            return tool, rate, None
        if held & {k.LCTRL, k.RCTRL}:
            tool, rate = "smooth", (rate if self.sculpt["tool"] in ("smooth", "flatten") else 2.0)
        elif held & {k.LSHIFT, k.RSHIFT} and tool in ("raise", "lower"):
            tool = "lower" if tool == "raise" else "raise"
        return tool, rate, self.sculpt.get("target")

    def begin_stroke(self, x: float, y: float) -> None:
        """The mouse went down on the ground with sculpting on: a stroke starts (Alt+click picks a flatten height)."""
        if self.stroke is not None:  # (a press while a stroke is held: that one ends first, as one undo step)
            self.end_stroke()
        renderer = self.view.renderer
        at = self.view.ground_hit(x, y)
        if renderer is None or self.sculpt is None or at is None:
            self.studio._say("Point at the ground to sculpt it.", ok=False)
            return
        k = optional_arcade.arcade.key
        if self.sculpt["tool"] == "scatter":
            self._begin_scatter(at)
            return
        painting = self.sculpt["tool"] == "paint"
        if self.sculpt.pop("picking", False) or self.studio.keys & {k.LALT, k.RALT}:  # the eyedropper
            if painting:
                from engine.hd2d.terrain import MATERIALS  # noqa: PLC0415

                here = (renderer.terrain.material_at(at[0] * PIXELS_PER_METRE, at[1] * PIXELS_PER_METRE)
                        if renderer.terrain is not None else MATERIALS[0])
                self.sculpt["material"] = here
                self.studio._say(f"Painting {here} (picked from the ground).")
            else:
                self.sculpt.update(tool="flatten", target=round(at[2] * PIXELS_PER_METRE, 2), rate=2.0)
                self.studio._say(f"Flatten to {at[2]:.2f} m (picked from the ground).")
            self.studio._rebuild()
            return
        was_sculpted = renderer.terrain is not None
        terrain = renderer.ensure_terrain()
        if terrain is None:
            return
        if painting:  # (paint changes no height: nothing to walk on anew)
            material = "grass" if self.studio.keys & {k.LSHIFT, k.RSHIFT} else self.sculpt["material"]
            self.stroke = {"tool": "paint", "material": material, "rate": float(self.sculpt["rate"]),
                           "radius": float(self.sculpt["radius"]), "target": None,
                           "before": None if terrain.paint is None else bytes(terrain.paint),
                           "was_sculpted": was_sculpted, "dabs": [], "touched": set(), "pending": None,
                           "last": (at[0] * PIXELS_PER_METRE, at[1] * PIXELS_PER_METRE),
                           "t": time.perf_counter(), "moved": False, "started": time.perf_counter(), "exact": {}}
            x0, y0 = self.stroke["last"]
            self._dab(x0, y0, 1 / 60)
            self._flush_stroke()
            return
        world = getattr(self.studio.window, "hd2d_world", None)
        if world is None:  # a room without floors had no collision world: it gets one now, on the same heights
            from engine.hd2d.world import new_world  # noqa: PLC0415

            world = self.studio.window.hd2d_world = new_world(renderer, self.studio.project.scene().get("entities"))
        world.update_terrain(terrain)
        tool, rate, target = self._brush_now()
        if tool == "flatten" and target is None:
            here = terrain.height(at[0] * PIXELS_PER_METRE, at[1] * PIXELS_PER_METRE)
            target = here if here is not None else terrain.base
        self.stroke = {"tool": tool, "rate": rate, "radius": float(self.sculpt["radius"]), "target": target,
                       "before": list(terrain.heights), "was_sculpted": was_sculpted, "dabs": [], "touched": set(),
                       "pending": set(), "last": (at[0] * PIXELS_PER_METRE, at[1] * PIXELS_PER_METRE),
                       "t": time.perf_counter(), "moved": False, "started": time.perf_counter(), "exact": {}}
        x0, y0 = self.stroke["last"]
        self._dab(x0, y0, 1 / 60)  # (a tap does a little: a 60th of a second's worth)
        self._flush_stroke()

    def _dab(self, x: float, y: float, seconds: float) -> None:
        """One dab of the stroke at (x, y) px worth ``seconds`` of the brush's rate: px for raise and lower, a share
        of the way (1 - e^(-rate t)) for smooth and flatten. Recorded as the saved stroke will replay it."""
        stroke, renderer = self.stroke, self.view.renderer
        if stroke is not None and stroke["tool"] == "scatter":
            self._scatter_dab(round(x, 3), round(y, 3))
            return
        if stroke is None or renderer is None or renderer.terrain is None:
            return
        x, y = round(x, 3), round(y, 3)  # (as recorded: the shown dab is the saved one, to the last corner)
        tool, rate = stroke["tool"], stroke["rate"]
        amount = rate * seconds if tool in ("raise", "lower") else 1.0 - math.exp(-rate * seconds)
        amount = round(min(amount, 512.0 if tool in ("raise", "lower") else 1.0), 6)
        if amount <= 0:
            return
        from engine.project_ops import STROKE_DABS  # noqa: PLC0415

        painting = tool == "paint"
        if len(stroke["dabs"]) >= STROKE_DABS:  # a stroke as long as one edit may be: it is saved, and goes on as a new one
            keep = {k: stroke[k] for k in ("tool", "material", "rate", "radius", "target", "last", "t", "moved",
                                           "started") if k in stroke}
            keep["parts"] = stroke.get("parts", 1) + 1  # (said when it ends: one undo step a part)
            self.end_stroke()
            terrain = renderer.terrain
            if terrain is None:
                return
            before = (None if terrain.paint is None else bytes(terrain.paint)) if painting else list(terrain.heights)
            stroke = self.stroke = {**keep, "before": before, "was_sculpted": True, "dabs": [], "touched": set(),
                                    "pending": None if painting else set(), "exact": {}}
        if painting:
            corners = renderer.terrain.paint_dab(stroke["material"], x, y, stroke["radius"], amount, stroke["exact"])
            stroke["dabs"].append([x, y, amount])
            if corners is not None:  # (the corners still to send to the GPU: one rectangle around them all; and the
                from engine.hd2d.terrain import CHUNK  # noqa: PLC0415  # stored chunks they're in, to save)

                stroke["touched"] |= {(a, b) for a in range(corners[0] // CHUNK, corners[2] // CHUNK + 1)
                                      for b in range(corners[1] // CHUNK, corners[3] // CHUNK + 1)}
                was = stroke["pending"]
                stroke["pending"] = corners if was is None else (min(was[0], corners[0]), min(was[1], corners[1]),
                                                                 max(was[2], corners[2]), max(was[3], corners[3]))
            return
        dirty = renderer.terrain.sculpt(tool, x, y, stroke["radius"], amount, stroke["target"], stroke["exact"])
        stroke["dabs"].append([x, y, amount])
        stroke["pending"] |= dirty
        stroke["touched"] |= dirty

    def stroke_to(self, x: float, y: float) -> None:
        """The mouse moved with the button held: dabs along the way, a quarter of the brush's radius apart, sharing
        the time since the last ones (so what is done depends on time, not on how often the mouse reports)."""
        stroke = self.stroke
        at = self.view.ground_hit(x, y) if self.studio._in_map(x, y) else None  # (off the view: nothing it can't see)
        if stroke is None or at is None:
            return
        now = time.perf_counter()
        to = (at[0] * PIXELS_PER_METRE, at[1] * PIXELS_PER_METRE)
        (fx, fy), seconds = stroke["last"], min(0.25, now - stroke["t"])
        apart = stroke["radius"] / (2 if stroke["tool"] == "scatter" else 4)  # (scatter fills: half its radius do)
        n = max(1, math.ceil(math.hypot(to[0] - fx, to[1] - fy) / max(1.0, apart)))
        for i in range(1, n + 1):
            self._dab(fx + (to[0] - fx) * i / n, fy + (to[1] - fy) * i / n, seconds / n)
        stroke.update(last=to, t=now, moved=True)

    def tick(self, delta_time: float) -> None:
        """Each editing frame: a stroke held still keeps working where it is (by the time passed), and what changed
        is drawn and walked on anew (only the changed chunks)."""
        if self._redraw:
            self._redraw_ground()
        stroke = self.stroke
        if stroke is None:
            return
        now = time.perf_counter()
        if self.studio.panning:  # (the view is being moved: the brush waits)
            stroke["t"] = now
        elif not stroke["moved"] and now - stroke["t"] >= 1 / 30 and stroke["tool"] != "scatter":  # (held still: 30
            # dabs a second at most (scatter: none; it fills to its density where it goes), so a long
            # hold isn't thousands of dabs to save; what they do depends on time only)
            x0, y0 = stroke["last"]
            self._dab(x0, y0, min(0.25, now - stroke["t"]))
            stroke["t"] = now
        stroke["moved"] = False
        self._flush_stroke()

    def _flush_stroke(self) -> None:
        stroke, renderer = self.stroke, self.view.renderer
        if stroke is None or renderer is None or not stroke["pending"]:
            return
        start = time.perf_counter()
        if stroke["tool"] == "scatter":
            from engine.hd2d.scatter import ASSETS  # noqa: PLC0415

            changes, stroke["pending"] = stroke["pending"], []
            try:
                renderer.ensure_scatter().apply(changes)
            except Exception as exc:  # noqa: BLE001  # REASON: a refused upload stops the stroke; the scatter goes back
                logger.warning("[Mesh][Studio] scatter stroke stopped: its drawing failed", exc_info=True)
                stroke["pending"] = changes  # (never drawn: nothing of them to take back)
                self.cancel_stroke(f"The stroke stopped: the scatter couldn't be drawn ({exc}).")
                return
            if any(ASSETS[name].blocks for name, _r, _a in changes):  # (a boulder: walked round at once)
                world = getattr(self.studio.window, "hd2d_world", None)
                if world is None:  # (a room that had nothing to collide with has now)
                    from engine.hd2d.world import new_world  # noqa: PLC0415

                    world = self.studio.window.hd2d_world = new_world(renderer, self.studio.project.scene().get("entities"))
                    if renderer.terrain is not None:
                        world.update_terrain(renderer.terrain)
                world.set_scatter(renderer.scatter.instances)
            self.view.timings["sculpt_ms"].append((time.perf_counter() - start) * 1000)
            del self.view.timings["sculpt_ms"][:-240]
            return
        if stroke["tool"] == "paint":
            pending, stroke["pending"] = stroke["pending"], None
            try:
                renderer.update_paint(renderer.terrain, pending)
            except Exception as exc:  # noqa: BLE001  # REASON: a refused upload stops the stroke; the paint goes back
                self.cancel_stroke(f"The stroke stopped: the paint couldn't be drawn ({exc}).")
                return
            self.view.timings["sculpt_ms"].append((time.perf_counter() - start) * 1000)
            del self.view.timings["sculpt_ms"][:-240]
            return
        pending, stroke["pending"] = stroke["pending"], set()
        try:
            renderer.update_terrain(renderer.terrain, pending)
        except Exception as exc:  # noqa: BLE001  # REASON: a refused chunk upload stops the stroke; the ground goes back
            self.cancel_stroke(f"The stroke stopped: the ground couldn't be drawn ({exc}).")
            return
        world = getattr(self.studio.window, "hd2d_world", None)
        if world is not None:
            world.update_terrain(renderer.terrain)
        self.view.timings["sculpt_ms"].append((time.perf_counter() - start) * 1000)
        del self.view.timings["sculpt_ms"][:-240]

    def end_stroke(self) -> None:
        """The mouse let go: the stroke becomes one checked edit (``project_ops.sculpt_terrain_stroke``, one undo
        step), without reloading the room (it already shows the result). What was shown is checked against what was
        saved; should they ever differ, the room is reloaded from the saved one."""
        from engine import project_ops as ops  # noqa: PLC0415
        from engine.hd2d.terrain import Terrain  # noqa: PLC0415

        stroke = self.stroke
        if stroke is None:
            return
        self._flush_stroke()
        if self.stroke is None:  # (the last of it couldn't be drawn: the stroke was cancelled, nothing to save)
            return
        self.stroke = None
        if stroke["tool"] != "paint":  # (paint moves no grid line)
            self.view.ground_changed(stroke["touched"])
        if not stroke["dabs"]:
            return
        if stroke["tool"] == "paint":
            self._end_paint(stroke)
            return
        if stroke["tool"] == "scatter":
            self._end_scatter(stroke)
            return
        studio = self.studio
        if self.view.renderer is not None and self.view.renderer.terrain is not None \
                and self.view.renderer.terrain.heights == stroke["before"]:
            if not stroke["was_sculpted"]:
                studio._reload(recenter=False)  # (the plain ground again, as saved)
            studio._say("The stroke changed nothing.")
            return
        before = studio.project.scene()
        start = time.perf_counter()
        try:
            studio.project.edit_scene(lambda s: ops.sculpt_terrain_stroke(s, stroke["tool"], stroke["dabs"],
                                                                          stroke["radius"], stroke["target"]))
        except ops.OpError as err:
            self.stroke = stroke
            self.cancel_stroke(str(err))
            return
        renderer = self.view.renderer
        saved = Terrain.from_ground(ops._parsed_ground(studio.project.scene()))
        if renderer is None or renderer.terrain is None or saved.heights != renderer.terrain.heights:
            studio._reload()  # (never expected: the saved stroke is the shown one; the saved one wins)
        self.view.timings["edit_ms"].append((time.perf_counter() - start) * 1000)
        after = studio.project.scene()
        left = ops.left_out_of_place(after, before)  # (one pass: each parses the whole ground, twice)
        out_of_place = [words for _kind, _name, words in left.values()]
        unsettled = sorted(set(self.unsettled) | {k for k, (kind, _n, _w) in left.items() if kind == "object"}
                           | {f"structure:{k}" for k, (kind, _n, _w) in left.items() if kind == "structure"})
        changed_panel, self.unsettled = unsettled != self.unsettled, unsettled
        self._unsettled_room = studio.project.current
        self.view.refresh_buried()
        if changed_panel:  # the Settle button appears or counts more: the panel again
            studio._rebuild()
        else:  # only the top bar (undo, redo, unsaved): a full rebuild costs a quarter of a second
            studio._refresh_top_bar()
        words = {"raise": "Raised", "lower": "Lowered", "smooth": "Smoothed", "flatten": "Flattened"}[stroke["tool"]]
        studio._say(f"{words} the ground ({_steps(stroke)})." + (
            " Out of place now (not moved): " + "; ".join(out_of_place[:3]) + (" ..." if len(out_of_place) > 3 else "")
            if out_of_place else "") + _scatter_note(after, self.view.renderer.models if self.view.renderer else None), ok=not out_of_place)

    def _begin_scatter(self, at: tuple[float, float, float]) -> None:
        """A scatter stroke starts: Shift removes what is under the brush, Ctrl thins it, else it adds the chosen
        collection where the rules allow, up to the density. Studio holds the room's instances while it lasts."""
        from engine.hd2d.scatter import COLLECTIONS, Rules, Scatter, Tally  # noqa: PLC0415

        renderer, brush, studio = self.view.renderer, self.sculpt, self.studio
        assert renderer is not None and brush is not None
        k = optional_arcade.arcade.key
        mode = ("remove" if studio.keys & {k.LSHIFT, k.RSHIFT} else "thin" if studio.keys & {k.LCTRL, k.RCTRL}
                else brush["mode"])
        try:
            ground, _spots, _routes = ops.scatter_context(studio.project.scene(), renderer.models)
        except ops.OpError as err:
            studio._say(str(err), ok=False)
            return
        layer = renderer.ensure_scatter()
        self.stroke = {"tool": "scatter", "mode": mode, "collection": brush["collection"],
                       "weights": dict(COLLECTIONS[brush["collection"]]) if mode == "add" else {},
                       "scatter": Scatter({k_: list(v) for k_, v in layer.instances.items()}), "ground": ground,
                       "rules": Rules(on=tuple(brush["on"]), slope=float(brush["slope"]),
                                      avoid_water=bool(brush["avoid_water"]),
                                      avoid_structures=bool(brush["avoid_structures"])),
                       "radius": float(brush["radius"]), "density": float(brush["density"]),
                       "clumping": float(brush["clumping"]), "seed": f"{len(studio.project._undo)}:{layer.count()}",
                       "dabs": [], "changes": [], "pending": [], "touched": set(), "seen": set(), "rate": 0.0,
                       "tally": Tally(),  # (why places were refused: said when the stroke ends)
                       "target": None,
                       "was_sculpted": True, "last": (at[0] * PIXELS_PER_METRE, at[1] * PIXELS_PER_METRE),
                       "t": time.perf_counter(), "moved": False, "started": time.perf_counter()}
        x0, y0 = self.stroke["last"]
        self._dab(x0, y0, 0.0)
        self._flush_stroke()

    def _scatter_dab(self, x: float, y: float) -> None:
        from engine.hd2d.scatter import brush  # noqa: PLC0415

        stroke = self.stroke
        assert stroke is not None
        changes = brush(stroke["scatter"], stroke["mode"], stroke["weights"], x, y, stroke["radius"],
                        stroke["density"], f"{stroke['seed']}:{len(stroke['dabs'])}", stroke["ground"],
                        stroke["rules"], stroke["clumping"], 0.35, stroke["seen"], stroke["tally"])
        stroke["dabs"].append([x, y])
        stroke["changes"] += changes
        stroke["pending"] += changes

    def _end_scatter(self, stroke: dict[str, Any]) -> None:
        """A scatter stroke let go: the room's scatter as drawn becomes one checked edit (``set_scatter``), no reload;
        then what blocks where people pass, if anything, is said, and why fewer were added than asked for (what the
        brush counted: ``engine.hd2d.scatter.explain``). A stroke that changed nothing changes nothing: it only says
        why."""
        from engine.hd2d.scatter import COLLECTIONS, explain, stored, stroke_message  # noqa: PLC0415

        studio, renderer = self.studio, self.view.renderer
        added = sum(1 for _n, _r, a in stroke["changes"] if a)
        removed = len(stroke["changes"]) - added
        tally, collection = stroke["tally"], stroke["collection"]
        why = explain(tally, collection, COLLECTIONS.get(collection, {})) if stroke["mode"] == "add" else ""
        if not stroke["changes"] or renderer is None or renderer.scatter is None:
            if stroke["mode"] != "add":
                studio._say(f"Nothing under the brush to {'remove' if stroke['mode'] == 'remove' else 'thin out'}."
                            if not tally.under else "The stroke changed nothing.")
                return
            studio._say(f"Added nothing ({collection}). " + (why or "The rules left nothing to do."), ok=False)
            return
        shown = stored(renderer.scatter.instances)
        start = time.perf_counter()
        try:
            studio.project.edit_scene(lambda s: ops.set_scatter(s, shown))
        except ops.OpError as err:
            self.stroke = stroke
            self.cancel_stroke(str(err))
            return
        if ((studio.project.scene().get("settings") or {}).get("hd2d") or {}).get("scatter", {}) != shown:
            studio._reload(recenter=False)  # (never expected; the saved one wins)
        self.view.timings["edit_ms"].append((time.perf_counter() - start) * 1000)
        blocked = ops.scatter_obstructions(studio.project.scene(), renderer.models)
        studio._refresh_top_bar()
        what = (f"Scattered {added} ({stroke['collection']})" if stroke["mode"] == "add"
                else f"{'Removed' if stroke['mode'] == 'remove' else 'Thinned out'} {removed}")
        studio._say(stroke_message(what, why, blocked), ok=not blocked)

    def _end_paint(self, stroke: dict[str, Any]) -> None:
        """A paint stroke let go: one checked edit, no reload. What is saved is what was shown: the paint of the
        stored chunks the stroke touched, as drawn (``project_ops.set_terrain_paint``; replaying a long stroke of a
        wide brush would cost seconds). Should the saved text ever differ, the room is reloaded from the saved one."""
        from engine import project_ops as ops  # noqa: PLC0415

        studio, renderer = self.studio, self.view.renderer
        terrain = None if renderer is None else renderer.terrain
        size = 0 if terrain is None else 4 * (terrain.nx + 1) * (terrain.ny + 1)

        def whole(paint: Any) -> bytes:  # (none painted: all zero)
            return bytes(paint) if paint is not None else bytes(size)

        if terrain is None or whole(terrain.paint) == whole(stroke["before"]):
            if not stroke["was_sculpted"]:
                studio._reload(recenter=False)  # (the plain ground again, as saved)
            studio._say("The stroke changed nothing.")
            return
        start = time.perf_counter()
        shown = {f"{ci},{cj}": terrain.paint_text(ci, cj) for ci, cj in sorted(stroke["touched"])}
        try:
            studio.project.edit_scene(lambda s: ops.set_terrain_paint(s, shown))
        except ops.OpError as err:
            self.stroke = stroke
            self.cancel_stroke(str(err))
            return
        raw = ((studio.project.scene().get("settings") or {}).get("hd2d") or {}).get("ground") or {}
        saved = (raw.get("terrain") or {}).get("materials") or {}
        if self.view.renderer is not renderer or any(saved.get(key) != text for key, text in shown.items()):
            studio._reload(recenter=False)  # (never expected; the saved one wins)
        self.view.timings["edit_ms"].append((time.perf_counter() - start) * 1000)
        studio._refresh_top_bar()
        studio._say(f"Painted {stroke['material']} ({_steps(stroke)})." + _scatter_note(studio.project.scene(), renderer.models if renderer else None))

    def cancel_stroke(self, why: str = "Stroke cancelled: the ground is as it was.") -> bool:
        """Esc (or a refused upload): the stroke's changes undone on screen and nothing saved. True if there was
        one."""
        stroke, renderer = self.stroke, self.view.renderer
        self.stroke = None
        if stroke is None:
            return False
        if stroke["tool"] == "scatter":  # its changes undone, last first
            if renderer is not None and renderer.scatter is not None:
                undone = [(name, row, not added) for name, row, added in reversed(stroke["changes"])
                          if (name, row, added) not in stroke["pending"]]  # (not yet drawn: nothing to undo there)
                try:
                    renderer.scatter.apply(undone)
                except Exception:  # noqa: BLE001  # REASON: the GPU refused: the saved room, drawn afresh, is the truth
                    logger.warning("[Mesh][Studio] scatter couldn't be put back on screen; reloading", exc_info=True)
                    self.studio._reload(recenter=False)
                world = getattr(self.studio.window, "hd2d_world", None)
                if world is not None and renderer.scatter is not None:
                    world.set_scatter(renderer.scatter.instances)
        elif not stroke["was_sculpted"] and renderer is not None:  # a flat room's first stroke: the plain ground again
            self.studio._reload(recenter=False)
        elif stroke["tool"] == "paint" and renderer is not None and renderer.terrain is not None:
            terrain = renderer.terrain
            terrain.paint = None if stroke["before"] is None else bytearray(stroke["before"])
            if terrain.paint is None:  # (none before: the texture shows none again)
                terrain.paint = bytearray(4 * (terrain.nx + 1) * (terrain.ny + 1))
            try:
                renderer.update_paint(terrain, (0, 0, terrain.nx, terrain.ny))
            except Exception:  # noqa: BLE001  # REASON: the GPU refused: the saved room, drawn afresh, is the truth
                self.studio._reload(recenter=False)
            if stroke["before"] is None:
                terrain.paint = None
        elif renderer is not None and renderer.terrain is not None:
            # the heights (what is walked on and saved) go back at once; their drawing as soon as the GPU takes it
            renderer.terrain.heights[:] = stroke["before"]
            world = getattr(self.studio.window, "hd2d_world", None)
            if world is not None:
                world.update_terrain(renderer.terrain)
            self._redraw = set(stroke["touched"])
            self.view.ground_changed(stroke["touched"])
            self._redraw_ground()
        self.studio._say(why, ok=False)
        return True

    def _redraw_ground(self) -> None:
        """Draw again the chunks a cancelled stroke had changed (tried each frame until the GPU takes them)."""
        renderer = self.view.renderer
        if not self._redraw or renderer is None or renderer.terrain is None:
            self._redraw = set()
            return
        try:
            renderer.update_terrain(renderer.terrain, self._redraw)
        except Exception as exc:  # noqa: BLE001  # REASON: the GPU refused again; the next frame tries again
            if not getattr(self, "_redraw_said", False):
                self._redraw_said = True
                self.studio._say(f"The ground's drawing will catch up when the GPU allows ({exc}).", ok=False)
            return
        self._redraw, self._redraw_said = set(), False

    def prune_unsettled(self) -> None:
        """The Settle list keeps only its own room's objects that are still out of place (after undo, other edits)."""
        if not self.unsettled:
            return
        from engine import project_ops as ops  # noqa: PLC0415

        if getattr(self, "_unsettled_room", None) != self.studio.project.current:
            self.unsettled = []
            return
        now = ops.left_out_of_place(self.studio.project.scene())
        self.unsettled = [i for i in self.unsettled if i.split(":", 1)[-1] in now]

    def settle(self) -> None:
        """Stand the objects sculpting left off the ground back on it: one undoable edit."""
        from engine import project_ops as ops  # noqa: PLC0415

        self.prune_unsettled()
        if not self.unsettled:
            self.studio._say("Nothing the strokes left out of place is out of place now.")
            self.studio._rebuild()
            return
        scene = self.studio.project.scene()
        ids = [i for i in self.unsettled if ops.find_entity_or_none(scene, i) is not None]
        sids = [i.split(":", 1)[1] for i in self.unsettled if i.startswith("structure:")
                and ops.find_structure(scene, i.split(":", 1)[1]) is not None]
        self.unsettled = []
        if (ids or sids) and self.studio._edit(lambda s: ops.settle_on_ground(s, ids, sids),
                                               f"Stood {len(ids) + len(sids)} back on the ground."):
            return
        self.studio._rebuild()

    def section(self, box: Any, width: int) -> None:
        studio, brush = self.studio, self.sculpt
        kind = None if brush is None else (brush["tool"] if brush["tool"] in ("paint", "scatter") else "sculpt")
        third = (width - 8) // 3
        row = _row()
        row.add(self.view._button("Sculpt", lambda: self.toggle_sculpt("sculpt"),
                             "Sculpt ground: hold the mouse on it and drag to raise, lower, smooth or flatten it "
                             "(click again: off)", width=third, style=S_ACTIVE if kind == "sculpt" else S_BUTTON))
        row.add(self.view._button("Paint", lambda: self.toggle_sculpt("paint"),
                             "Paint ground: drag to paint it earth, stone, mud or sand, or grass again (click again: "
                             "off)", width=third, style=S_ACTIVE if kind == "paint" else S_BUTTON))
        row.add(self.view._button("Scatter", lambda: self.toggle_sculpt("scatter"),
                             "Scatter grass, flowers, bushes, reeds, rocks and branches over the ground by dragging "
                             "(click again: off)", width=third, style=S_ACTIVE if kind == "scatter" else S_BUTTON))
        box.add(row)
        box.add(self.view._button("River", self.view.river.toggle,
                             "Draw and edit rivers: click the ground to place points from upstream to downstream, "
                             "drag a point's post to move it (click again: off)", width=width,
                             style=S_ACTIVE if self.view.river.on else S_BUTTON))
        if self.view.river.on:
            self.view.river.section(box, width)
            return
        if brush is None:  # (nothing chosen yet: what each one does)
            box.add(studio._label("Sculpt raises, lowers, smooths or flattens the ground. Paint colours it: earth, "
                                  "stone, mud, sand or grass. Scatter adds grass, flowers, bushes, trees and rocks. "
                                  "Choose one, then drag on the view.", color=C_MUTED, size=10, width=width))
            return
        if kind == "paint":
            self._paint_section(box, width)
            return
        if kind == "scatter":
            self._scatter_section(box, width)
            return
        quarter = (width - 12) // 4
        row = _row()
        tips = {"raise": "Raise the ground (Shift: lower)", "lower": "Lower the ground (Shift: raise)",
                "smooth": "Smooth bumps away (or hold Ctrl with any tool)",
                "flatten": "Flatten to one height: the one under the stroke's start, or Alt+click to pick it"}
        for tool in ("raise", "lower", "smooth", "flatten"):
            row.add(self.view._button(tool.capitalize(), lambda tool=tool: self.set_sculpt(tool=tool), tips[tool],
                                 width=quarter, style=S_ACTIVE if brush["tool"] == tool else S_BUTTON))
        box.add(row)
        gentle = brush["tool"] in ("smooth", "flatten")

        def number(key: str, lo: float, hi: float, scale: float) -> Any:
            def commit(text: str) -> None:
                try:
                    value = float(text)
                except ValueError:
                    value = math.nan
                if not math.isfinite(value):
                    studio._say("Type a number.", ok=False)
                    studio._rebuild()  # (the field shows the value it keeps)
                    return
                self.set_sculpt(**{key: min(hi, max(lo, value)) * scale})
            return commit

        half = (width - 4) // 2
        row = _row()
        row.add(studio._label("Radius (m)", color=C_MUTED, size=10, width=half // 2))
        row.add(studio._field(f"{brush['radius'] / PIXELS_PER_METRE:.3g}", number("radius", 0.5, 32.0, PIXELS_PER_METRE),
                              width=half - half // 2, key="sculpt_radius", number=True))
        row.add(studio._label("Strength" if gentle else "m a second", color=C_MUTED, size=10, width=half // 2))
        row.add(studio._field(f"{brush['rate']:.3g}" if gentle else f"{brush['rate'] / PIXELS_PER_METRE:.3g}",
                              number("rate", 0.05, 20.0, 1.0) if gentle else number("rate", 0.05, 8.0, PIXELS_PER_METRE),
                              width=half - half // 2, key="sculpt_rate", number=True))
        box.add(row)
        if brush["tool"] == "flatten":
            target = brush.get("target")
            row = _row()
            row.add(studio._label(f"To {target / PIXELS_PER_METRE:+.2f} m (picked)" if target is not None
                                  else "To where a stroke starts", color=C_MUTED, size=10, width=width - half - 4))
            row.add(self.view._button("Pick", lambda: self.set_sculpt(picking=True), "The next click picks the height to "
                                 "flatten to (as Alt+click)", width=half // 2,
                                 style=S_ACTIVE if brush.get("picking") else S_BUTTON))
            row.add(self.view._button("Clear", lambda: self.set_sculpt(target=None), "Flatten to where each stroke starts",
                                 width=half // 2))
            box.add(row)
        if self.unsettled:
            box.add(self.view._button(f"Settle on the ground ({len(self.unsettled)})", self.settle,
                                 "Stand the objects sculpting left floating or buried back on the ground", width=width))
        box.add(studio._label("Drag to sculpt (one undo step a stroke). Shift lowers, Ctrl smooths, Alt+click picks a "
                              "flatten height, [ ] resize, Esc cancels a stroke.", color=C_MUTED, size=10, width=width))

    def _scatter_section(self, box: Any, width: int) -> None:
        """Scatter's controls (Milestone 20D): what, how dense, and where it may go."""
        from engine.hd2d.scatter import ASSETS, COLLECTIONS, MATERIALS  # noqa: PLC0415

        studio, brush = self.studio, self.sculpt
        assert brush is not None
        third = (width - 8) // 3
        groups = [name for name in COLLECTIONS if name not in {a.name for a in ASSETS.values()}]
        singles = ([a.name for a in ASSETS.values() if not a.hidden] if brush.get("singles")
                   else [brush["collection"]] if brush["collection"] not in groups else [])  # (the one chosen, shown)
        names = groups + singles
        for start in range(0, len(names), 3):
            row = _row()
            for name in names[start:start + 3]:
                parts = ", ".join(ASSETS[a].name.lower() for a in COLLECTIONS[name])
                row.add(self.view._button(name, lambda n=name: self.set_scatter_rule(collection=n), f"Scatter {parts}",
                                     width=third, style=S_ACTIVE if brush["collection"] == name else S_BUTTON))
            box.add(row)
        box.add(self.view._button("Fewer things" if brush.get("singles") else "One thing at a time...",
                             lambda: self.set_sculpt(singles=not brush.get("singles")),
                             "Show each asset on its own as well as the collections", width=width))

        def number(key: str, lo: float, hi: float, scale: float) -> Any:
            def commit(text: str) -> None:
                try:
                    value = float(text)
                except ValueError:
                    value = math.nan
                if not math.isfinite(value):
                    studio._say("Type a number.", ok=False)
                    studio._rebuild()  # (the field shows the value it keeps)
                    return
                self.set_sculpt(**{key: min(hi, max(lo, value)) * scale})
            return commit

        half = (width - 4) // 2
        row = _row()
        row.add(studio._label("Radius (m)", color=C_MUTED, size=10, width=half // 2))
        row.add(studio._field(f"{brush['radius'] / PIXELS_PER_METRE:.3g}", number("radius", 0.25, 16.0, PIXELS_PER_METRE),
                              width=half - half // 2, key="scatter_radius", number=True))
        row.add(studio._label("Per m²", color=C_MUTED, size=10, width=half // 2))
        row.add(studio._field(f"{brush['density']:.3g}", number("density", 0.01, 20.0, 1.0), width=half - half // 2,
                              key="scatter_density", number=True))
        box.add(row)
        row = _row()
        row.add(studio._label("Clumps", color=C_MUTED, size=10, width=half // 2))
        row.add(studio._field(f"{brush['clumping']:.3g}", number("clumping", 0.0, 1.0, 1.0), width=half - half // 2,
                              key="scatter_clumping", number=True))
        row.add(studio._label("Slope (°)", color=C_MUTED, size=10, width=half // 2))
        row.add(studio._field(f"{brush['slope']:.0f}", number("slope", 0.0, 89.0, 1.0), width=half - half // 2,
                              key="scatter_slope", number=True))
        box.add(row)
        fifth = (width - 16) // 5
        row = _row()
        for m in MATERIALS:
            row.add(self.view._button(m.capitalize(), lambda m=m: self.set_scatter_rule(toggle_on=m),
                                 f"Scatter on {m}: on or off", width=fifth,
                                 style=S_ACTIVE if m in brush["on"] else S_BUTTON))
        box.add(row)
        row = _row()
        row.add(self.view._button("Out of water", lambda: self.set_sculpt(avoid_water=not brush["avoid_water"]),
                             "Keep out of ponds and puddles (reeds still stand in the shallows)", width=half,
                             style=S_ACTIVE if brush["avoid_water"] else S_BUTTON))
        row.add(self.view._button("Off buildings", lambda: self.set_sculpt(avoid_structures=not brush["avoid_structures"]),
                             "Keep clear of structures, a little way round them", width=half,
                             style=S_ACTIVE if brush["avoid_structures"] else S_BUTTON))
        box.add(row)
        box.add(self.view._button("Clear scatter", self.clear_scatter, "Take all the room's scattered decoration away; one "
                             "undo step", width=width))
        box.add(studio._label("Drag to scatter (one undo step a stroke). Shift removes, Ctrl thins, [ ] resize, Esc "
                              "cancels a stroke.", color=C_MUTED, size=10, width=width))

    def _paint_section(self, box: Any, width: int) -> None:
        """Paint's controls (Milestone 20C): the material, the brush, the room's edges."""
        from engine.hd2d.terrain import MATERIALS  # noqa: PLC0415

        studio, brush = self.studio, self.sculpt
        assert brush is not None
        fifth = (width - 16) // 5
        row = _row()
        tips = {"grass": "Grass: the ground's own texture (paints the others away; or hold Shift with any)",
                "earth": "Bare earth: paths, worn ground", "stone": "Stone: rocky ground and stone faces on cliffs",
                "mud": "Mud: wet ground, pond banks", "sand": "Sand: shores and dry ground"}
        for material in MATERIALS:
            row.add(self.view._button(material.capitalize(), lambda m=material: self.set_sculpt(material=m), tips[material],
                                 width=fifth, style=S_ACTIVE if brush["material"] == material else S_BUTTON))
        box.add(row)

        def number(key: str, lo: float, hi: float, scale: float) -> Any:
            def commit(text: str) -> None:
                try:
                    value = float(text)
                except ValueError:
                    value = math.nan
                if not math.isfinite(value):
                    studio._say("Type a number.", ok=False)
                    studio._rebuild()  # (the field shows the value it keeps)
                    return
                self.set_sculpt(**{key: min(hi, max(lo, value)) * scale})
            return commit

        half = (width - 4) // 2
        row = _row()
        row.add(studio._label("Radius (m)", color=C_MUTED, size=10, width=half // 2))
        row.add(studio._field(f"{brush['radius'] / PIXELS_PER_METRE:.3g}", number("radius", 0.25, 16.0, PIXELS_PER_METRE),
                              width=half - half // 2, key="paint_radius", number=True))  # (a dab's cost grows with its area)
        row.add(studio._label("Strength", color=C_MUTED, size=10, width=half // 2))
        row.add(studio._field(f"{brush['rate']:.3g}", number("rate", 0.1, 40.0, 1.0), width=half - half // 2,
                              key="paint_rate", number=True))
        box.add(row)
        terrain = self.view.renderer.terrain if self.view.renderer is not None else None
        edges = terrain.edges if terrain is not None else "soft"
        row = _row()
        row.add(studio._label("Edges", color=C_MUTED, size=10, width=half // 2))
        row.add(self.view._button("Soft", lambda: self.set_edges("soft"), "Borders wander a little, in crisp pixels, and "
                             "bare earth shows along cliff tops", width=(width - half // 2 - 8) // 2,
                             style=S_ACTIVE if edges == "soft" else S_BUTTON))
        row.add(self.view._button("Hard", lambda: self.set_edges("hard"), "Borders exactly where they were painted, no "
                             "bare earth added", width=(width - half // 2 - 8) // 2,
                             style=S_ACTIVE if edges == "hard" else S_BUTTON))
        box.add(row)
        box.add(self.view._button("Clear paint", self.clear_paint, "Take all the paint off this room's ground (its heights "
                             "stay); one undo step", width=width))
        box.add(studio._label("Drag to paint (one undo step a stroke). Shift paints grass back, Alt+click picks the "
                              "material under the mouse, [ ] resize, Esc cancels a stroke.", color=C_MUTED, size=10,
                              width=width))
