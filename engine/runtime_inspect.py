"""What one character of the running game is doing, and why, for an AI finding out (``debug_inspect``).

Each behaviour of the object tells its own state (``Behaviour.explain``); one that tells nothing, a game's own say, is shown by its
plain fields (``runtime_debug.plain``), so nothing has to be written for it to appear. Asked between two updates and only when
somebody asks; it only reads. One behaviour that fails says so and the others are still told. An answer is at most ``BYTES_MAX``
bytes of JSON: beyond that the largest behaviours are left out, and say so.
"""

from __future__ import annotations

import dataclasses
import json
from typing import TYPE_CHECKING, Any

from engine.behaviours.auto_attack import away_m
from engine.behaviours.utils import game_clock
from engine.hd2d.world import elevation_of
from engine.runtime_debug import plain, playtest_view, shown_too
from engine.runtime_diagnose import _behaviour_name, _find_sprite, _not_in_room
from engine.swallowed_exceptions import _log_swallow

if TYPE_CHECKING:
    from engine.game import GameWindow

Doc = dict[str, Any]
BYTES_MAX, BEHAVIOURS_MAX, ENTRIES_MAX = 20_000, 40, 40
NOT_TOLD = {"entity", "window", "config", "body", "_authored", "_explicit_params"}  # (where it hangs, not what it does)


def inspect(out: Doc, studio: Any, window: GameWindow, project: Any, entity_id: str, playtest: Doc) -> Doc:
    """The answer while a play-test runs (``runtime_diagnose.diagnose`` calls it, and answers every other case)."""
    out = {**{k: v for k, v in out.items() if k != "searched"}, "status": "playing", "playtest": playtest_view(playtest)}
    sprite = _find_sprite(window, entity_id)
    if sprite is None:
        observed, causes, _flags = _not_in_room(project, window, entity_id, window.get_flag)
        return {**out, "in_room": False, "why": observed[0]["message"], "observed": observed, "possible_causes": causes}
    player = window.scene_controller._find_player_sprite()
    waits = ("it is hidden" if not getattr(sprite, "visible", True) else
             "it is frozen: none of its behaviours runs" if getattr(sprite, "frozen", False) else "")
    rows = [_told(behaviour) for behaviour in list(getattr(sprite, "mesh_behaviours_runtime", None) or ())[:BEHAVIOURS_MAX]]
    out.update(in_room=True, now_s=game_clock(window), waits=waits, behaviours=rows, player_m=None if player is None else away_m(player, sprite), entity={
        "id": plain(getattr(sprite, "mesh_id", None)), "name": plain(getattr(sprite, "mesh_name", None)), **shown_too(sprite),
        "tag": plain(getattr(sprite, "mesh_tag", None)), "x": plain(float(sprite.center_x)), "y": plain(float(sprite.center_y)),
        "elevation_m": round(elevation_of(sprite), 3)})
    while len(json.dumps(out)) > BYTES_MAX:
        largest = max(range(len(rows)), key=lambda i: len(json.dumps(rows[i])))
        rows[largest] = {"type": rows[largest]["type"], "omitted": "size_limit"}
    return out


def _told(behaviour: Any) -> Doc:
    """One behaviour, as JSON data whatever a game's own ``explain`` returns or its fields hold."""
    name: Doc = {"type": plain(_behaviour_name(behaviour))}
    try:
        told = behaviour.explain() if callable(getattr(behaviour, "explain", None)) else None
        row = plain(told, 1, ENTRIES_MAX) if isinstance(told, dict) and told else {"fields": plain(_fields(behaviour), 1, ENTRIES_MAX)}
        json.dumps(row)
        return {**row, **name}
    except Exception as exc:  # (a game's own behaviour may fail in any way: the others are still told)
        _log_swallow("RINSP-001", "a behaviour could not be told")
        return {**name, "failed": type(exc).__name__}


def _fields(behaviour: Any) -> Doc:
    """Its attributes as they are (no property or method is called); a small record (a cooldown) is written out."""
    return {name: {f.name: getattr(value, f.name, None) for f in dataclasses.fields(value)}
            if dataclasses.is_dataclass(value) and not isinstance(value, type) else value
            for name, value in vars(behaviour).items() if name not in NOT_TOLD and not name.startswith("_mesh")}
