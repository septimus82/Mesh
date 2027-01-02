"""A picture of a room as it is being edited, for an AI that builds it (``look_at_room``): through the game's own camera, as a
player arriving there sees it, without the game's HUD, Studio's panels, grid or marks, and with the same things in words.

The room is entered as a new game would (what its flags hide is hidden), its unsaved changes included, drawn once into the
back buffer and read back (``engine.runtime_look``); then Studio shows the person's room again, as after every edit. All of it
between two frames: nothing flickers, nothing of the project, the selection or the history changes, and no update of the
game runs, so the same room gives the same picture: before and after a change can be compared.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from engine import runtime_look
from engine.entity_naming import shown_of
from engine.game_runtime.tick import draw_world
from engine.hd2d.picking import box
from engine.hd2d.placement import PIXELS_PER_METRE, elevation_px
from engine.physics_model import feet_y
from engine.scene_runtime.reload_check import RoomEntryError
from engine.screen_pick import _project

if TYPE_CHECKING:
    from engine.game import GameWindow
    from engine.studio import Studio

Doc = dict[str, Any]
START = "player_start"


def _refused(reason: str, message: str) -> Doc:
    return {"ok": False, "reason": reason, "message": message}


def look_at_room(studio: Studio, room: str, at: str, *, picture: bool) -> Doc:
    """``room``: a room's key, name or file ("": the one open in Studio). ``at``: what the camera looks at: ``player_start`` (or
    the room's middle without a player), an object's id or name, a structure's id, or a spot, ``x,y`` in px."""
    project, window = studio.project, studio.window
    rooms = project.rooms()
    found = [key for key, label, path in rooms if room in (key, path)] or [key for key, label, _path in rooms if room == label]
    key = project.current if not room else found[0] if len(found) == 1 else None
    if key is None:
        return _refused("unknown_room", f"There is no one room '{room}'. The rooms: {', '.join(key for key, _l, _p in rooms)}.")
    studio._install_documents()
    try:
        window.scene_controller.load_scene(project.path(key))
        missing = _aim(window, at or START)
        answer = missing or runtime_look.look(window, picture=picture, draw=draw_world, said=False)
        if answer["ok"] is True and picture:  # (a building's box needs the camera of the picture just drawn)
            answer["structures"] = _structures(window)
    except RoomEntryError as err:
        answer = _refused("room_refused", str(err))
    finally:
        studio._reload()
    return {"room": {"key": key, "label": project.label(key)}, "at": at or START, **answer}


def _aim(window: GameWindow, at: str) -> Doc | None:
    """Put the game's camera where it would be for a player standing there; a refusal when there is no such place."""
    controller, hd2d = window.scene_controller, vars(window).get("hd2d_renderer")
    player = controller._find_player_sprite()
    spot: tuple[float, float, float] | None = None  # (None: the camera's own way, on the player)
    try:
        x, y = (float(v) for v in at.split(","))
        spot = (x, y, 0.0) if math.isfinite(x) and math.isfinite(y) else None
    except ValueError:
        named = [s for s in controller.all_sprites if at in (getattr(s, "mesh_id", None), shown_of(s), getattr(s, "mesh_name", None))]
        named = [s for s in named if getattr(s, "mesh_id", None) == at] or named
        built = [s for s in hd2d.settings.structures if s.id == at] if hd2d is not None else []
        if at == START and not named:
            if player is None:
                spot = _middle(window, hd2d)
        elif len(named) == 1:
            spot = (named[0].center_x, feet_y(named[0]) if hd2d is not None else named[0].center_y, elevation_px(named[0]))
        elif built and not named:
            spot = (built[0].x, built[0].y, built[0].elevation)
        else:
            return _refused("unknown_place", (f"{len(named)} objects are called '{at}': use an id." if named else
                                              f"The room has no object or structure '{at}'.") + " at is player_start, an object's "
                            "id or name, a structure's id, or a spot as x,y in px.")
    if hd2d is not None:
        if spot is not None:
            floor = hd2d.floor_at if spot[2] == 0.0 else None
            z = floor(spot[0] / PIXELS_PER_METRE, spot[1] / PIXELS_PER_METRE, 0.0) * PIXELS_PER_METRE if floor is not None else spot[2]
            hd2d.look = (spot[0], spot[1], z, None)
        hd2d.update(0.0)
        return None
    camera = window.camera_controller
    for _ in range(2):  # (once for the zoom it aims for, once more where that zoom puts it)
        camera.arrival_at = camera.get_camera_center()  # (a room's first follow is on the spot, no glide)
        for behaviour in getattr(player, "mesh_behaviours_runtime", None) or ():
            if hasattr(behaviour, "settle_arrival"):
                behaviour.settle_arrival(0.0)
        if spot is not None:
            camera.arrival_at = camera.get_camera_center()
            window.update_camera_follow(target_x=spot[0], target_y=spot[1], dt=0.0, zoom=camera.zoom_state.target)
        camera._set_camera_zoom_value(camera.zoom_state.target)
    return None


def _structures(window: GameWindow) -> list[Doc]:
    """An HD-2D room's buildings and props in the picture, nearest first, each with the box round its corners in the window."""
    renderer, found = vars(window).get("hd2d_renderer"), []
    if renderer is None:
        return []
    for st in renderer.settings.structures:
        lo, hi = box(st, renderer.models[st.model])
        corners = [_project(window, renderer.last_vp, (x, y, z)) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]
        shown = [c for c in corners if c is not None]
        if st.id in renderer.hidden or len(shown) < 8:  # (hidden by its flags, or partly behind the camera)
            continue
        xs, ys = [c[0] for c in shown], [c[1] for c in shown]
        found.append((min(c[2] for c in shown), st.id, {"id": st.id, "model": st.model, "box": (min(xs), min(ys), max(xs), max(ys))}))
    return [row for _near, _id, row in sorted(found, key=lambda item: item[:2])]


def _middle(window: GameWindow, hd2d: Any) -> tuple[float, float, float]:
    ground = hd2d.settings.ground if hd2d is not None else None
    if ground is not None:
        return (ground.lo[0] + ground.hi[0]) / 2, (ground.lo[1] + ground.hi[1]) / 2, 0.0
    x0, y0, x1, y1 = window.camera_controller.world_rect() or (0.0, 0.0, float(window.width), float(window.height))
    return (x0 + x1) / 2, (y0 + y1) / 2, 0.0
