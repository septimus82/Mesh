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

Beside the clock, the room shown keeps its own environment here (``room``: a ``RoomEnvironment``): the water surfaces
and ripples, the campfires, a 2D room's weather and water layers (with why they are off) and the footprints. Each
effect module reads and writes its own part (``engine.water``: the water; ``engine.fire``: the campfires; and so on);
``enter_room`` replaces the whole of it, so nothing of the last room's carries into the next.

This module imports nothing of the engine, so every reader can import it without joining an import cycle.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class RoomEnvironment:
    """The room shown's own environment, as its effects register it (environment state only: no renderer, lighting or
    audio). A fresh one comes with each room (``enter_room``)."""

    water_bodies: list[Any] = field(default_factory=list)  # engine.water.Body: its water surfaces, as they register
    water_steps: list[tuple[float, float, float]] = field(default_factory=list)  # ripples: (x m, y m, room_time)
    water: Any = None  # a 2D room's water layer (engine.water.WaterLayer); an HD-2D room's is its renderer's
    water_error: str | None = None  # why a 2D room's water is off (the driver refused it)
    campfires: list[Any] = field(default_factory=list)  # engine.fire.Hearth: its campfires, as they register
    particles: Any = None  # a 2D room's weather layer (engine.scene_particles.ParticleLayer); HD-2D's: its renderer's
    particles_error: str | None = None  # why its weather is off
    particles_notice: str | None = None  # what of its weather is set aside (an unusable wind, rain indoors)
    marks: Any = None  # engine.surface_fx.Marks: its footprints and dust (made on the first)


@dataclass
class EnvironmentState:
    """One per window (``window.environment``, made by ``environment_of``)."""

    time: float = 0.0  # s: the presentation clock; ``advance`` is its only writer
    room_epoch: float = 0.0  # ``time`` when the room shown was built (``enter_room``)
    room: RoomEnvironment = field(default_factory=RoomEnvironment)  # the room shown's own (``enter_room``: afresh)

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
    """A room is being built: its ``room_time`` starts at 0 (``time`` runs on), and its own environment starts empty
    (the last room's GPU layers are freed first: engine.scene_lifecycle_controller)."""
    env = environment_of(window)
    env.room_epoch = env.time
    env.room = RoomEnvironment()
