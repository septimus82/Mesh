"""AutoAttack behaviour: the player's relaxed melee, a Heavy Strike and a held Guard (combat prototype C1).

- **Engage / cancel** (the ``attack`` action, Space): picks the nearest valid enemy, in front of the player first,
  within ``engage_range``; pressed again it cancels. Engaged, a swing lands every ``swing_interval`` while the target
  is valid and within ``reach``; nothing else switches or chases it. A target that dies, leaves ``leash_range``, goes
  out of sight or off the player's level ends the engagement (no automatic switch to another).
- **Approach step**: when a swing is due, the player is standing still and the target is just out of reach (no more
  than ``approach_step`` away), the player takes that one step, through the room's collision (HD-2D floors and walls
  too). Never more: no pursuit.
- **Follow** (``follow`` on: targeting as in an online RPG, instead of the approach step): engaging a target (a game's
  mouse click through ``engage``, or ``attack``) walks the player to it, through PlayerController (its speed, walk
  clips, collision), keeps it in reach while it moves, and faces it. Space never cancels; it goes back to the target.
  Walking by the keys ends the following and starts no ordinary swing while held (a Heavy Strike in reach still
  lands): the target stays, and swings go on if the player stops in reach. A Heavy Strike out of reach walks in
  first. A target that can't be reached (``FOLLOW_STUCK_S`` of walking without moving) is let go; one out of sight for a moment (``FOLLOW_LOST_S``) isn't.
- **Heavy Strike** (``heavy_key``, F): a stronger swing at the engaged target (or the nearest valid one), on its own
  ``heavy_cooldown``. Ordinary swings carry on after it.
- **Guard** (``guard_key`` held, Left Shift): incoming damage is cut by ``guard_share`` (engine.combat_model,
  TargetState.guard: never all of it) while held; no swings land meanwhile, and they resume when it is let go. Raising it
  (even for a moment: the press is kept for the next combat tick, which decides) drops an ordinary swing still winding
  up (``auto_attack_miss`` with the reason "guard"; its interval runs on), so none lands late when it is let go.

Rules and timing come from engine.combat_phases, stepped at its fixed TICK_HZ: a swing's impact is ``swing_windup``
after it starts, and it lands only if the target is still valid and in reach then. Damage goes through the target's
Health (engine.combat_model.resolve_attack). Events (for a game's effects and tests): ``auto_attack_engaged``,
``auto_attack_cancelled`` (with a ``reason``), ``auto_attack_swing``, ``auto_attack_hit``, ``auto_attack_miss``,
``guard_started``, ``guard_ended``.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import engine.optional_arcade as optional_arcade
from engine.combat_phases import TICK_HZ, Cooldown, approach_step, cardinal, in_front, in_reach, segment_hits_box, ticks, unit
from engine.event_emit import emit_gameplay_event
from engine.hd2d.world import World, elevation_of, same_level
from engine.physics_model import entity_aabb

from .base import Behaviour, ParamDef
from .registry import register_behaviour
from .utils import game_clock, play_blocked, why_blocked

if TYPE_CHECKING:
    from arcade import Sprite

    from engine.behaviour_window import BehaviourWindow

PX = 32.0  # px per metre (engine.hd2d.world.PIXELS_PER_METRE)
MAX_TICKS_PER_FRAME = 5  # a long frame catches up this many ticks at most (a stall never fires a burst of swings)
FOLLOW_STOP = 0.85  # following stops at this share of the reach (a small shuffle away needs no step)
FOLLOW_BEHIND = 1.0  # m: following, a target not in front counts as this much further away
FOLLOW_STUCK_S = 1.0  # walking this long without moving: the target is let go
FOLLOW_LOST_S = 0.5  # following: out of sight or off the player's level this long (a villager crossing) is let go
FRONT_HALF_ANGLE = 75.0  # degrees either side of the facing that count as "in front" when picking a target

_FIELDS = [
    ("target_tag", "string", "enemy", "Tag of the entities it fights"),
    ("reach", "float", 48.0, "Melee reach (px, centre to centre, plus half the target's width)"),
    ("engage_range", "float", 112.0, "How far away a target can be engaged (px)"),
    ("leash_range", "float", 192.0, "An engaged target further than this (px) is let go"),
    ("approach_step", "float", 32.0, "The longest step taken towards a target just out of reach (px)"),
    ("follow", "bool", False, "Walk to the engaged target and keep up with it (instead of the approach step)"),
    ("swing_interval", "float", 1.0, "Seconds between ordinary swings"),
    ("swing_windup", "float", 0.15, "Seconds from a swing's start to its impact"),
    ("damage", "float", 10.0, "Damage of an ordinary swing"),
    ("heavy_damage", "float", 22.0, "Damage of a Heavy Strike"),
    ("heavy_cooldown", "float", 7.0, "Seconds between Heavy Strikes"),
    ("heavy_windup", "float", 0.2, "Seconds from a Heavy Strike's start to its impact"),
    ("heavy_key", "string", "F", "Key for Heavy Strike (an arcade.key name; empty: none)"),
    ("guard_key", "string", "LSHIFT", "Key held to Guard (an arcade.key name; empty: none)"),
    ("guard_share", "float", 0.65, "Share of incoming damage Guard turns aside (0..0.9)"),
]


def _key_code(name: str) -> int | None:
    if not name:
        return None
    return getattr(optional_arcade.arcade.key, str(name).upper(), None)


def skill_keys_of_the_game() -> dict[int, str]:
    """The keys of Heavy Strike and Guard as the game's prefabs and rooms set them ({key: skill}), wherever the player
    is and whether he has learned them yet: no other action may have them (Settings, Controls)."""
    from ..paths import get_content_roots, project_root  # noqa: PLC0415
    from ..prefabs import get_prefab_manager, with_prefab  # noqa: PLC0415

    # ponytail: every room's file is read (once a chosen key; 15 MB takes well under a second); an index if it ever tells
    prefabs = get_prefab_manager()
    prefabs.load()
    things: list[Any] = [{"prefab_id": prefab} for prefab in prefabs.prefabs]
    for root in {project_root().resolve(), *(root.resolve() for root in get_content_roots())}:
        for path in (*root.glob("scenes/**/*.json"), *root.glob("packs/*/scenes/**/*.json")):
            try:
                text = path.read_text(encoding="utf-8")
                room = json.loads(text) if '"AutoAttack"' in text else None
            except (OSError, ValueError):
                continue
            if isinstance(room, dict) and isinstance(room.get("entities"), list):
                things += room["entities"]
    from .utils import build_behaviour_config_map, prepare_behaviour_configs  # noqa: PLC0415

    keys: dict[int, str] = {}
    for raw in things:
        if not isinstance(raw, dict):
            continue
        if not isinstance(raw.get("variant_id", ""), str):  # (a variant that is no name: none, as for prefab_id)
            raw = {k: v for k, v in raw.items() if k != "variant_id"}
        thing = with_prefab(raw) if isinstance(raw.get("prefab_id"), str) else raw  # (a prefab_id that is no name: none)
        if not isinstance(thing, dict):
            continue
        listed = thing.get("behaviours")  # (as the engine reads the list: names or objects, nonsense skipped)
        entries = prepare_behaviour_configs(listed if isinstance(listed, list) else [])
        if not any(entry["type"] == "AutoAttack" for entry in entries):
            continue
        config = build_behaviour_config_map(thing, entries).get("AutoAttack")
        for name, usual, skill in (("heavy_key", "F", "Heavy Strike"), ("guard_key", "LSHIFT", "Guard")):
            key = _key_code(str((config if isinstance(config, dict) else {}).get(name, usual) or ""))
            if key is not None:
                keys[key] = skill
    return keys


def behaviour_named(sprite: Any, name: str) -> Any | None:
    """The behaviour of type ``name`` on ``sprite`` (matched by type name, as the engine's behaviour checks are)."""
    for behaviour in getattr(sprite, "mesh_behaviours_runtime", None) or ():
        if type(behaviour).__name__ == name:
            return behaviour
    return None


def alive(sprite: Any) -> bool:
    """In the room, shown, and not dead (a Health that hasn't died; without Health, alive)."""
    if not getattr(sprite, "sprite_lists", None) or not getattr(sprite, "visible", True):
        return False
    health = behaviour_named(sprite, "Health")
    return health is None or not (getattr(health, "_dead", False) or float(getattr(health, "hp", 1.0)) <= 0.0)


def centre_m(sprite: Any) -> tuple[float, float]:
    """The sprite's body centre in metres (its collider box: where World.move stands it)."""
    box = entity_aabb(sprite)
    return box.x / PX, box.y / PX


def pad_m(sprite: Any) -> float:
    """Half the sprite's body width (m): a target this much nearer counts as in reach."""
    return entity_aabb(sprite).w / PX / 2


def why_not(window: BehaviourWindow, me: Any, target: Any, within: float | None = None, level: Callable[[Any], bool] | None = None) -> str:
    """Why ``me`` can't fight ``target``, the first that holds ("": it can): gone, further than ``within`` m (plus half its
    width), on another level (``level``: the asker's own rule), or something between them. What AutoAttack and PatternAttacker
    decide by, and tell."""
    if target is None or not alive(target):
        return "gone (beaten, hidden or not in the room)"
    if within is not None and not in_reach(centre_m(me), centre_m(target), within, pad_m(target)):
        return "out of reach"
    if not (level(target) if level is not None else same_level(getattr(window, "hd2d_world", None), me, target)):
        return "on another level"
    return "" if line_clear(window, me, target) else "something is between them"


def away_m(a: Any, b: Any) -> float:
    (ax, ay), (bx, by) = centre_m(a), centre_m(b)
    return round(math.hypot(ax - bx, ay - by), 2)


def nearest_tagged(window: BehaviourWindow, me: Any, tag: str) -> Any | None:
    """The nearest ``tag`` object of the room, one that can be fought before one that can't (for ``explain``)."""
    found = [s for s in getattr(window.scene_controller, "all_sprites", None) or () if s is not me and getattr(s, "mesh_tag", None) == tag]
    return min(found, key=lambda s: (not alive(s), away_m(me, s)), default=None)


def called(target: Any) -> str:
    return str(getattr(target, "mesh_name", "") or "somebody")


def named(target: Any) -> dict[str, str]:
    """Who it was, by name and id: a note of a blow keeps nobody in memory."""
    return {"target": called(target), "target_id": str(getattr(target, "mesh_id", "") or "")}


def last_noted(health: Any) -> Any:
    return (getattr(health, "_blows", None) or [None])[-1]


def no_damage(health: Any, before: Any, noted: Any) -> str:
    """Why a blow took nothing from ``health``, which had ``before`` and ``noted`` last, as far as it noted that (Health.explain); "" otherwise."""
    blow = last_noted(health)
    return ("it has no Health" if health is None else "" if blow is noted or health.hp != before else
            "it is invulnerable" if blow["invulnerable"] else "the blow has no damage" if blow["came"] <= 0 else
            "its defence took all of it" if blow["after_defence"] <= 0 else "")  # (a guard never takes all of it)


def line_clear(window: BehaviourWindow, a: Any, b: Any) -> bool:
    """No wall, solid or floor edge between ``a`` and ``b``: in an HD-2D room the World's line (World.line_clear); in
    any room, no solid sprite other than the two of them on the line between their centres (8 px apart)."""
    (ax, ay), (bx, by) = centre_m(a), centre_m(b)
    world = getattr(window, "hd2d_world", None)
    if isinstance(world, World) and not world.line_clear((ax, ay, elevation_of(a)), (bx, by, elevation_of(b))):
        return False
    controller = window.scene_controller
    solids = [s for s in (getattr(controller, "solid_sprites", None) or ()) if s is not a and s is not b]
    if not solids:
        return True
    za = elevation_of(a)
    p0, p1 = (ax * PX, ay * PX), (bx * PX, by * PX)
    for s in solids:  # each solid's footprint (its collider) against the line between theirs, exactly
        if isinstance(world, World) and abs(elevation_of(s) - za) >= world.body:
            continue  # (another level's solid)
        box = entity_aabb(s)
        if segment_hits_box(p0, p1, (box.x - box.w / 2, box.y - box.h / 2), (box.x + box.w / 2, box.y + box.h / 2)):
            return False
    return True


@register_behaviour(
    "AutoAttack",
    description="Player melee: engage a target and swing on a timer, a Heavy Strike on a cooldown, a held Guard.",
    config_fields=[{"name": n, "type": t, "default": d, "description": desc} for n, t, d, desc in _FIELDS],
)
class AutoAttack(Behaviour):
    """The player's auto-attack, Heavy Strike and Guard (see the module docstring)."""

    PARAM_DEFS = {n: ParamDef({"string": str, "float": float, "bool": bool}[t], default=d, description=desc)
                  for n, t, d, desc in _FIELDS}

    def __init__(self, entity: "Sprite", window: BehaviourWindow, **config: Any) -> None:
        super().__init__(entity, window, **config)
        c = self.config
        self.target_tag = str(c.get("target_tag", "enemy"))
        self.reach, self.engage_range = float(c.get("reach", 48.0)) / PX, float(c.get("engage_range", 112.0)) / PX
        self.leash_range, self.step_max = float(c.get("leash_range", 192.0)) / PX, float(c.get("approach_step", 32.0)) / PX
        self.follow = bool(c.get("follow", False))
        self.following = False
        self._moving_in = False  # walking to the target now
        self._stood_at, self._stuck, self._lost = (0.0, 0.0), 0, 0
        self.swing_interval = max(1, ticks(float(c.get("swing_interval", 1.0))))
        self.swing_windup = ticks(float(c.get("swing_windup", 0.15)))
        self.damage, self.heavy_damage = float(c.get("damage", 10.0)), float(c.get("heavy_damage", 22.0))
        self.heavy_cooldown = ticks(float(c.get("heavy_cooldown", 7.0)))
        self.heavy_windup = ticks(float(c.get("heavy_windup", 0.2)))
        self.heavy_key, self.guard_key = _key_code(str(c.get("heavy_key", "F"))), _key_code(str(c.get("guard_key", "LSHIFT")))
        self.guard_share = min(0.9, max(0.0, float(c.get("guard_share", 0.65))))
        self.target: Any | None = None
        self.guarding = False
        self._guard_raised = False  # since the last combat tick
        self.swing_ready = Cooldown()  # ordinary swings: the interval
        self.heavy_ready = Cooldown()
        self.swing: dict[str, Any] | None = None  # the swing under way: {"tick", "impact", "heavy", "target"}
        self._acc = 0.0
        self._heavy_was_down = False
        self._heavy_wanted = False
        self._stepped = False
        self._walking = False  # the player walking by the keys (follow: they end the following)
        self.tick_count = 0
        self._last_swing: dict[str, Any] | None = None  # (for ``explain``: names and numbers, never saved)

    def explain(self) -> dict[str, Any]:
        window, me, swing = self.window, self.entity, self.swing
        target = self.target if self.target is not None else self.pick()
        target = target if target is not None else nearest_tagged(window, me, self.target_tag)
        why = why_not(window, me, target, self.engage_range if self.target is None else self.reach)
        doing = (f"waits: {why_blocked(window)}" if why_blocked(window) else
                 f"{'a Heavy Strike' if swing['heavy'] else 'a swing'} at {called(swing['target'])} lands in "
                 f"{(swing['impact'] - swing['tick']) / TICK_HZ:g} s" if swing is not None else
                 "guards: no ordinary swing meanwhile" if self.guarding else
                 f"nobody tagged '{self.target_tag}' is in the room" if target is None else
                 f"has nobody engaged: {called(target)} {f'can not be ({why})' if why else 'could be'}" if self.target is None else
                 f"{'walks to' if self._moving_in else 'has engaged'} {called(target)}, no swing: {why}" if why else
                 "walks by the keys: no swing starts meanwhile" if self.follow and self._walking else
                 f"has engaged {called(target)}: the next swing in {self.swing_ready.remaining / TICK_HZ:g} s")
        return {"doing": doing, "target": target, "engaged": self.target is not None, "guarding": self.guarding, "reach_m": self.reach,
                "target_m": None if target is None else away_m(me, target), "engage_range_m": self.engage_range,
                "swing_ready_s": self.swing_ready.remaining / TICK_HZ, "heavy_ready_s": self.heavy_ready.remaining / TICK_HZ,
                "last_swing": self._last_swing}

    def _note(self, target: Any, heavy: bool, missed: str, **told: Any) -> None:
        self._last_swing = {"at_s": game_clock(self.window), "heavy": heavy, "missed": missed, "took": 0.0, **told, **named(target)}

    # ------------------------------------------------------------------ input (per frame)
    def blocked(self) -> bool:
        """Paused, game over, a conversation showing or input locked (a cutscene): no input is read and no combat tick runs (Guard stays as it
        was; the enemies' PatternAttacker waits too)."""
        return play_blocked(self.window)

    def _input(self) -> None:
        inp = self.window.input
        if inp is None:
            return
        cancelled = False
        walking = bool(inp.get_axis("move_left", "move_right") or inp.get_axis("move_down", "move_up"))
        if self.follow and walking and not self._walking:  # (as it starts: a click while walking still counts)
            self.following = False
            self._heavy_wanted = False
        self._walking = walking
        if inp.was_action_pressed("attack"):
            if self.follow:
                self.engage(self.target)
            elif self.target is not None:
                self.cancel("player")
                cancelled = True
            else:
                self.engage()
        heavy_down = self.heavy_key is not None and inp.is_key_down(self.heavy_key)
        if heavy_down and not self._heavy_was_down and not cancelled:  # (a stop wins over a Heavy in the same frame)
            self._heavy_wanted = True
            if self.follow and self.heavy_ready.ready and not self._walking:
                self.engage(self.target)  # (it walks in first)
        self._heavy_was_down = heavy_down
        self._set_guard(self.guard_key is not None and inp.is_key_down(self.guard_key))

    # ------------------------------------------------------------------ targets
    def candidates(self) -> list[Any]:
        controller = self.window.scene_controller
        return [s for s in (getattr(controller, "all_sprites", None) or ())
                if s is not self.entity and getattr(s, "mesh_tag", None) == self.target_tag and alive(s)]

    def valid(self, target: Any, within: float) -> bool:
        """Alive, on the player's level, in sight and within ``within`` m (plus half its width)."""
        return not why_not(self.window, self.entity, target, within)

    def pick(self) -> Any | None:
        """The nearest valid target within engage_range: one in front of the player before any other (following: the
        nearest, one in front a little before one that isn't)."""
        me = centre_m(self.entity)
        facing = str((getattr(self.entity, "mesh_entity_data", None) or {}).get("facing") or "down")
        from engine.combat_phases import FACING_VECTORS  # noqa: PLC0415

        ahead = FACING_VECTORS.get(facing, (0.0, -1.0))
        behind = FOLLOW_BEHIND if self.follow else 100.0  # (it sees far: a near one beside it before a far one ahead)
        best = None
        for s in self.candidates():
            if not self.valid(s, self.engage_range):
                continue
            c = centre_m(s)
            score = ((c[0] - me[0]) ** 2 + (c[1] - me[1]) ** 2) ** 0.5 + (0.0 if in_front(me, ahead, c, FRONT_HALF_ANGLE) else behind)
            if best is None or score < best[0]:
                best = (score, s)
        return best[1] if best else None

    def engage(self, target: Any | None = None) -> bool:
        """Engage ``target`` (or the best one); False when none is valid."""
        # (the engaged target itself, gone back to: anywhere it is still kept, its leash)
        again = self.follow and target is not None and target is self.target
        within = self.leash_range if again else self.engage_range
        target = target if target is not None and self.valid(target, within) else (None if target else self.pick())
        if target is None:
            return False
        self.following = self.follow
        self._stuck = self._lost = 0
        if target is self.target and self.follow:
            return True
        if self.target is not None and self.follow:  # (another is chosen: what was under way at the old one is dropped)
            self.cancel("switched")
        self.target = target
        self.following = self.follow
        self._stepped = False  # (one approach step per engagement)
        self._mark(target, True)
        self._emit("auto_attack_engaged", target)
        return True

    def _mark(self, target: Any, on: bool) -> None:
        """Following, the target carries ``mesh_target_mark``: an HD-2D room draws a ring on the ground under it."""
        target.mesh_target_mark = on and self.follow

    def on_destroy(self) -> None:
        """The player is gone (beaten, the room left): its target's ring too."""
        if self.target is not None:
            self._mark(self.target, False)
            self.target = None
        self.swing, self.following, self._heavy_wanted = None, False, False

    def cancel(self, reason: str) -> None:
        if self.target is not None:
            target, self.target = self.target, None
            self._mark(target, False)
            self._emit("auto_attack_cancelled", target, reason=reason)
        self.following = False
        self._set_intent(None)
        self._stepped = False  # (the next engagement, or a Heavy Strike without one, may take its one step)
        if self.follow:  # (a Heavy Strike walking in was for this target: never another)
            self._heavy_wanted = False
        if reason == "player":  # a deliberate stop: nothing queued or under way lands after it
            self._heavy_wanted = False
        if self.swing is not None and (reason == "player" or not self.swing["heavy"]):
            self._note(self.swing["target"], self.swing["heavy"], f"broken off: {'let go by the player' if reason == 'player' else 'target ' + reason}")
            self.swing = None

    # ------------------------------------------------------------------ guard
    def _set_guard(self, on: bool) -> None:
        if on == self.guarding:
            return
        self.guarding = on
        body: Any = self.entity
        body.mesh_guard = self.guard_share if on else 0.0  # read by Health.apply_damage
        self._emit("guard_started" if on else "guard_ended", None)
        self._guard_raised = self._guard_raised or on

    # ------------------------------------------------------------------ the fixed tick
    def update(self, dt: float) -> None:
        if self.blocked():
            self._heavy_was_down = False
            self._set_intent(None)
            return
        self._input()
        self._acc = min(self._acc + max(0.0, dt), MAX_TICKS_PER_FRAME / TICK_HZ)
        while self._acc >= 1.0 / TICK_HZ:
            self._acc -= 1.0 / TICK_HZ
            self.step()
        self._follow()

    # ------------------------------------------------------------------ following (``follow``)
    def _set_intent(self, velocity: tuple[float, float] | None) -> None:
        """Where PlayerController walks the player while no movement key is held (None: nowhere)."""
        body: Any = self.entity
        self._moving_in = velocity is not None
        if velocity is not None or getattr(body, "mesh_move_intent", None) is not None:
            body.mesh_move_intent = velocity

    def _hands_off(self) -> bool:
        """The player can't walk now (a menu or panel that holds the player's input, the game not paused)."""
        blocked = self.window.player_input_blocked
        return bool(callable(blocked) and blocked() is True)

    def _follow(self) -> None:
        """Each frame: walk towards the target while it is out of reach, stand and face it once it is in reach."""
        if not self.follow:
            return
        target = self.target
        if target is None or self._walking or self.guarding or self.swing is not None or self._hands_off():
            self._set_intent(None)
            return
        me, there = centre_m(self.entity), centre_m(target)
        near = in_reach(me, there, self.reach * FOLLOW_STOP if self._moving_in else self.reach, pad_m(target))
        if near or not self.following:
            self._set_intent(None)
            if near:
                self._face(cardinal(there[0] - me[0], there[1] - me[1]))
            return
        self._set_intent((there[0] - me[0], there[1] - me[1]))

    def _check_stuck(self) -> None:
        """Each combat tick: walking in without moving (something in the way) for FOLLOW_STUCK_S lets the target go."""
        me, before = centre_m(self.entity), self._stood_at
        self._stood_at = me
        if self.target is None or not self._moving_in or abs(me[0] - before[0]) + abs(me[1] - before[1]) > 0.02:
            self._stuck = 0
            return
        self._stuck += 1
        if self._stuck >= ticks(FOLLOW_STUCK_S):
            self.cancel("blocked")

    def _face(self, facing: str) -> None:
        if (getattr(self.entity, "mesh_entity_data", None) or {}).get("facing") == facing:
            return
        controller = behaviour_named(self.entity, "PlayerController")
        if controller is not None and callable(getattr(controller, "face", None)):
            controller.face(facing)

    def step(self) -> None:
        """One combat tick."""
        self.tick_count += 1
        self.swing_ready.tick()
        self.heavy_ready.tick()
        if self.target is not None and not self.valid(self.target, self.leash_range):
            health = behaviour_named(self.target, "Health")
            dead = health is not None and (getattr(health, "_dead", False) or float(health.hp) <= 0.0)
            self._lost += 1
            if dead or not self.follow or self._lost >= ticks(FOLLOW_LOST_S):
                self.cancel("defeated" if dead else "lost")
        else:
            self._lost = 0
        self._check_stuck()
        raised, self._guard_raised = self._guard_raised or self.guarding, False
        if raised and self.swing is not None and not self.swing["heavy"]:
            target, self.swing = self.swing["target"], None
            self._note(target, False, "Guard was raised")
            self._emit("auto_attack_miss", target, heavy=False, reason="guard")
            return
        if self.swing is not None:
            self._advance_swing()
            return
        if self._heavy_wanted:
            waiting = self.follow and self.following and self.target is not None and self.heavy_ready.ready
            self._heavy_wanted = waiting and not self.valid(self.target, self.reach)  # (kept while walking in)
            if self.heavy_ready.ready and not self.guarding:
                target = self.target if self.target is not None else self.pick()
                if target is not None and self._close_in(target):
                    if self.target is None:
                        stepped = self._stepped
                        self.engage(target)
                        self._stepped = stepped  # (the step it took to get here was this engagement's)
                    self._start_swing(target, heavy=True)
                    return
        if self.target is None or self.guarding or not self.swing_ready.ready:
            return
        if self.follow and self._walking:  # (walking away by the keys: no swing starts over the shoulder)
            return
        if self._close_in(self.target):
            self._start_swing(self.target, heavy=False)

    def _close_in(self, target: Any) -> bool:
        """In reach now, or after the engagement's one approach step (only while the player isn't walking): never a
        chase, even of a target backing off slowly."""
        if self.valid(target, self.reach):
            return True
        if self.follow:
            return False  # (it walks there: _follow)
        moving = abs(getattr(self.entity, "mesh_velocity_x", 0.0) or 0.0) + abs(getattr(self.entity, "mesh_velocity_y", 0.0) or 0.0)
        if moving > 1e-3 or self._stepped:
            return False
        dx, dy = approach_step(centre_m(self.entity), centre_m(target), self.reach, pad_m(target), self.step_max)
        if not (dx or dy):
            return False
        self._stepped = True
        self._move(dx * PX, dy * PX)
        return self.valid(target, self.reach)

    def _move(self, dx: float, dy: float) -> None:
        before = (self.entity.center_x, self.entity.center_y)
        controller = self.window.scene_controller
        solids = getattr(controller, "solid_sprites", None)
        world = getattr(self.window, "hd2d_world", None)
        if isinstance(world, World):
            world.move(self.entity, (dx, dy), solids)
        elif solids is not None:
            from engine.physics_runtime import move_entity_with_physics, room_bounds  # noqa: PLC0415

            move_entity_with_physics(self.entity, (dx, dy), solids, room_bounds(self.window))
        moved = (self.entity.center_x - before[0], self.entity.center_y - before[1])
        if moved != (0.0, 0.0):
            self._emit("auto_attack_step", self.target, dx=moved[0], dy=moved[1])

    def _start_swing(self, target: Any, *, heavy: bool) -> None:
        me, there = centre_m(self.entity), centre_m(target)
        facing = cardinal(there[0] - me[0], there[1] - me[1])
        self._face(facing)
        self.swing = {"tick": 0, "impact": self.heavy_windup if heavy else self.swing_windup, "heavy": heavy,
                      "target": target, "facing": facing}
        if heavy:
            self.heavy_ready.start(self.heavy_cooldown)
        self.swing_ready.start(self.swing_interval)  # (a heavy also resets the ordinary rhythm)
        ux, uy = unit(there[0] - me[0], there[1] - me[1])  # (the way it swings, not only the 4-way facing)
        self._emit("auto_attack_swing", target, heavy=heavy, facing=facing, dx=round(ux, 4), dy=round(uy, 4))
        if self.swing["impact"] <= 0:
            self._advance_swing(first=True)

    def _advance_swing(self, first: bool = False) -> None:
        swing = self.swing
        assert swing is not None
        if not first:
            swing["tick"] += 1
        if swing["tick"] < swing["impact"]:
            return
        self.swing = None
        target, heavy = swing["target"], swing["heavy"]
        if self.guarding and not heavy or not self.valid(target, self.reach):
            self._note(target, heavy, "Guard was raised" if self.guarding and not heavy else
                       why_not(self.window, self.entity, target, self.reach))
            self._emit("auto_attack_miss", target, heavy=heavy, reason="guard" if self.guarding and not heavy else "target")
            return
        health = behaviour_named(target, "Health")
        x, y = target.center_x, getattr(target, "bottom", target.center_y)
        z = (getattr(target, "mesh_entity_data", None) or {}).get("elevation", 0.0)
        applied, before, noted = 0.0, 0.0, last_noted(health)
        if health is not None:
            before = float(health.hp)
            health.apply_damage(self.heavy_damage if heavy else self.damage,
                                source_entity=str(getattr(self.entity, "mesh_name", "") or "player"),
                                source_behaviour="AutoAttack", attack_tags=("melee", "heavy" if heavy else "auto"))
            applied = round(before - float(health.hp), 6)
        self._note(target, heavy, "", took=applied, no_damage=no_damage(health, before, noted))
        self._emit("auto_attack_hit", target, heavy=heavy, amount=applied, x=x, y=y, elevation=z,
                   defeated=not alive(target))

    # ------------------------------------------------------------------ events
    def _emit(self, event: str, target: Any | None, **extra: Any) -> None:
        payload = {"attacker": str(getattr(self.entity, "mesh_name", "") or "player"),
                   "target": str(getattr(target, "mesh_name", "") or "") if target is not None else "", **extra}
        emit_gameplay_event(self.window, event, payload, source_entity_id=str(getattr(self.entity, "mesh_id", "") or ""),
                            source_behaviour="AutoAttack")
