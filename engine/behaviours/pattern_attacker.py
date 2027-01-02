"""PatternAttacker behaviour: an enemy whose attacks wind up, commit, land and recover on fixed ticks (prototype C1).

Each attack is an engine.combat_phases.AttackPattern (``patterns``: a list, first ready one in range wins; times in
seconds, turned into TICK_HZ ticks once). The enemy:

- **is hostile** once ``require_flag`` is set (empty: always), or once something hurts it, or once its pack alerts it;
- **engages** a ``target_tag`` entity within ``aggro_range`` that is on its level and in sight, and never leaves
  ``leash_range`` of where it started: a target beyond that is let go and it walks home (no chasing across the room); one it
  merely loses sight of (a pillar's corner) it goes on after for a second, beginning no blow, then lets go as well;
- **approaches** at ``speed`` until a pattern's ``start_range`` reaches the target, through the room's collision (in an
  HD-2D room on its floors, as the player moves: World.move);
- **attacks**: the windup tells (its clip, and its area on the ground when the pattern has ``telegraph``: the entity's
  ``mesh_telegraph``, which the HD-2D renderer draws), aims at the target until the pattern's lock, then commits
  (facing 4-way: the clip shown and the area always agree); the impact tick deals the pattern's damage once, to each
  target the committed area covers that is on its level (Health.apply_damage: Guard mitigates); then it recovers (the
  opening), and rests ``rest`` seconds before choosing again;
- **carries its attacker** when a pattern has ``travel`` (``{"distance": m, "short": m, "over_s": s, "when": "before"|"after",
  "clip": stem}``): the body moves ``distance`` m along the locked facing through the room's own movement (``_move``: walls,
  solids, ledges, water; HD-2D floors), "before" the blow (from the aim's lock, so it is where the blow lands as it lands)
  or "after" it (from the blow to the end of the attack), over ``over_s`` of that span (the last part before the blow, the first after it).
  The area stays laid where it locked, so what
  is drawn is what hits, blocked or not. It stops at its leash, at a wall (``enemy_attack_blocked``: ``travelled``, ``distance``)
  and ``short`` m (below 0: overlapping by that much; 0 for a solid attacker) before the edge of any ``target_tag`` body on
  its level that stands in its path: it passes through one only if ``short`` says so (far below 0).
  It waits with the attack (paused, a conversation, a cutscene), is dropped with it
  (hidden or beaten) and stops if its target leaves;
- **flinches** (its ``hurt`` clip) when hurt between attacks;
- **fights as a pack** (``pack``, a name; empty: alone): when a member engages a target, or is hurt by one (a
  ``combat_hit`` naming it, whose attacker is a ``target_tag`` entity of that name: a direct hit such as AutoAttack's;
  a projectile or hitbox names itself, so its hit only provokes), every other PatternAttacker in the room with the same
  ``pack`` is alerted once, in stable entity id order, and engages that target if it is free, shown, not frozen, and
  the target is on its level, in its sight and within its own leash (it never chases beyond that, and lets go by its
  usual rules). A killing blow counts too: the beaten member is gone before events reach it, so its packmates take up
  the ``combat_death`` naming it. An alerted member is provoked (hostile even before its ``require_flag``) and alerts
  no one in turn (no cascade);
- **drops** an attack under way, silently (no ``enemy_attack_done``, no cooldown or rest), when it is hidden or
  beaten: shown again, it may begin a fresh windup straight away.

Clips are Animator clips ``<stem>_<facing>`` (stems from each pattern's ``clips``, and ``hurt_clip``). Events:
``enemy_attack_windup``, ``enemy_attack_commit``, ``enemy_attack_impact`` (``hits``, the names hit), ``enemy_attack_
recovery``, ``enemy_attack_done``, ``enemy_attack_blocked`` (a wall stopped a travelling attack), ``enemy_engaged``, ``enemy_disengaged``, ``enemy_hurt``.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from engine.combat_constants import EVENT_COMBAT_DEATH, EVENT_COMBAT_HIT
from engine.combat_phases import FACING_VECTORS, TICK_HZ, AttackPattern, AttackRun, Cooldown, cardinal, in_reach, ticks
from engine.event_emit import emit_gameplay_event
from engine.hd2d.search import Search
from engine.hd2d.world import NAV_CELL, World, awaits_floor, elevation_of, same_level
from engine.hud_model import find_player
from engine.physics_model import entity_aabb
from engine.swallowed_exceptions import _log_swallow

from ..log_utils import get_logger
from .auto_attack import PX, alive, away_m, behaviour_named, called, centre_m, last_noted, line_clear, named, nearest_tagged, no_damage, pad_m, why_not
from .base import Behaviour, ParamDef
from .registry import register_behaviour
from .utils import game_clock, play_blocked, why_blocked
from .way_home import BLOCKED_S, REACHED, STAND_S, TRIES, WayHome, plan, poll

ROUND_MOVED = 2.0  # m: the target has moved this far from where a way round was made for it: it is asked for again
ROUND_REPLAN_S = 1.5  # s: ... at most this often
ROUND_IDLE_S = 2.0  # s: with no way round a chaser stands facing its target this long (or until it has moved ROUND_MOVED), then tries again
HELD_BY = 0.02  # a straight chase step that moved under this share of what it asked is held (against a bank or a wall)
REMEMBER_S = 1.0  # when only the sight of its target is lost it goes on after them this long, beginning no blow, before it lets go

if TYPE_CHECKING:
    from arcade import Sprite

    from engine.behaviour_window import BehaviourWindow

_LOG = get_logger(__name__)
MAX_TICKS_PER_FRAME = 5
BLOCKED_BY = 0.02  # m: a lunge step that moved this much less than asked met a wall
IMPACT_FLASH_TICKS = 3  # the telegraph stays this long after the impact, marked as landed

class _Lunge:
    """A travelling attack's progress: metres done along the locked facing, and whether it has stopped for good."""

    __slots__ = ("run", "done", "stopped")

    def __init__(self, run: AttackRun) -> None:
        self.run, self.done, self.stopped = run, 0.0, False


_FIELDS = [
    ("target_tag", "string", "player", "Tag of the entity it attacks"),
    ("aggro_range", "float", 160.0, "How near (px) a target must come before it engages"),
    ("leash_range", "float", 256.0, "How far (px) from where it started it may go"),
    ("speed", "float", 36.0, "Walking speed (px/s)"),
    ("rest", "float", 0.6, "Seconds between one attack's end and choosing the next"),
    ("require_flag", "string", "", "Hostile only once this game flag is set (or once hurt, or alerted by its pack); empty: always"),
    ("hurt_clip", "string", "hurt", "Animator clip stem played briefly when hurt (empty: none)"),
    ("goes_round", "bool", True, "A chase held up by water or an obstacle looks for a way round it; off: it stands at the bank "
                                 "facing its target, and goes on when the straight way is free"),
    ("pack", "string", "", "Pack name: when one member engages a target or is hurt by one, the others in the room with "
                           "this pack engage it too (each within its own leash, level and sight); empty: alone"),
]


@register_behaviour(
    "PatternAttacker",
    description="Enemy attacks with a windup, a committed area, one impact and a recovery, on fixed ticks.",
    config_fields=[{"name": n, "type": t, "default": d, "description": desc} for n, t, d, desc in _FIELDS]
    + [{"name": "patterns", "type": "array", "default": [],
        "description": "Attack patterns (engine.combat_phases.AttackPattern.from_config), first ready one in range"}],
)
class PatternAttacker(Behaviour):
    """An enemy's telegraphed attacks (see the module docstring)."""

    PARAM_DEFS = {**{n: ParamDef({"string": str, "float": float, "bool": bool}[t], default=d, description=desc)
                     for n, t, d, desc in _FIELDS},
                  "patterns": ParamDef(list, default=[], description="Attack patterns, first ready one in range")}

    def __init__(self, entity: "Sprite", window: BehaviourWindow, **config: Any) -> None:
        super().__init__(entity, window, **config)
        c = self.config
        self.target_tag = str(c.get("target_tag", "player"))
        self.aggro_range, self.leash_range = float(c.get("aggro_range", 160.0)) / PX, float(c.get("leash_range", 256.0)) / PX
        self.speed = float(c.get("speed", 36.0))
        self.rest = ticks(float(c.get("rest", 0.6)))
        self.require_flag = str(c.get("require_flag", "") or "")
        self.hurt_clip = str(c.get("hurt_clip", "hurt") or "")
        self.pack = str(c.get("pack", "") or "").strip()
        self.goes_round = bool(c.get("goes_round", True))
        self._hit_by: str | None = None  # (pack only: the attacker's name from a combat_hit naming this entity)
        self._hit_mate = ""  # (with _hit_by: the id of the beaten packmate it came from; empty: it was hit itself)
        self._mate_ids: frozenset[str] | None = None  # (pack only: its packmates' ids, read on its first update)
        self.patterns: list[AttackPattern] = []
        for raw in c.get("patterns") or []:
            try:
                self.patterns.append(AttackPattern.from_config(raw))
            except (TypeError, ValueError, OverflowError) as exc:
                _log_swallow("PATK-001", f"PatternAttacker: a pattern was refused: {exc}", once=True)
        self.cooldowns = {p.name: Cooldown() for p in self.patterns}
        self.resting = Cooldown()
        self.home = centre_m(entity)
        self._way = WayHome()  # (the way home when its straight walk is blocked)
        self._round = WayHome()  # (the chase's way round, and whom it is for)
        self._round_for: Any | None = None
        self._home_z = elevation_of(entity)  # (the level its home is on, and the home it is for)
        self._home_z_of: tuple[float, float] | None = self.home
        self.target: Any | None = None
        self.run: AttackRun | None = None
        self._warned_short = False
        self._after_clip = False  # (a travel clip after the blow was really asked for: the recovery's waits for it)
        self._lunge: _Lunge | None = None  # (a pattern with ``travel``: from its commit to its impact)
        self.provoked = False
        self._unseen = 0  # (ticks it has gone on after a target it cannot see; REMEMBER_S)
        self._side: tuple[Any, int] = (None, 1)  # (_apart: its target, and which way round it the body steps)
        self._stepping = False
        self._scanned = -1
        self._own_rest = 0  # (ticks left of the rest after its own blow; ``resting`` longer than this was set from outside: a stun)
        self.facing = "down"
        self.tick_count = 0
        self._acc = 0.0
        self._flash = 0
        self._last_blow: dict[str, Any] | None = None  # (for ``explain``: names and numbers, never saved)
        self._hp: float | None = None  # (read on the first update: a loaded save may restore a lower one first)
        body: Any = entity  # (the entity, for its runtime attributes: mesh_telegraph, mesh_velocity_*)
        self.body = body
        body.mesh_telegraph = None

    # ------------------------------------------------------------------ helpers
    def _health_hp(self) -> float | None:
        health = behaviour_named(self.entity, "Health")
        return float(getattr(health, "hp", 0.0)) if health is not None else None

    def _animator(self) -> Any | None:
        return behaviour_named(self.entity, "SpriteAnimatorBehaviour")  # (the Animator's class)

    def _play(self, stem: str | None, ticks_long: int) -> bool:
        """Ask the Animator for ``stem``'s clip (False: nothing asked, no such clip)."""
        animator = self._animator()
        if animator is None or not stem:
            return False
        clip = f"{stem}_{self.facing}"
        if clip in getattr(animator, "animations", {}):
            animator.request_state_override(clip, clip, max(1, ticks_long) / TICK_HZ)
            return True
        return False

    def _face(self, facing: str) -> None:
        self.facing = facing
        animator = self._animator()
        if animator is not None and callable(getattr(animator, "set_facing", None)):
            animator.set_facing(facing)

    def hostile(self) -> bool:
        if self.provoked or not self.require_flag:
            return True
        get_flag = self.window.get_flag
        return bool(get_flag(self.require_flag)) if callable(get_flag) else False

    def _valid(self, target: Any) -> bool:
        return not self._why_not(target)

    def _why_not(self, target: Any) -> str:
        return why_not(self.window, self.entity, target, level=self._same_level)

    def _same_level(self, target: Any) -> bool:
        return same_level(getattr(self.window, "hd2d_world", None), self.entity, target)

    def _find_target(self) -> Any | None:
        controller = self.window.scene_controller
        me, best = centre_m(self.entity), None
        for s in getattr(controller, "all_sprites", None) or ():
            if s is self.entity or getattr(s, "mesh_tag", None) != self.target_tag:
                continue
            c = centre_m(s)
            d = math.hypot(c[0] - me[0], c[1] - me[1])
            if d <= self.aggro_range and self._within_leash(c) and self._valid(s) and (best is None or d < best[0]):
                best = (d, s)
        return best[1] if best else None

    def _within_leash(self, point: tuple[float, float]) -> bool:
        return math.hypot(point[0] - self.home[0], point[1] - self.home[1]) <= self.leash_range

    # ------------------------------------------------------------------ the pack
    def join(self, target: Any) -> bool:
        """A packmate's alert: engage ``target`` if free, shown and not frozen, and the target is on its level, in sight
        and within its leash. Idempotent: an engaged member keeps its own target."""
        if self.target is not None or not alive(self.entity) or getattr(self.entity, "frozen", False):
            return False
        if not (self._valid(target) and self._within_leash(centre_m(target))):
            return False
        self.provoked = True
        self.target, self._unseen = target, 0
        self._emit("enemy_engaged", pack=self.pack)
        return True

    def _alert_pack(self, target: Any, settles: str = "") -> None:
        """One alert to every other member of the pack in the room, in stable entity id order. ``settles``: the beaten
        packmate's id this alert answers, so no other member answers it again (one alert round per death)."""
        if not self.pack:
            return
        controller = self.window.scene_controller
        mates = []
        for s in getattr(controller, "all_sprites", None) or ():
            mate = behaviour_named(s, "PatternAttacker") if s is not self.entity else None
            if mate is not None and getattr(mate, "pack", "") == self.pack:
                mates.append(mate)
        for mate in sorted(mates, key=lambda b: (str(getattr(b.entity, "mesh_id", "") or ""),
                                                 str(getattr(b.entity, "mesh_name", "") or ""))):
            if settles and mate._hit_mate == settles:
                mate._hit_by, mate._hit_mate = None, ""
            mate.join(target)

    def _attacker_named(self, name: str) -> Any | None:
        """The ``target_tag`` entity called ``name`` that hurt it (several: the nearest, then the lowest id)."""
        controller = self.window.scene_controller
        me, found = centre_m(self.entity), []
        for s in getattr(controller, "all_sprites", None) or ():
            if (s is not self.entity and getattr(s, "mesh_tag", None) == self.target_tag
                    and str(getattr(s, "mesh_name", "") or "") == name and alive(s)):
                c = centre_m(s)
                found.append((math.hypot(c[0] - me[0], c[1] - me[1]), str(getattr(s, "mesh_id", "") or ""), s))
        if found:
            return min(found, key=lambda f: (f[0], f[1]))[2]
        if name == "player":  # (AutoAttack's name for a player without one: the room's player)
            player = find_player(self.window)
            if player is not None and getattr(player, "mesh_tag", None) == self.target_tag and alive(player):
                return player
        return None

    def _read_mates(self) -> frozenset[str]:
        """Its packmates' ids, read once (on its first update, all built): a beaten one is gone from the room before its
        combat_death arrives."""
        # ponytail: read once, on its first update; a packmate spawned later isn't known here, and a member whose update
        # hasn't run yet (killed while paused before the room's first frame) knows none: that killing blow then alerts
        # no one. Re-read on spawn (and read at build) if packs ever spawn mid-room.
        if self._mate_ids is None:
            controller = self.window.scene_controller
            ids = set()
            for s in getattr(controller, "all_sprites", None) or ():
                mate = behaviour_named(s, "PatternAttacker") if s is not self.entity else None
                if mate is not None and getattr(mate, "pack", "") == self.pack and getattr(s, "mesh_id", ""):
                    ids.add(str(s.mesh_id))
            self._mate_ids = frozenset(ids)
        return self._mate_ids

    def subscribed_event_types(self) -> frozenset[str] | None:
        return frozenset({EVENT_COMBAT_HIT, EVENT_COMBAT_DEATH}) if self.pack else frozenset()

    def on_event(self, event: Any) -> None:
        """In a pack, a ``combat_hit`` naming this entity, or a ``combat_death`` naming a packmate (a killing blow: the
        beaten one hears nothing): its attacker is taken up at the next update. Not while hidden, beaten or frozen."""
        payload = getattr(event, "payload", None)
        own_id = str(getattr(self.entity, "mesh_id", "") or "")
        if not self.pack or not isinstance(payload, dict) or not alive(self.entity) or getattr(self.entity, "frozen", False):
            return
        kind, target_id = getattr(event, "type", None), str(payload.get("target_id") or "")
        if kind == EVENT_COMBAT_HIT and own_id and target_id == own_id:
            self._hit_by, self._hit_mate = str(payload.get("attacker") or ""), ""
        elif (kind == EVENT_COMBAT_DEATH and target_id and target_id in (self._mate_ids or ())
              and self._hit_by is None):  # (its own hit, pending, comes first: that provokes it)
            self._hit_by, self._hit_mate = str(payload.get("attacker") or ""), target_id

    def explain(self) -> dict[str, Any]:
        me, run, now = centre_m(self.entity), self.run, self.target
        target = now if now is not None else nearest_tagged(self.window, self.entity, self.target_tag)
        return {"doing": self._doing(target), "target": target, "engaged": now is not None,
                "target_m": None if target is None else away_m(self.entity, target),
                "sees_target": target is not None and not self._why_not(target),
                "attack": None if run is None else {
                    "pattern": run.pattern.name, "phase": run.phase, "damage": run.pattern.damage, "aim_locked": run.locked,
                    "target_in_area": target is not None and run.hits(centre_m(target), pad_m(target))},
                "blows_start_within_m": {p.name: p.start_range for p in self.patterns}, "notices_within_m": self.aggro_range,
                "rests_s": self.resting.remaining / TICK_HZ, "last_blow": self._last_blow,
                "cooldowns_s": {name: c.remaining / TICK_HZ for name, c in self.cooldowns.items()},
                "route": self._round.route or self._way.route, "home_m": round(math.dist(me, self.home), 2), "leash_m": self.leash_range}

    def _doing(self, target: Any | None) -> str:
        """In words, the first that holds, in the order ``update``, ``step`` and ``_walk`` decide."""
        run, who, way, me = self.run, called(target), self._round, centre_m(self.entity)
        if not alive(self.entity) or why_blocked(self.window):
            return f"waits: {why_blocked(self.window)}" if alive(self.entity) else "does nothing: it is hidden or beaten"
        if run is not None:
            left = ((run.pattern.windup if run.phase == "windup" else run.pattern.length - 1) - run.tick) / TICK_HZ
            return f"winds up {run.pattern.name}: lands in {left:g} s" if run.phase == "windup" else f"recovers from {run.pattern.name}: {left:g} s more"
        if not self.hostile():
            return (f"isn't hostile: the flag {self.require_flag} isn't set and nothing has hurt it"
                    + (f"; it begins no blow, but hasn't let go of {who}" if self.target is not None else self._homewards(me)))
        if self.target is None:
            return self._why_no_target(target) + self._homewards(me)
        if self._why_not(self.target):
            return f"has lost {who} ({self._why_not(self.target)}): goes on a moment without a blow, then lets go"
        aside = f"steps round {who}, out of a mate's way" if self._stepping else ""
        if not self.resting.ready:
            return self._rests() + (f"; {aside}" if aside else "")
        near = [self.cooldowns[p.name].remaining / TICK_HZ for p in self.patterns
                if in_reach(me, centre_m(self.target), p.start_range, pad_m(self.target))]
        if math.dist(me, centre_m(self.target)) <= self._stop_m():  # (as near as it walks: every pattern reaches)
            return f"in reach of {who}: the next blow begins in {min(near):g} s" + (f"; {aside}" if aside else "") if near else "has no attack pattern"
        if not self._within_leash(me):
            return f"stands outside its own leash: it doesn't walk to {who} from there"
        if way.search is not None or way.standing is not None or way.route or way.held >= BLOCKED_S:
            return f"was held up on its way to {who}: " + (
                "goes round" if way.route else aside if aside else "stands while a way round is looked for" if way.search is not None else
                "stands, no way round found; tries again soon" if way.standing is not None else "stands, and doesn't go round")
        return (f"{'can not walk (speed 0)' if self.speed <= 0 else 'walks'} to {who}: "
                + (f"from here the next blow begins in {min(near):g} s" + (", nearer maybe sooner" if len(near) < len(self.patterns) else "")
                   if near else "too far for a blow" if self.patterns else "it has no attack pattern"))

    def _rests(self) -> str:
        stun = ", set from outside its own attacks (a stun)" if self.resting.remaining > self._own_rest else ""
        return f"rests {self.resting.remaining / TICK_HZ:g} s{stun}"

    def _homewards(self, me: tuple[float, float]) -> str:  # (no target, away from home: what ``_walk`` and ``_home_step`` do)
        return ("" if math.dist(me, self.home) <= 0.1 else f"; {self._rests()}, then goes home" if not self.resting.ready else
                "; no way home found: stands" if self._way.standing is not None else
                "; stands while its way home is looked for" if self._way.search is not None else
                "; away from home, and can not walk (speed 0)" if self.speed <= 0 else "; on its way home")

    def _why_no_target(self, target: Any | None) -> str:
        if target is None:
            return f"nobody tagged '{self.target_tag}' is in the room"
        why = ("too far to be noticed" if alive(target) and math.dist(centre_m(self.entity), centre_m(target)) > self.aggro_range else
               "outside its leash" if alive(target) and not self._within_leash(centre_m(target)) else
               self._why_not(target))
        return f"doesn't engage {called(target)}: {why}" if why else f"is about to engage {called(target)}"

    # ------------------------------------------------------------------ per frame
    def blocked(self) -> bool:
        """Paused, game over, a conversation showing or input locked (a cutscene): it waits (as the player's AutoAttack does)."""
        return play_blocked(self.window)

    def update(self, dt: float) -> None:
        if not alive(self.entity):  # hidden or beaten: an attack under way is dropped, nothing left on the ground
            self.body.mesh_telegraph = None
            self.run = None
            self._lunge = None
            self._hit_by, self._hit_mate = None, ""  # (a hit from before it was hidden isn't taken up when shown)
            return
        if self.pack:
            self._read_mates()
        if self.blocked():
            self.body.mesh_velocity_x = self.body.mesh_velocity_y = 0.0
            return
        hp = self._health_hp()
        if hp is not None and self._hp is not None and hp < self._hp:
            self.provoked = True
            self._emit("enemy_hurt", amount=self._hp - hp)
            if self.run is None:
                self._play(self.hurt_clip, ticks(0.25))
        self._hp = hp
        if self._hit_by is not None:  # (pack only) it or a beaten packmate was hurt by a target: the pack engages it
            hitter, dead = self._attacker_named(self._hit_by), self._hit_mate
            self._hit_by, self._hit_mate = None, ""
            if hitter is not None and self.target is None:  # (engaged already: its pack was alerted then)
                if not dead:  # hurt itself: provoked; a packmate's death provokes it only if it joins
                    self.provoked = True
                self.join(hitter)
                self._alert_pack(hitter, settles=dead)
        self._acc = min(self._acc + max(0.0, dt), MAX_TICKS_PER_FRAME / TICK_HZ)
        while self._acc >= 1.0 / TICK_HZ:
            self._acc -= 1.0 / TICK_HZ
            self.step()
        if self._lunge is not None:
            self._lunge_frame()
        self._walk(dt)

    def put_down(self, dx: float, dy: float) -> None:
        """An HD-2D room put it on a floor, (dx, dy) px from where it couldn't stand (engine.hd2d.runtime): if that was its
        home, its home is here now."""
        self._way.clear()  # (what it knew of the walk was from the air)
        me = centre_m(self.entity)
        if math.dist((me[0] - dx / PX, me[1] - dy / PX), self.home) < 0.1:
            self.home, self._home_z_of = me, None  # (even straight down: x and y the same, the level is not)
            self._home_level()

    def _home_level(self) -> None:
        """A home set from outside (the room, or a script, which may do it while the enemy stands at it) is on the level the
        enemy is on now."""
        if self._home_z_of != self.home:
            self._home_z, self._home_z_of = elevation_of(self.entity), self.home

    def _stop_m(self) -> float:  # (how near its target it walks)
        return min((p.start_range for p in self.patterns), default=1.0) * 0.8 + pad_m(self.target)

    def _walk(self, dt: float) -> None:
        """Between attacks: towards the engaged target until a pattern reaches it, or home when there is none."""
        vx = vy = 0.0
        self._home_level()
        if self.target is not None and self._way.home is not None:
            self._way.clear()  # (a new chase: nothing of the last walk home may spoil the next)
        if self.target is not self._round_for or self.run is not None or not self.resting.ready:
            self._round.clear()  # (another target, an attack, a rest: a way round was for the chase as it was)
            self._round_for = self.target
        if self.run is None and self.resting.ready:
            me = centre_m(self.entity)
            goal, short = None, 0.0
            if self.target is not None:
                there = centre_m(self.target)
                stop = self._stop_m()
                if math.hypot(there[0] - me[0], there[1] - me[1]) > stop:
                    goal, short = there, stop  # (it stops ``stop`` short of the target, not on top of it)
            elif math.hypot(self.home[0] - me[0], self.home[1] - me[1]) > 0.1:
                vx, vy = self._home_step(me, dt)
            else:
                self._way.clear()  # (it is home: the next walk home starts afresh)
            if goal is not None:
                aim, cut = self._round_aim(me, goal, short, dt)  # (the target, or the next point of the way round it)
                d = math.hypot(aim[0] - me[0], aim[1] - me[1]) if aim is not None else 0.0
                step = min(d - cut, self.speed / PX * dt)
                nx, ny = (me[0] + (aim[0] - me[0]) / d * step, me[1] + (aim[1] - me[1]) / d * step) if aim is not None and d else me
                if aim is not None and d and self._within_leash((nx, ny)):
                    vx, vy = (aim[0] - me[0]) / d * self.speed, (aim[1] - me[1]) / d * self.speed
                    # the step the leash check passed, capped at the goal: a long frame never carries it past
                    # its leash or beyond home
                    before = (self.entity.center_x, self.entity.center_y)
                    self._move((nx - me[0]) * PX, (ny - me[1]) * PX)
                    moved = math.hypot(self.entity.center_x - before[0], self.entity.center_y - before[1])
                    if self._unseen and moved < HELD_BY * step * PX:
                        vx = vy = 0.0  # (held against a pillar while it looks for them: no walk picture on the spot)
                    if self._round_held(moved, step * PX, goal, short, dt):
                        vx = vy = 0.0  # (held: it stands facing them, or its way round is looked for)
        if not (vx or vy) and self.run is None and self.target is not None:
            self.body.mesh_velocity_x, self.body.mesh_velocity_y = self._apart(dt)  # (it keeps facing its target)
            return
        self.body.mesh_velocity_x, self.body.mesh_velocity_y = vx, vy
        if vx or vy:
            self.facing = cardinal(vx, vy)

    def _face_target(self) -> None:
        me, there = centre_m(self.entity), centre_m(self.target) if self.target is not None else (0.0, 0.0)
        if self.target is not None:
            self._face(cardinal(there[0] - me[0], there[1] - me[1]))

    def _plan_home(self, here: tuple[float, float]) -> Search | None:
        """Ask the room for the way home from ``here``, round the room's solid things too (not itself)."""
        solids = getattr(self.window.scene_controller, "solid_sprites", None)
        return plan(self, self.window, here, elevation_of(self.entity), self.home, self._home_z, solids=solids, skip=(self.entity,))

    def _plan_round(self, me: tuple[float, float], goal: tuple[float, float], stop: float) -> Search | None:
        """Ask the room for a way to within ``stop`` of ``goal`` (the target), round what is in the way: the room's own solid things too
        (the target and itself, and anyone who walks, are not in it), and inside its leash."""
        way = self._round
        way.made, way.age = goal, 0.0
        solids = getattr(self.window.scene_controller, "solid_sprites", None)
        return plan(self, self.window, me, elevation_of(self.entity), goal, elevation_of(self.target), tol=max(stop, NAV_CELL),
                    around=self.home, solids=solids, skip=(self.entity,), shut=way.shut)

    def _round_aim(self, me: tuple[float, float], goal: tuple[float, float], stop: float,
                   dt: float) -> tuple[tuple[float, float] | None, float]:
        """Where a chaser walks this frame and how short of it it stops: the target itself, or (after it was held up) the next point of
        a way round; None: it stands, facing the target (its way is being looked for, or there is none and it waits)."""
        way = self._round
        way.age += dt
        if way.search is not None:
            state = poll(self.window, way.search, dt, None)
            if state == "found":
                way.route, way.search, way.held, way.age = way.search.route, None, 0.0, 0.0
            elif state == "stale":  # (the room changed under it: ask again)
                way.search = self._plan_round(me, goal, stop)
            elif state != "searching":  # none, or cancelled: no way
                way.search, way.route, way.standing, way.made = None, [], 0.0, goal
        if way.standing is not None:  # (no way: it stands facing them, and tries again after a while or when they have moved)
            way.standing += dt
            if way.standing < ROUND_IDLE_S and way.made is not None and math.dist(goal, way.made) < ROUND_MOVED:
                self._face_target()
                return None, 0.0
            way.standing, way.tries, way.shut = None, 0, ()
        while way.route and math.hypot(way.route[0][0] - me[0], way.route[0][1] - me[1]) <= REACHED:
            way.route, way.tries, way.shut = way.route[1:], 0, ()
        if way.search is not None and not way.route:
            self._face_target()
            return None, 0.0  # (it stands while its way is looked for)
        if (way.route and way.search is None and not self._unseen and way.age >= ROUND_REPLAN_S and way.made is not None
                and math.dist(goal, way.made) > ROUND_MOVED):
            way.search = self._plan_round(me, goal, stop)  # (they have moved: a new way is asked for, this one followed meanwhile)
        return (way.route[0], 0.0) if way.route else (goal, stop)

    def _round_held(self, moved: float, step: float, goal: tuple[float, float], stop: float, dt: float) -> bool:
        """After a step: whether the chaser has been held up (it moved under HELD_BY of what it asked, or under a quarter on a way
        round) for BLOCKED_S. Then it stands facing the target; ``goes_round``, it asks the room for a way round (a few times in a
        row, then it waits)."""
        way = self._round
        if step <= 0 or moved >= 0.25 * step:
            way.held = 0.0
            return False
        way.held += dt
        if way.held < BLOCKED_S:
            return False
        self._face_target()
        if not self.goes_round or way.search is not None:
            return True
        way.held = 0.0
        way.tries += 1
        way.shut = (*way.shut, *way.route[:1])
        way.route = []
        me = centre_m(self.entity)
        way.search = self._plan_round(me, goal, stop) if way.tries <= TRIES else None
        if way.search is None:
            way.standing, way.made = 0.0, goal
        return True

    def _apart(self, dt: float) -> tuple[float, float]:
        """``_step_round`` and, during and after a step, facing the target (the picture follows the step otherwise)."""
        stepping = self._stepping
        velocity = self._step_round(dt, stepping)
        self._stepping = velocity != (0.0, 0.0)
        if (stepping or self._stepping) and self.target is not None:
            me, there = centre_m(self.entity), centre_m(self.target)
            self._face(cardinal(there[0] - me[0], there[1] - me[1]))
        return velocity

    def _step_round(self, dt: float, stepping: bool) -> tuple[float, float]:
        """Between attacks (in the rest after its own blow, not one set from outside: a stun), in reach of its target: if a
        settled mate with a lower id covers over half of its body (once stepping, over a fifth: no twitch), step round the
        target (same distance) away from it, always the same way for this target, while its own attack would still hit from
        there and it still sees the target. A wall, a ledge, its leash, no hit or sight from there or nothing covering it: it
        stands, and the speed it really moved is returned (px/s). Nobody waits: with no room they overlap as before."""
        target, pattern = self.target, min(self.patterns, key=lambda p: p.start_range, default=None)
        if target is None or pattern is None or self.resting.remaining > self._own_rest:
            return 0.0, 0.0
        me, there, pad = centre_m(self.entity), centre_m(target), pad_m(target)
        r = math.hypot(me[0] - there[0], me[1] - there[1])
        if r < 1e-6 or not in_reach(me, there, pattern.start_range, pad):
            return 0.0, 0.0
        if not stepping and self._scanned == self.tick_count:  # (looking round is once a tick, a step is every frame)
            return 0.0, 0.0
        self._scanned = self.tick_count
        mine, mate, near = entity_aabb(self.entity), None, (pattern.start_range + pad) * 2 * PX + 64.0
        for s in getattr(self.window.scene_controller, "all_sprites", None) or ():
            if (abs(s.center_x - self.entity.center_x) > near or abs(s.center_y - self.entity.center_y) > near
                    or s is self.entity or s is target or getattr(s, "mesh_tag", None) != getattr(self.entity, "mesh_tag", None)
                    or str(getattr(s, "mesh_id", "")) >= str(getattr(self.entity, "mesh_id", "")) or not alive(s)
                    or not self._same_level(s)):
                continue
            other, c = entity_aabb(s), centre_m(s)
            share = (max(0.0, (mine.w + other.w) / 2 - abs(mine.x - other.x)) * max(0.0, (mine.h + other.h) / 2 - abs(mine.y - other.y))
                     / min(mine.w * mine.h, other.w * other.h))
            if share > (0.2 if stepping else 0.5) and math.hypot(c[0] - there[0], c[1] - there[1]) <= pattern.start_range + pad:
                mate = c
                break
        if mate is None:
            return 0.0, 0.0
        if self._side[0] is not target:  # (once per target: it never turns back)
            cross = (me[0] - there[0]) * (mate[1] - there[1]) - (me[1] - there[1]) * (mate[0] - there[0])
            self._side = (target, -1 if cross > 0 else 1)
        turn = self._side[1] * self.speed / PX * dt / r
        sx, sy = me[0] - there[0], me[1] - there[1]
        new = (there[0] + sx * math.cos(turn) - sy * math.sin(turn), there[1] + sx * math.sin(turn) + sy * math.cos(turn))
        if not (self._within_leash(new) and pattern.area.contains(new, FACING_VECTORS[cardinal(there[0] - new[0], there[1] - new[1])], there, pad)):
            return 0.0, 0.0
        x, y = self.entity.center_x, self.entity.center_y
        self._move((new[0] - me[0]) * PX, (new[1] - me[1]) * PX)
        done = centre_m(self.entity)
        if math.hypot(done[0] - new[0], done[1] - new[1]) > 0.02 or not self._valid(target):  # (stopped short by a wall or a ledge, or out of sight: back, as
            self._move((me[0] - done[0]) * PX, (me[1] - done[1]) * PX)  # a half step is off the circle and walks it inwards)
            self.entity.center_x, self.entity.center_y = x, y  # (exactly: a 2D mover pushes a body out of a wall, the way back may throw it)
            return 0.0, 0.0
        return (done[0] - me[0]) / dt * PX, (done[1] - me[1]) / dt * PX

    def _home_step(self, me: tuple[float, float], dt: float) -> tuple[float, float]:
        """One frame of the walk home with no target: straight; held up for BLOCKED_S, by a route the room shares a search
        for (it stands while that is looked for, and the search is spread over frames); no way, it stands STAND_S and its
        home is where it stands. Returns its velocity (``speed`` units)."""
        way = self._way
        waiting = awaits_floor(self.entity)  # (set down where it can't stand: the room has yet to put it on a floor)
        if way.home != self.home:  # (a new home, set from outside too: the real game's own workaround sets ``attack.home``)
            way.start(self.home)
        if way.standing is not None:
            way.standing += 0.0 if waiting else dt  # (no clock runs while it hangs: its spot in the air is no home)
            if way.standing >= STAND_S:
                self.home = me
                self._home_z, self._home_z_of = elevation_of(self.entity), me
                way.start(me)
            return 0.0, 0.0
        if way.search is not None:
            state = poll(self.window, way.search, dt)
            if state == "found":
                way.route, way.search = way.search.route, None
            elif state == "stale":  # (the room changed under it: ask again)
                way.search = self._plan_home(me)
                return 0.0, 0.0
            elif state != "searching":  # none, or cancelled: no way home
                way.search, way.standing = None, 0.0
                return 0.0, 0.0
            else:
                return 0.0, 0.0  # (it stands while its way is looked for: no steps, no running on the spot)
        goal = way.route[0] if way.route else self.home
        d = math.hypot(goal[0] - me[0], goal[1] - me[1])
        step = min(d, self.speed / PX * dt)
        if d < 1e-9:
            way.route = way.route[1:]
            return 0.0, 0.0
        nx, ny = me[0] + (goal[0] - me[0]) / d * step, me[1] + (goal[1] - me[1]) / d * step  # (as it always was, to the bit)
        self._move((nx - me[0]) * PX, (ny - me[1]) * PX)
        now = centre_m(self.entity)
        if way.route and math.hypot(goal[0] - now[0], goal[1] - now[1]) <= REACHED:
            way.route, way.tries = way.route[1:], 0  # (on: the failures were not in a row)
        if step > 0 and math.hypot(now[0] - me[0], now[1] - me[1]) < 0.25 * step and not waiting:  # (hanging: not "blocked")
            way.held += dt
            if way.held >= BLOCKED_S:
                way.held = 0.0
                way.tries += 1
                way.route = []
                way.search = self._plan_home(now) if way.tries <= TRIES else None
                if way.search is None:
                    way.standing = 0.0  # (no way: it stands, and its home is here after a while)
                return 0.0, 0.0
        else:
            way.held = 0.0
        return (goal[0] - me[0]) / d * self.speed, (goal[1] - me[1]) / d * self.speed

    def _move(self, dx: float, dy: float) -> None:
        controller = self.window.scene_controller
        solids = getattr(controller, "solid_sprites", None)
        world = getattr(self.window, "hd2d_world", None)
        if isinstance(world, World):
            world.move(self.entity, (dx, dy), solids)
        elif controller is not None and callable(getattr(controller, "move_entity_with_collision", None)):
            controller.move_entity_with_collision(self.entity, dx, dy)

    # ------------------------------------------------------------------ the fixed tick
    def step(self) -> None:
        self.tick_count += 1
        for cd in self.cooldowns.values():
            cd.tick()
        self.resting.tick()
        self._own_rest = max(0, self._own_rest - 1)
        if self._flash > 0:
            self._flash -= 1
            if self._flash == 0:  # the landed flash is over (a windup under way draws its own again this tick)
                self.body.mesh_telegraph = None
        if self.run is not None:
            self._advance()
            return
        if not self.hostile():
            return
        if self.target is not None and not (self._valid(self.target) and self._within_leash(centre_m(self.target))):
            on_a_way = self._round.route or self._round.search is not None  # (a way round: not let go for lost sight alone)
            if alive(self.target) and self._within_leash(centre_m(self.target)) and (self._unseen < ticks(REMEMBER_S) or on_a_way):
                self._unseen += 1  # (only its sight is lost: it goes on after them, beginning no blow)
                return
            self._emit("enemy_disengaged")
            self.target = None
        elif self.target is not None:
            self._unseen = 0
        if self.target is None:
            self._unseen = 0
            self.target = self._find_target()
            if self.target is not None:
                self._emit("enemy_engaged")
                self._alert_pack(self.target)
        if self.target is None or not self.resting.ready:
            return
        me, there = centre_m(self.entity), centre_m(self.target)
        for p in self.patterns:
            if self.cooldowns[p.name].ready and in_reach(me, there, p.start_range, pad_m(self.target)):
                self._face(cardinal(there[0] - me[0], there[1] - me[1]))
                self.run = AttackRun(p, origin=me, facing=FACING_VECTORS[self.facing])
                self._advance()
                return

    def _aim(self) -> tuple[float, float]:
        """Towards the target, snapped 4-way (what the clips show)."""
        if self.target is None or not alive(self.target):
            return FACING_VECTORS[self.facing]
        me, there = centre_m(self.entity), centre_m(self.target)
        return FACING_VECTORS[cardinal(there[0] - me[0], there[1] - me[1])]

    def _advance(self) -> None:
        run = self.run
        assert run is not None
        p = run.pattern
        events = run.step(centre_m(self.entity), self._aim())
        new_facing = cardinal(*run.facing)
        if new_facing != self.facing:
            self._face(new_facing)
            if run.phase == "windup":
                self._play(p.clip("windup"), p.windup - run.tick)
        if "windup" in events:
            self._play(p.clip("windup"), p.windup)
            self._emit("enemy_attack_windup", pattern=p.name)
        if "commit" in events:
            if p.travel is not None and p.travel.when == "before":
                self._lunge = _Lunge(run)
            self._emit("enemy_attack_commit", pattern=p.name)
        if self._lunge is not None and p.travel is not None and p.travel.clip and (p.travel.when == "before" or self._after_clip):
            first, n = self._lunge_span(run)
            if p.travel.when == "before" and run.tick + 1 == first:
                self._play(p.travel.clip, n)  # (the travel's picture from the first frame it moves: the windup's until then)
            elif p.travel.when == "after" and run.tick + 1 == first + n and first + n > p.windup + p.active + 1:
                self._play(p.clip("recovery"), p.length - run.tick - 1)  # (the travel is over: the recovery's picture, late)
        if p.telegraph and run.phase == "windup":
            self._telegraph(run, landed=False)
        if "impact" in events:
            if self._lunge is not None:
                self._lunge_to(1.0)  # (the body is where the blow lands, whatever the frames did)
                self._lunge = None
            self._play(p.clip("active"), p.active)
            hits = self._impact(run)
            if p.telegraph:
                self._telegraph(run, landed=True)
                self._flash = IMPACT_FLASH_TICKS
            self._emit("enemy_attack_impact", pattern=p.name, hits=hits, x=self.entity.center_x,
                       y=getattr(self.entity, "bottom", self.entity.center_y),
                       elevation=(getattr(self.entity, "mesh_entity_data", None) or {}).get("elevation", 0.0),
                       facing=self.facing)
            if p.travel is not None and p.travel.when == "after":
                self._lunge = _Lunge(run)  # (the blow has landed: the body goes on, from now until the attack ends)
                self._after_clip = self._play(p.travel.clip, self._lunge_span(run)[1])
        if "recovery" in events:
            if not self._travel_clip_running(run):
                self._play(p.clip("recovery"), p.recovery)
            self._emit("enemy_attack_recovery", pattern=p.name)
        if "done" in events:
            if self._lunge is not None:
                self._lunge_to(1.0)  # (the charge ends with the attack, wherever the frames left it)
                self._lunge = None
            self.run = None
            self.cooldowns[p.name].start(p.cooldown)
            self.resting.start(self.rest)
            self._own_rest = self.resting.remaining
            if self._flash == 0:
                self.body.mesh_telegraph = None
            self._emit("enemy_attack_done", pattern=p.name)

    # ------------------------------------------------------------------ travel
    def _lunge_span(self, run: AttackRun) -> tuple[int, int]:
        """(first elapsed tick, ticks) the travel is spread over: before the blow the last ``over`` ticks of the locked
        part of the windup; after it the first ``over`` ticks from the blow on (the rest of the attack: all of it when
        ``over`` is 0)."""
        p, travel = run.pattern, run.pattern.travel
        assert travel is not None
        if travel.when == "after":
            rest = p.length - (p.windup + 1)
            return p.windup + 1, min(travel.over or rest, rest)
        n = min(travel.over or p.lock, p.lock)
        return p.windup - n + 1, n

    def _travel_clip_running(self, run: AttackRun) -> bool:
        """Whether a travel clip after the blow still has the body (the recovery's clip waits for it to end)."""
        travel = run.pattern.travel
        if self._lunge is None or travel is None or not self._after_clip or travel.when != "after":
            return False
        first, n = self._lunge_span(run)
        return run.tick + 1 < first + n

    def _lunge_frame(self) -> None:
        """Each frame of a travelling attack: the share of its distance the fixed-tick time (and the frame's remainder)
        has reached, so the path is the same at any frame rate."""
        lunge, run = self._lunge, self.run
        if lunge is None or run is None or run is not lunge.run:
            self._lunge = None
            return
        first, n = self._lunge_span(run)
        if run.pattern.travel is not None and run.pattern.travel.when == "before" and run.tick >= run.pattern.windup:
            self._lunge = None
            return
        elapsed = run.tick + 1 + self._acc * TICK_HZ
        self._lunge_to(min(1.0, max(0.0, (elapsed - first) / n)))

    def _lunge_to(self, share: float) -> None:
        """Carry the body to ``share`` of its travel, as far as the room, its leash and the targets' bodies allow."""
        lunge = self._lunge
        assert lunge is not None and lunge.run.pattern.travel is not None
        travel = lunge.run.pattern.travel
        want = travel.distance * share - lunge.done
        if lunge.stopped or want <= 1e-9:
            return
        if self.target is None or not alive(self.target) or not self._within_leash(centre_m(self.target)) \
                or not self._same_level(self.target):
            lunge.stopped = True  # (its target left: it goes no further)
            return
        facing, here = lunge.run.facing, centre_m(self.entity)
        short = travel.short
        solids = getattr(self.window.scene_controller, "solid_sprites", None) or ()
        if self.entity in solids and short < 0.001:
            short = 0.001  # (a solid body never overlaps the player, or touches edge to edge: the room's mover would push them into a wall)
            if travel.short < 0 and not self._warned_short:
                self._warned_short = True
                _LOG.warning("PatternAttacker '%s': travel short below 0 counts as 0 for a solid attacker",
                          getattr(self.entity, "mesh_name", ""))
        room, solid_body = self._room_ahead(here, facing, short, solids)
        room = min(room, want)
        if room < want - 1e-9:
            lunge.stopped = True  # (its leash, or a body in the way)
        if room > 1e-9:
            self._move(facing[0] * room * PX, facing[1] * room * PX)
            now = centre_m(self.entity)
            moved = (now[0] - here[0]) * facing[0] + (now[1] - here[1]) * facing[1]
            lunge.done += max(0.0, moved)
            if moved < room - BLOCKED_BY:
                lunge.stopped = True  # (a wall, solid, ledge or water in the way)
                if solid_body:
                    return  # (a solid target body in its path: that is what holds it, no wall to tell of)
                self._emit("enemy_attack_blocked", pattern=lunge.run.pattern.name, travelled=lunge.done,
                           distance=travel.distance)

    def _room_ahead(self, here: tuple[float, float], facing: tuple[float, float], short: float, solids: Any = ()) -> tuple[float, bool]:
        """How far (m) along ``facing`` from ``here`` the body may go: not out of its leash, and not into any
        ``target_tag`` body on its level (the two boxes' edges and ``short`` m kept clear along the facing; a body that
        is beside its path is passed)."""
        b = (here[0] - self.home[0]) * facing[0] + (here[1] - self.home[1]) * facing[1]
        c = (here[0] - self.home[0]) ** 2 + (here[1] - self.home[1]) ** 2 - self.leash_range ** 2
        room = 0.0 if c > 0 else -b + math.sqrt(max(0.0, b * b - c))
        bodies: float | None = None  # (how far the nearest target body lets it go)
        solid_body = False  # (a target body in its path is a solid one)
        mine = entity_aabb(self.entity)
        wide = abs(facing[0]) > abs(facing[1])  # (4-way: left or right; else up or down)
        for s in getattr(self.window.scene_controller, "all_sprites", None) or ():
            if s is self.entity or getattr(s, "mesh_tag", None) != self.target_tag or not alive(s) or not self._same_level(s):
                continue
            theirs, there = entity_aabb(s), centre_m(s)
            along = ((mine.w + theirs.w) if wide else (mine.h + theirs.h)) / PX / 2
            across = ((mine.h + theirs.h) if wide else (mine.w + theirs.w)) / PX / 2
            ahead = (there[0] - here[0]) * facing[0] + (there[1] - here[1]) * facing[1]
            beside = abs(-(there[0] - here[0]) * facing[1] + (there[1] - here[1]) * facing[0])
            if ahead > 0 and beside < across:
                bodies = min(bodies if bodies is not None else math.inf, max(0.0, ahead - along - short))
                solid_body = solid_body or s in solids
        return max(0.0, room if bodies is None else min(room, bodies)), solid_body

    def _impact(self, run: AttackRun) -> list[str]:
        controller = self.window.scene_controller
        world = getattr(self.window, "hd2d_world", None)
        hits = []
        missed, nothing = list[dict[str, str]](), list[dict[str, str]]()
        for s in list(getattr(controller, "all_sprites", None) or ()):
            if s is self.entity or getattr(s, "mesh_tag", None) != self.target_tag or not alive(s):
                continue
            inside = run.hits(centre_m(s), pad_m(s))
            if not inside or not same_level(world, self.entity, s) or not line_clear(self.window, self.entity, s):
                if len(missed) < 5:  # (the last: behind a wall in the area, sheltered)
                    missed.append({**named(s), "why": self._why_not(s) if inside else
                                   f"outside its area, {away_m(self.entity, s):g} m away"})
                continue
            health = behaviour_named(s, "Health")
            before, noted = getattr(health, "hp", None), last_noted(health)
            if health is not None:
                health.apply_damage(run.pattern.damage, source_entity=str(getattr(self.entity, "mesh_name", "") or ""),
                                    source_behaviour="PatternAttacker", attack_tags=(run.pattern.name,))
            if len(nothing) < 5 and (why := no_damage(health, before, noted)):
                nothing.append({**named(s), "why": why})
            hits.append(str(getattr(s, "mesh_name", "") or ""))
        self._last_blow = {"at_s": game_clock(self.window), "pattern": run.pattern.name, "hit": hits[:5], "no_damage": nothing, "missed": missed}
        return hits

    def _telegraph(self, run: AttackRun, *, landed: bool) -> None:
        a = run.pattern.area
        self.body.mesh_telegraph = {"shape": a.shape, "x": run.origin[0], "y": run.origin[1], "fx": run.facing[0],
                                      "fy": run.facing[1], "reach": a.reach, "radius": a.radius,
                                      "z": elevation_of(self.entity), "progress": run.progress,
                                      "locked": run.locked, "landed": landed}

    def _emit(self, event: str, **extra: Any) -> None:
        payload = {"attacker": str(getattr(self.entity, "mesh_name", "") or ""),
                   "target": str(getattr(self.target, "mesh_name", "") or "") if self.target is not None else "",
                   **extra}
        emit_gameplay_event(self.window, event, payload, source_entity_id=str(getattr(self.entity, "mesh_id", "") or ""),
                            source_behaviour="PatternAttacker")
