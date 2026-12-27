"""What belongs to one play session and isn't in the game state, so isn't saved (TD4 X-d).

One per window (``window.session_state``). A new game session replaces the whole of it
(``engine.game_state_controller.reset_session``: New Game, another project, Studio's Play and Stop), so a value added
here can't be forgotten there. Continue and loading a save keep it (but the boss toasts): they load into the same session. So do a room
change, a respawn and a retry.

Each part has one user, which reads and writes only its own. State of a room, of the launch or of the player's settings
doesn't belong here, nor anything a save must keep (that is ``GameState``'s).

This module imports nothing of the engine, so every user can import it without joining an import cycle.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(slots=True)
class OlderSave:
    """An older save's load still waiting for its room (``engine.savegame``; the room load reads and clears it)."""

    scene_path: str | None = None  # read once, by the load it asked for
    player_pos: tuple[float, float] | None = None  # where that room puts the player


@dataclass(slots=True)
class BossToasts:
    """The HUD's boss and mini-boss toasts (``engine.ui_overlays.hud``): once per visit to a room, however often the player
    tries again there. A save that is loaded starts them afresh (``engine.scene_lifecycle_controller``)."""

    scene_id: str | None = None  # the room ``seen`` is about: a boss in another room starts it afresh
    seen: set[str] = field(default_factory=set)
    gold_before: dict[str, float] = field(default_factory=dict)  # by boss: the gold before its reward ("+7g")


@dataclass(slots=True)
class ShownOnce:
    """Shown once a session. The first three are for a window without ``set_flag``: a game keeps them as flags."""

    quest_log_opened: bool = False  # the quest log opened by itself (engine.action_runtime.registry)
    quest_log_hint: bool = False  # engine.ui_overlays.hud
    controls_hint: bool = False  # engine.ui_overlays.hud
    demo_endcap: bool = False  # "DEMO COMPLETE" (engine.ui_overlays.demo_complete_overlay)


@dataclass(slots=True)
class InteriorHint:
    """The demo's "head inside" hint (``engine.quest_ui``)."""

    shown: bool = False
    remaining: float | None = None  # s until it shows; None: not counting


@dataclass(slots=True)
class SessionState:
    older_save: OlderSave = field(default_factory=OlderSave)
    boss_toasts: BossToasts = field(default_factory=BossToasts)
    shown: ShownOnce = field(default_factory=ShownOnce)
    interior_hint: InteriorHint = field(default_factory=InteriorHint)
    # the events the reset itself queued (a new game's quests starting): its first room keeps them, and drops the old
    # room's (engine.scene_runtime.transitions)
    start_events: list[Any] = field(default_factory=list)


class HasSessionState(Protocol):
    """What this module needs of a window (GameWindow makes it; a stand-in gets one on first use)."""

    session_state: SessionState


def session_state_of(window: HasSessionState) -> SessionState:
    """The window's session, made on first use for a stand-in window."""
    try:
        return window.session_state
    except AttributeError:  # (a stand-in window: GameWindow makes its own in __init__)
        window.session_state = SessionState()
        return window.session_state
