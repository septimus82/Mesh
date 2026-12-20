"""The environment's one presentation clock (TD3-T3b).

Everything that only animates the picture reads it: the water (puddles, ponds, rivers, waterfall spray), the
decoration's motion and the campfires, the weather particles, the footprints and dust as they fade, the 2D lights'
flicker and the wind heard. It stops while the game is paused or over (the game's tick doesn't advance it then), runs
in Mesh Studio's edit view, and never jumps: it is advanced once a frame by each loop (the game's tick, Studio's edit
view, the online client's frame) and nothing else writes it.

Two readings:

- ``time``: since the window opened. The decoration's motion and the 2D flicker read it, so they run on across
  room loads and Studio's reloads.
- ``room_time``: since the room shown was built (``enter_room``). The water, the weather and the footprints read
  it, so they start afresh in each room, as each room's own.

The day/night hour is not this clock: it is gameplay (saved, restored, held, read by shops and schedules) and stays
``engine.day_night``'s.

This module imports nothing of the engine, so every reader can import it without joining an import cycle.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass
class EnvironmentState:
    """One per window (``window.environment``, made by ``environment_of``)."""

    time: float = 0.0  # s: the presentation clock; ``advance`` is its only writer
    room_epoch: float = 0.0  # ``time`` when the room shown was built (``enter_room``)

    @property
    def room_time(self) -> float:
        """s since the room shown was built."""
        return self.time - self.room_epoch


class HasEnvironment(Protocol):
    """What this module needs of a window: its clock (GameWindow makes it; a stand-in gets one on first use)."""

    environment: EnvironmentState


def environment_of(window: HasEnvironment) -> EnvironmentState:
    """The window's clock, made on first use (a stand-in window in a test gets one too)."""
    try:
        return window.environment
    except AttributeError:  # (a stand-in window: GameWindow makes its own in __init__)
        window.environment = EnvironmentState()
        return window.environment


def advance(window: HasEnvironment, delta_time: float) -> None:
    """One frame of the loop that shows the window (never a negative step)."""
    environment_of(window).time += max(0.0, float(delta_time))


def enter_room(window: HasEnvironment) -> None:
    """A room is being built: its ``room_time`` starts at 0 (``time`` runs on)."""
    env = environment_of(window)
    env.room_epoch = env.time
