"""What one character of the running game is doing, and why, for an AI finding out (``debug_inspect``).

Each behaviour tells its own state (``Behaviour.explain``); one that tells nothing, a game's own say, is shown by its plain fields.
Asked between two updates; it only reads. One that fails says so and the others are still told. Beyond ``BYTES_MAX`` bytes of JSON
the largest behaviours are left out, and say so.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable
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
    waits = ("the game is over: nothing in the room moves" if window.game_over else "the game is paused: nothing in the room moves" if window.paused else
             "it is hidden" if not getattr(sprite, "visible", True) else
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
    row, failed = _read(_row, behaviour)
    return {**({"failed": failed} if failed else row), "type": plain(_behaviour_name(behaviour))}


def _row(behaviour: Any) -> Doc:
    told = behaviour.explain() if callable(getattr(behaviour, "explain", None)) else None
    if isinstance(told, dict) and told:
        return dict(plain(told, 1, ENTRIES_MAX))
    # Its attributes as they are. No method is called and no property of its own; an object it holds is asked its ``mesh_name``.
    names = sorted(name for name in vars(behaviour) if name not in NOT_TOLD and not name.startswith("_mesh"))
    fields = {name: _read(_field, vars(behaviour)[name]) for name in names[:ENTRIES_MAX]}
    return {"fields": {name: f"<not readable: {failed}>" if failed else value for name, (value, failed) in fields.items()},
            **({"more_fields": len(names) - ENTRIES_MAX} if len(names) > ENTRIES_MAX else {})}


def _field(value: Any) -> Any:
    if dataclasses.is_dataclass(value) and not isinstance(value, type):  # (a small record, a cooldown say: written out)
        value = {f.name: getattr(value, f.name, None) for f in dataclasses.fields(value)}
    return plain(value, 2)


def _read(ask: Callable[[Any], Any], about: Any) -> tuple[Any, str]:
    """What ``ask`` gives, as JSON data, and ""; or None and its error's name (a game's own code may fail in any way, or exit)."""
    try:
        json.dumps(told := ask(about))
        return told, ""
    except (Exception, SystemExit) as exc:
        _log_swallow("RINSP-001", "a behaviour, or a field of it, could not be told")
        return None, type(exc).__name__
