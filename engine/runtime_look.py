"""A picture of the running game for an AI, and the same moment in words (``debug_look``).

``look`` runs on the game's own thread, between two updates: it draws the game once more (``GameWindow.on_draw``) into the
window's back buffer, reads that back and lists what is on it. Nothing is updated in between, so picture and words are one
moment; nothing of it is shown, and the next frame draws over it. Only the game draws into it: not Mesh Studio's own bar or
panels, and never anything else on the desktop. A graphics driver that doesn't draw (a minimised window, on some) is
found out by a colour written first and read back: a refusal then, never a black picture.

``pack`` runs on the thread that answers the request: it cuts and shrinks the picture, makes it a PNG and gives every object's
box in that picture's pixels, from its top left. Nothing is written to a file, and nothing is kept.

Mesh Studio's side is ``StudioAIHost.debug_look`` (with ``may_look``, the one place that says whether an AI may); the MCP
tool's is ``runtime_debug.request_look``. This module knows neither: any running game can be looked at.
"""

from __future__ import annotations

import base64
import io
import math
from typing import TYPE_CHECKING, Any, Callable, Sequence

from engine.entity_naming import shown_of
from engine.runtime_debug import plain
from engine.swallowed_exceptions import _log_swallow

if TYPE_CHECKING:
    from engine.game import GameWindow

Doc = dict[str, Any]

WIDTH, WIDTH_MIN, WIDTH_MAX = 960, 320, 1280  # px of a picture (a model pays by its size: 960 x 540 is 700 tokens)
OBJECTS_MAX = 40
PNG_MAX = 1_500_000  # bytes: a picture larger than that as a PNG is sent as a JPEG
CHECK = (255, 0, 255)
# What a part of a look may fail with and the rest still be told. (Anything else is the answer, by the live session: it catches
# every error of what it is asked to do, so a look never ends Studio or the play-test.)
FAILURES = (ArithmeticError, AttributeError, LookupError, OSError, RuntimeError, TypeError, ValueError)


class NotDrawn(Exception):
    """The window's buffer doesn't take what is drawn into it."""


def look(window: GameWindow, *, picture: bool = True, draw: Callable[[Any], None] | None = None,
         parts: Sequence[tuple[str, Callable[[Any], Any]]] | None = None) -> Doc:
    """The moment as it is: ``frame`` (width, height, RGB bytes from the bottom up) unless ``picture`` is False, and the words.
    ``draw``: what draws it, the game's ``on_draw`` unless given; ``parts``: what is told in words (``WORDS`` unless given).
    Boxes are still the window's pixels (``pack``). A part that fails says so (``FAILURES``)."""
    out: Doc = {"ok": True}
    if picture:
        try:
            out["frame"] = _frame(window, draw or type(window).on_draw)
        except NotDrawn:
            return {"ok": False, "reason": "not_drawn", "message": (
                "The game's window isn't being drawn now (it may be minimised), so there is no picture. Ask the person to bring "
                "Mesh Studio's window back, or look with picture=False for the words alone.")}
        except FAILURES as exc:
            _log_swallow("RLOOK-001", "a picture of the running game failed")
            out["picture_failed"] = plain(f"{type(exc).__name__}: {exc}")
    flat = vars(window).get("hd2d_error")
    if flat:
        out["hd2d_error"] = plain(flat)  # (an HD-2D room drawn flat, and why)
    for name, part in WORDS if parts is None else parts:
        try:
            out[name] = part(window)
        except FAILURES as exc:
            _log_swallow("RLOOK-002", f"the running game in words failed: {name}")
            out[name] = {"available": False, "reason": plain(f"{type(exc).__name__}: {exc}")}
    return out


def _frame(window: GameWindow, draw: Callable[[Any], None]) -> tuple[int, int, bytes]:
    window.switch_to()
    ctx = window.ctx
    before, screen = ctx.active_framebuffer, ctx.screen
    width, height = (int(v) for v in window.get_framebuffer_size())
    try:
        if min(width, height) < 1:
            raise NotDrawn
        screen.use()
        screen.clear(color=(*CHECK, 255))
        if tuple(screen.read(viewport=(0, 0, 1, 1), components=3)) != CHECK:
            raise NotDrawn
        draw(window)
        return width, height, bytes(screen.read(viewport=(0, 0, width, height), components=3))
    finally:
        before.use(force=True)


def _size(window: GameWindow) -> list[int]:
    return [int(window.width), int(window.height)]


def _objects(window: GameWindow) -> list[Doc]:
    """The named objects whose pictures are in the window, nearest the viewer first, each with its box (left, bottom, right, top)."""
    from engine.screen_pick import _hd2d, _nearness, screen_rect  # noqa: PLC0415  # (only when asked)

    if vars(window).get("hd2d_renderer") is not None and _hd2d(window) is None:
        raise RuntimeError("the room hasn't been drawn yet: look again in a moment")  # (only its picture says where things are)
    player, found = window.scene_controller._find_player_sprite(), []
    for sprite in list(window.scene_controller.all_sprites or ()):
        name, game = shown_of(sprite), getattr(sprite, "mesh_name", None)
        rect = screen_rect(window, sprite) if (name or getattr(sprite, "mesh_id", None)) and _shown(sprite) else None
        if rect is None or rect[2] <= 0 or rect[3] <= 0 or rect[0] >= window.width or rect[1] >= window.height:
            continue
        row = {"id": plain(getattr(sprite, "mesh_id", None)), "name": plain(name), "box": rect}
        if game and game != name:
            row["game_name"] = plain(game)  # (what quests and events call it)
        tag = getattr(sprite, "mesh_tag", None)
        if tag:
            row["tag"] = plain(tag)
        if sprite is player:
            row["player"] = True
        found.append((_nearness(window, sprite), str(row["id"]), row))
    return [row for _near, _id, row in sorted(found, key=lambda item: item[:2])]


def _shown(sprite: Any) -> bool:
    return bool(getattr(sprite, "visible", True) and getattr(sprite, "mesh_drawn", True) and getattr(sprite, "alpha", 255)
                and sprite.width and sprite.height)


def _game(window: GameWindow) -> Doc:
    from engine.runtime_play import room_is_changing  # noqa: PLC0415

    cutscene = getattr(window.cutscene_controller, "active", None)
    return {"paused": bool(window.paused), "game_over": bool(window.game_over), "room_changing": room_is_changing(window),
            "cutscene": plain(getattr(cutscene, "id", None))}


def _screen(window: GameWindow) -> Doc:
    """What the game's own screen says: the conversation, the messages and the panels open."""
    from engine.runtime_play import dialogue_view, open_panels  # noqa: PLC0415

    return {"dialogue": dialogue_view(window), "messages": plain(list(window.player_hud.active_toasts())),
            "panels": open_panels(window)}


SEEN: tuple[tuple[str, Callable[[Any], Any]], ...] = (("window", _size), ("on_screen", _objects))
WORDS = (*SEEN, ("game", _game), ("screen", _screen))


# --------------------------------------------------------------------- on the thread that answers

def pack(answer: Doc, *, width: int = WIDTH, box: tuple[float, ...] | None = None) -> Doc:
    """``look``'s answer ready to send. ``width``: the whole picture's; ``box``: only that part of it (its px: left, top, right,
    bottom), as sharp as the game drew it."""
    frame = answer.pop("frame", None)
    if answer.get("ok") is not True or not isinstance(answer.get("window"), list):
        return answer
    window_w, window_h = answer.pop("window")
    frame_w, frame_h = frame[:2] if frame else (window_w, window_h)
    full_w = min(max(WIDTH_MIN, min(width, WIDTH_MAX)), frame_w)
    full_h = max(1, round(full_w * frame_h / frame_w))
    left, top, right, bottom = (0.0, 0.0, float(full_w), float(full_h))
    if box is not None:
        left, top, right, bottom = max(left, box[0]), max(top, box[1]), min(right, box[2]), min(bottom, box[3])
        if right - left < 8 or bottom - top < 8:
            return {"ok": False, "reason": "invalid_box", "message": (
                f"box is left, top, right, bottom in px of the whole picture ({full_w} x {full_h}), at least 8 px each way.")}
    across, down = frame_w / full_w, frame_h / full_h  # (frame px for one of the whole picture's)
    zoom = min(across, full_w / (right - left)) if box is not None else 1.0
    out_w, out_h = max(1, round((right - left) * zoom)), max(1, round((bottom - top) * zoom))
    answer["size"] = [out_w, out_h]
    kx, ky = full_w / window_w, full_h / window_h
    for listed in ("on_screen", "structures"):
        if not isinstance(answer.get(listed), list):
            continue
        kept = []
        for row in answer[listed]:
            x0, y0, x1, y1 = row["box"]
            edges = ((x0 * kx - left) * zoom, ((window_h - y1) * ky - top) * zoom,
                     (x1 * kx - left) * zoom, ((window_h - y0) * ky - top) * zoom)
            clipped = [max(0, math.floor(edges[0])), max(0, math.floor(edges[1])),
                       min(out_w, math.ceil(edges[2])), min(out_h, math.ceil(edges[3]))]
            if clipped[0] < clipped[2] and clipped[1] < clipped[3]:
                kept.append({**row, "box": clipped})
        mine = [row for row in kept[OBJECTS_MAX:] if row.get("player")]  # (the player is always told of)
        answer[listed], answer[f"{listed}_total"] = kept[:OBJECTS_MAX - len(mine)] + mine, len(kept)
    if frame:
        part = (left * across, top * down, min(frame_w, right * across), min(frame_h, bottom * down))
        answer["picture"] = _encoded(frame, part, (out_w, out_h))
    return answer


def _encoded(frame: tuple[int, int, bytes], part: tuple[float, float, float, float], size: tuple[int, int]) -> Doc:
    from PIL import Image  # noqa: PLC0415

    picture = Image.frombytes("RGB", frame[:2], frame[2]).transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    picture = picture.resize(size, Image.Resampling.LANCZOS, box=part) if (size, part) != (frame[:2], (0, 0, *size)) else picture
    data, kind = io.BytesIO(), "png"
    picture.save(data, "PNG")
    if data.tell() > PNG_MAX:
        data, kind = io.BytesIO(), "jpeg"
        picture.save(data, "JPEG", quality=85)
    return {"mime_type": f"image/{kind}", "data": base64.b64encode(data.getvalue()).decode("ascii")}


def parse(asked: dict[str, str]) -> Doc:
    """``pack``'s arguments from a request's text; nonsense counts as not given."""
    try:
        width = int(asked.get("width", ""))
    except ValueError:
        width = WIDTH
    try:
        box = tuple(float(v) for v in asked.get("box", "").split(","))
    except ValueError:
        box = ()
    return {"width": width, "box": box if len(box) == 4 and all(map(math.isfinite, box)) else None}
