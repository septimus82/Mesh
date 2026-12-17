from __future__ import annotations

from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    from engine.behaviour_window import BehaviourWindow

ActionHandler = Callable[["BehaviourWindow"], None]

UNKNOWN_ACTION_PREFIX = "Unknown action"

