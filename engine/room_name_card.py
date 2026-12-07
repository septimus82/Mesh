"""The room-name card: on a real entry into a room the room's name fades in, holds and fades out, once.

Config ``room_name_card`` (off by default): ``true`` or ``{"seconds_in": 0.4, "hold": 1.6, "seconds_out": 0.6,
"first_visit_only": false}`` (a key left out keeps its default). Room setting ``settings.room_name_card``: the same,
plus ``text``, or ``false`` for no card in that room. The room's value wins (as the transition fade's
``scene_fade_enabled``): its object's keys over the config's. The text, first found: the room's ``text``, the room's
label in the world, the room file's ``name``; translated (``tr``).

A real entry is a door into another room or New Game: ``scene_loaded``'s ``entered`` (never a save load, a reload or
a respawn into the room the player was in). ``first_visit_only`` remembers the rooms entered in the game-state
variable ``rooms_entered`` (noted as the room loads, before ``scene_loaded``; saved with the game; New Game starts it
empty). Pure: drawn by
engine.ui_overlays.room_name_card.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Any

KEY = "room_name_card"
VISITED = "rooms_entered"  # game-state variable: the rooms entered, for first_visit_only
TIMING = ("seconds_in", "hold", "seconds_out")
MAX_TEXT = 80


class CardError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Card:
    seconds_in: float = 0.4
    hold: float = 1.6
    seconds_out: float = 0.6
    first_visit_only: bool = False
    text: str = ""

    @property
    def total(self) -> float:
        return self.seconds_in + self.hold + self.seconds_out

    def alpha(self, age: float) -> float:
        """How visible the card is ``age`` seconds after it began, 0..1."""
        if age < self.seconds_in:
            return max(0.0, age / self.seconds_in)
        age -= self.seconds_in
        if age < self.hold:
            return 1.0
        age -= self.hold
        return max(0.0, 1.0 - age / self.seconds_out) if age < self.seconds_out else 0.0


def _keys(raw: dict[str, Any], *, room: bool, where: str) -> dict[str, Any]:
    allowed = (*TIMING, "first_visit_only", *(("text",) if room else ()))
    unknown = sorted(str(k) for k in raw if k not in allowed)
    if unknown:
        raise CardError(f"{where} has no setting {unknown[0]!r} (it takes {', '.join(allowed)})")
    out: dict[str, Any] = {}
    for key in TIMING:
        if key in raw:
            value = raw[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
                    or not 0 <= value <= 60:
                raise CardError(f"{where}.{key} is seconds from 0 to 60 (got {value!r})")
            out[key] = float(value)
    if "first_visit_only" in raw:
        if not isinstance(raw["first_visit_only"], bool):
            raise CardError(f"{where}.first_visit_only is true or false (got {raw['first_visit_only']!r})")
        out["first_visit_only"] = raw["first_visit_only"]
    if "text" in raw:
        text = raw["text"]
        if not isinstance(text, str) or len(text.strip()) > MAX_TEXT or "\n" in text:
            raise CardError(f"{where}.text is one line of at most {MAX_TEXT} characters (got {text!r})")
        out["text"] = text.strip()
    return out


def check(raw: Any, *, room: bool) -> None:
    """Raise CardError when ``raw`` isn't a card setting (the config's, or with ``room`` a room's)."""
    where = "settings.room_name_card" if room else "room_name_card"
    if raw is None or isinstance(raw, bool):
        return
    if not isinstance(raw, dict):
        raise CardError(f"{where} is true, false or an object of its settings (got {raw!r})")
    _keys(raw, room=room, where=where)


def resolve(config_value: Any, settings: Any) -> Card | None:
    """The card this room shows (None: none): the room's ``room_name_card`` when it has one, else the config's.
    Raises CardError for a value that isn't one."""
    check(config_value, room=False)
    base = Card(**_keys(config_value, room=False, where=KEY)) if isinstance(config_value, dict) else Card()
    room = settings.get(KEY) if isinstance(settings, dict) else None
    if isinstance(settings, dict) and KEY in settings:
        check(room, room=True)
        if room is None or room is False:
            return None
        return replace(base, **_keys(room, room=True, where=f"settings.{KEY}")) if isinstance(room, dict) else base
    return base if config_value is True or isinstance(config_value, dict) else None


def world_label(world: Any, room: str) -> str:
    """The room's label in the world (``world.json`` scenes), or ""."""
    meta = getattr(world, "export_metadata", None)
    if world is None or not callable(meta):
        return ""
    room = room.replace("\\", "/")
    for key in meta().get("scene_keys") or ():
        path = str(world.get_scene_path(key) or "").replace("\\", "/").strip()
        if path and (room == path or room.endswith("/" + path.removeprefix("./"))):
            return str(world.get_scene_label(key) or "").strip()
    return ""


def first_visit(state: Any, room: str) -> bool:
    """Whether ``room`` is entered for the first time in this game, noting it in ``rooms_entered``."""
    if state is None:
        return True
    seen = state.get_var(VISITED, None)
    seen = [str(r) for r in seen] if isinstance(seen, list) else []
    if room in seen:
        return False
    state.set_var(VISITED, sorted([*seen, room]))
    return True


def note_entry(window: Any, controller: Any) -> bool:
    """On a real entry into the room ``controller`` has just loaded: whether it is the room's first in this game, noted
    in ``rooms_entered`` now (only for a card with ``first_visit_only``; True for any other: nothing to track)."""
    try:
        card = resolve(getattr(getattr(window, "engine_config", None), KEY, False),
                       getattr(controller, "scene_settings", None))
    except CardError:
        return True  # (the overlay warns)
    if card is None or not card.first_visit_only:
        return True
    return first_visit(getattr(window, "game_state_controller", None), str(getattr(controller, "room_path", "") or ""))
