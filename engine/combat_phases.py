"""Fixed-tick combat phases: pure rules for an attack that winds up, commits, lands and recovers.

The single-player behaviours (``AutoAttack``, ``PatternAttacker``) run these rules on a fixed TICK_HZ step, and a
server can run the same functions authoritatively later. Nothing here touches Arcade, a window or a sprite: an attack
is ticks, metres and plain tuples.

An attack (AttackPattern) has four phases, in whole ticks:

1. **windup** (``windup`` ticks): the tell. For its first ``windup - lock`` ticks the attacker keeps aiming at its
   target; the last ``lock`` ticks are committed, so the aim no longer follows a dodging player.
2. **active** (``active`` ticks, at least 1): its first tick is the impact, the one tick its area deals damage. Nothing
   is dealt before it.
3. **recovery** (``recovery`` ticks): the attacker can't act; that's the counterattack opening.
4. **done**.

An Area is where the impact lands, in the attacker's committed frame: a circle ``reach`` m ahead of the origin with
radius ``radius``, or a box from the origin ``reach`` m ahead and ``radius`` m either side. A target counts as hit
when its point, grown by its own ``pad`` (half its body's width), touches the area.

Guard is damage mitigation, ``combat_model.TargetState.guard``: never all of it (GUARD_MAX).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

TICK_HZ = 20  # the combat step: mesh_net.protocol.HZ (tests/test_combat_phases.py keeps them equal)
GUARD_MAX = 0.9  # guard never stops all of a hit
DEFAULT_LOCK_SHARE = 0.25  # an attack's aim locks for this share of its windup unless told otherwise
SHAPES = ("circle", "box")
PHASES = ("windup", "active", "recovery", "done")


def ticks(seconds: float) -> int:
    """Whole ticks for ``seconds`` (rounded, at least 0)."""
    return max(0, round(float(seconds) * TICK_HZ))


def unit(dx: float, dy: float, default: tuple[float, float] = (0.0, -1.0)) -> tuple[float, float]:
    """(dx, dy) at length 1, or ``default`` for a zero vector."""
    length = math.hypot(dx, dy)
    return (dx / length, dy / length) if length > 1e-9 else default


def cardinal(dx: float, dy: float) -> str:
    """The 4-way facing (up/down/left/right, y up) nearest the direction (dx, dy); ties go to the horizontal."""
    if abs(dx) >= abs(dy):
        return "right" if dx > 0 else "left"
    return "up" if dy > 0 else "down"


FACING_VECTORS = {"up": (0.0, 1.0), "down": (0.0, -1.0), "left": (-1.0, 0.0), "right": (1.0, 0.0)}


@dataclass(frozen=True, slots=True)
class Area:
    """Where an impact lands, in metres, in the attacker's frame (see the module docstring)."""

    shape: str = "circle"
    reach: float = 1.0
    radius: float = 0.75

    def __post_init__(self) -> None:
        if self.shape not in SHAPES:
            raise ValueError(f"area shape must be one of {SHAPES}, not {self.shape!r}")
        if not (math.isfinite(self.reach) and math.isfinite(self.radius)) or self.reach < 0 or self.radius <= 0:
            raise ValueError("area reach must be >= 0 and radius > 0 (finite metres)")

    def centre(self, origin: tuple[float, float], facing: tuple[float, float]) -> tuple[float, float]:
        """The circle's centre, or the box's middle."""
        f = unit(*facing)
        ahead = self.reach if self.shape == "circle" else self.reach / 2
        return origin[0] + f[0] * ahead, origin[1] + f[1] * ahead

    def contains(self, origin: tuple[float, float], facing: tuple[float, float], point: tuple[float, float],
                 pad: float = 0.0) -> bool:
        """Whether ``point`` (grown by ``pad`` m) touches the area laid from ``origin`` along ``facing``."""
        f = unit(*facing)
        dx, dy = point[0] - origin[0], point[1] - origin[1]
        along, across = dx * f[0] + dy * f[1], -dx * f[1] + dy * f[0]
        if self.shape == "circle":
            return math.hypot(along - self.reach, across) <= self.radius + pad
        return -pad <= along <= self.reach + pad and abs(across) <= self.radius + pad


TRAVEL_WHEN = ("before", "after")
TRAVEL_OVER_MAX_S = 30.0  # longer than any attack: a typo, not a design


@dataclass(frozen=True, slots=True)
class Travel:
    """An attack that carries its attacker ``distance`` m along the locked facing: ``when`` "before" the blow (from the
    aim's lock, so the body is where the blow lands as it lands) or "after" it (from the blow to the attack's end), spread
    over ``over`` ticks of that span (before: the last of them; after: the first; 0: all of it). The body keeps
    ``short`` m between its edge and a target's (below 0: they overlap by that much). ``clip``: an Animator clip stem played
    while it travels ("" keeps the windup's or the active clip)."""

    distance: float
    short: float = 0.0
    over: int = 0
    when: str = "before"
    clip: str = ""

    def __post_init__(self) -> None:
        if not (math.isfinite(self.distance) and self.distance > 0):
            raise ValueError("travel distance must be above 0 (finite metres)")
        if not math.isfinite(self.short):
            raise ValueError("travel short must be a finite number of metres (below 0: the bodies overlap by that much)")
        if not isinstance(self.over, int) or isinstance(self.over, bool) or self.over < 0:
            raise ValueError(f"travel over must be a whole number of ticks >= 0, not {self.over!r}")
        if self.when not in TRAVEL_WHEN:
            raise ValueError(f"travel when must be one of {TRAVEL_WHEN}, not {self.when!r}")


@dataclass(frozen=True, slots=True)
class AttackPattern:
    """One attack's timing (ticks), area and damage. ``start_range``: start it when the target is this near (m).
    ``cooldown``: ticks after its recovery before this pattern may start again. ``telegraph``: draw its area on the
    ground during the windup. ``clips``: Animator clip stems per phase (windup/active/recovery), e.g. "windup"
    played as "windup_<facing>". ``travel``: carries the attacker to the blow (``Travel``), None: it stays put."""

    name: str
    windup: int
    recovery: int
    damage: float
    area: Area = field(default_factory=Area)
    active: int = 1
    lock: int = 0
    start_range: float = 1.0
    cooldown: int = 0
    telegraph: bool = False
    clips: tuple[tuple[str, str], ...] = ()
    travel: Travel | None = None

    def __post_init__(self) -> None:
        for name in ("windup", "recovery", "active", "lock", "cooldown"):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ValueError(f"{self.name}: {name} must be a whole number of ticks >= 0, not {value!r}")
        if self.active < 1:
            raise ValueError(f"{self.name}: active must be at least 1 tick (the impact)")
        if self.lock > self.windup:
            raise ValueError(f"{self.name}: lock ({self.lock}) can't be longer than the windup ({self.windup})")
        if not math.isfinite(self.damage) or self.damage < 0:
            raise ValueError(f"{self.name}: damage must be >= 0")
        if not math.isfinite(self.start_range) or self.start_range < 0:
            raise ValueError(f"{self.name}: start_range must be >= 0")
        if self.travel is not None and self.travel.when == "before" and self.lock < 1:
            raise ValueError(f"{self.name}: travel before the blow needs the aim to lock first (lock_s above 0, and a "
                             "windup long enough to hold a lock)")
        if self.travel is not None and self.travel.when == "after" and self.recovery < 1:
            raise ValueError(f"{self.name}: travel after the blow needs a recovery (recovery_s above 0)")

    @property
    def length(self) -> int:
        """Ticks from the first windup tick to done."""
        return self.windup + self.active + self.recovery

    def phase(self, tick: int) -> str:
        """The phase at ``tick`` (0 = the attack's first tick)."""
        if tick < self.windup:
            return "windup"
        if tick < self.windup + self.active:
            return "active"
        if tick < self.length:
            return "recovery"
        return "done"

    def clip(self, phase: str) -> str | None:
        return dict(self.clips).get(phase)

    @classmethod
    def from_config(cls, data: dict[str, Any]) -> AttackPattern:
        """A pattern from a behaviour config dict. Times are seconds (``windup_s``, ``active_s``, ``recovery_s``,
        ``lock_s``, ``cooldown_s``), turned into ticks once here so every runtime agrees. Without ``lock_s`` the aim
        locks for the windup's last quarter (DEFAULT_LOCK_SHARE): an attack that tracked its target to the moment it
        landed could never be stepped out of."""
        if not isinstance(data, dict):
            raise ValueError("an attack pattern must be an object")
        area = data.get("area") or {}
        if not isinstance(area, dict):
            raise ValueError("an attack pattern's area must be an object")
        clips = data.get("clips") or {}
        if not isinstance(clips, dict):
            raise ValueError("an attack pattern's clips must be an object")
        windup = ticks(float(data.get("windup_s", 0.5)))
        travel = data.get("travel")
        if travel is not None and not isinstance(travel, dict):
            raise ValueError("an attack pattern's travel must be an object")
        return cls(
            name=str(data.get("name") or "attack"),
            windup=windup,
            active=max(1, ticks(float(data.get("active_s", 1.0 / TICK_HZ)))),
            recovery=ticks(float(data.get("recovery_s", 0.5))),
            lock=ticks(float(data["lock_s"])) if "lock_s" in data else round(windup * DEFAULT_LOCK_SHARE),
            cooldown=ticks(float(data.get("cooldown_s", 0.0))),
            damage=float(data.get("damage", 1.0)),
            start_range=float(data.get("start_range", 1.0)),
            telegraph=bool(data.get("telegraph", False)),
            area=Area(str(area.get("shape", "circle")), float(area.get("reach", 1.0)), float(area.get("radius", 0.75))),
            clips=tuple(sorted((str(k), str(v)) for k, v in clips.items())),
            travel=None if travel is None else _travel_from_config(travel),
        )


def _travel_from_config(data: dict[str, Any]) -> Travel:
    over = 0
    if "over_s" in data:
        seconds = float(data["over_s"])
        if not (math.isfinite(seconds) and 0 < seconds <= TRAVEL_OVER_MAX_S):
            raise ValueError(f"travel over_s must be above 0 and at most {TRAVEL_OVER_MAX_S:g} seconds, not {data['over_s']!r}")
        over = max(1, ticks(seconds))  # (a short time is one tick at least: the quickest, never the slowest)
    return Travel(float(data.get("distance", 0.0)), float(data.get("short", 0.0)), over,
                  str(data.get("when", "before")), str(data.get("clip", "") or ""))


@dataclass(slots=True)
class AttackRun:
    """One attack under way: ``step`` once per tick with where the attacker is and where it would aim now."""

    pattern: AttackPattern
    origin: tuple[float, float]
    facing: tuple[float, float]
    tick: int = -1
    locked: bool = False

    @property
    def phase(self) -> str:
        return "windup" if self.tick < 0 else self.pattern.phase(self.tick)

    @property
    def done(self) -> bool:
        return self.tick >= self.pattern.length

    @property
    def progress(self) -> float:
        """How far through the windup (0..1): 1 from the impact on."""
        if self.pattern.windup <= 0:
            return 1.0
        return min(1.0, max(0.0, (self.tick + 1) / self.pattern.windup))

    def step(self, origin: tuple[float, float], aim: tuple[float, float]) -> tuple[str, ...]:
        """Advance one tick. Until the lock, the attack follows ``origin`` and ``aim``; from the lock on it stays
        where it committed. Returns the events this tick: "windup" (first tick), "commit" (the aim locks), "impact"
        (deal the damage now, once), "recovery", "done"."""
        if self.done:
            return ()
        self.tick += 1
        p, t, events = self.pattern, self.tick, []
        if t == 0:
            events.append("windup")
        if not self.locked:
            self.origin, self.facing = (float(origin[0]), float(origin[1])), unit(*aim, default=self.facing)
            if t >= p.windup - p.lock:
                self.locked = True
                events.append("commit")
        if t == p.windup:
            events.append("impact")
        if t == p.windup + p.active and p.recovery > 0:
            events.append("recovery")
        if t == p.length - 1:
            self.tick = p.length  # the last tick of the attack: done from the next step on
            events.append("done")
        return tuple(events)

    def hits(self, point: tuple[float, float], pad: float = 0.0) -> bool:
        """Whether the committed area covers ``point`` (grown by ``pad``)."""
        return self.pattern.area.contains(self.origin, self.facing, point, pad)


@dataclass(slots=True)
class Cooldown:
    """A countdown in ticks: ready at 0."""

    remaining: int = 0

    def start(self, length: int) -> None:
        self.remaining = max(0, int(length))

    def tick(self) -> None:
        if self.remaining > 0:
            self.remaining -= 1

    @property
    def ready(self) -> bool:
        return self.remaining <= 0


def segment_hits_box(p0: tuple[float, float], p1: tuple[float, float], lo: tuple[float, float],
                     hi: tuple[float, float]) -> bool:
    """Whether the segment p0-p1 touches the axis-aligned box lo-hi (Liang-Barsky clipping; any units)."""
    t0, t1 = 0.0, 1.0
    for axis in (0, 1):
        d = p1[axis] - p0[axis]
        if abs(d) < 1e-12:
            if p0[axis] < lo[axis] or p0[axis] > hi[axis]:
                return False
            continue
        a, b = (lo[axis] - p0[axis]) / d, (hi[axis] - p0[axis]) / d
        t0, t1 = max(t0, min(a, b)), min(t1, max(a, b))
        if t0 > t1:
            return False
    return True


def in_reach(attacker: tuple[float, float], target: tuple[float, float], reach: float, pad: float = 0.0) -> bool:
    """Whether ``target`` (grown by ``pad`` m) is within ``reach`` m of ``attacker``: a melee swing at a chosen target."""
    return math.hypot(target[0] - attacker[0], target[1] - attacker[1]) <= reach + pad


def in_front(attacker: tuple[float, float], facing: tuple[float, float], target: tuple[float, float],
             half_angle_deg: float) -> bool:
    """Whether ``target`` lies within ``half_angle_deg`` either side of ``facing`` from ``attacker`` (or on it)."""
    dx, dy = target[0] - attacker[0], target[1] - attacker[1]
    if math.hypot(dx, dy) < 1e-9:
        return True
    f, d = unit(*facing), unit(dx, dy)
    return f[0] * d[0] + f[1] * d[1] >= math.cos(math.radians(half_angle_deg)) - 1e-9


def approach_step(attacker: tuple[float, float], target: tuple[float, float], reach: float, pad: float,
                  max_step: float) -> tuple[float, float]:
    """The move (m) that brings ``attacker`` just within ``reach`` of ``target``, no longer than ``max_step``: (0, 0)
    when already in reach, or when the gap is more than ``max_step`` (no chase)."""
    gap = math.hypot(target[0] - attacker[0], target[1] - attacker[1]) - (reach + pad) + 0.05
    if gap <= 0 or gap > max_step:
        return 0.0, 0.0
    f = unit(target[0] - attacker[0], target[1] - attacker[1])
    return f[0] * gap, f[1] * gap
