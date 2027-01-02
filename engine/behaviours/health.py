"""Health behaviour for Mesh Engine."""

from __future__ import annotations

from collections import deque
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from engine.combat_constants import (
    EVENT_COMBAT_DAMAGE,
    EVENT_COMBAT_DEATH,
    EVENT_COMBAT_HIT,
    EVENT_COMBAT_MISS,
    EVENT_DAMAGE_APPLIED_ALIAS,
    KEY_AMOUNT,
    KEY_ATTACKER,
    KEY_SOURCE,
    KEY_TARGET,
    KEY_WAS_CRIT,
)
from engine.combat_model import AttackSpec, TargetState, resolve_attack
from engine.event_emit import emit_gameplay_event
from engine.player_identity import is_player

from .base import Behaviour, ParamDef
from .registry import register_behaviour
from .utils import game_clock

if TYPE_CHECKING:  # pragma: no cover
    from arcade import Sprite

    from engine.behaviour_window import BehaviourWindow


@register_behaviour(
    "Health",
    description="Tracks hit points and signals when the entity dies.",
    config_fields=[
        {
            "name": "max_hp",
            "description": "Maximum health value",
            "type": "float",
            "default": 1.0,
        },
        {
            "name": "hp",
            "description": "Initial health value",
            "type": "float",
            "default": 1.0,
        },
        {
            "name": "invulnerable",
            "description": "Disable damage processing when true",
            "type": "bool",
            "default": False,
        },
    ],
)
class Health(Behaviour):
    """Simple HP container for an entity."""

    STATE_VERSION = 1

    PARAM_DEFS = {
        "max_hp": ParamDef(float, default=1.0, description="Maximum health value"),
        "hp": ParamDef(float, default=1.0, description="Initial health value"),
        "invulnerable": ParamDef(bool, default=False, description="Disable damage processing when true"),
    }

    def __init__(self, entity: "Sprite", window: BehaviourWindow, **config) -> None:
        merged = dict(getattr(entity, "mesh_entity_data", {}) or {})
        if config:
            merged.update(config)
        super().__init__(entity, window, **merged)

        cfg = window.engine_config
        self._use_player_stats = bool(getattr(cfg, "player_stats_enabled", True))

        stats = None
        try:
            if self._use_player_stats and is_player(entity, getattr(window, "scene_controller", None)):
                gs = window.game_state_controller
                if gs is not None:
                    stats = gs.get_player_stats()
        except Exception:
            stats = None

        # The player's stats give max_hp unless the author set one (the config always holds a value: #651).
        default_max_hp = stats.get("max_hp") if stats else None
        self._stats_max_hp: float | None = None  # what the player's stats last gave max_hp (None: it is not theirs)
        if default_max_hp is not None and "max_hp" not in self._explicit_params:
            self.max_hp = self._stats_max_hp = float(default_max_hp)
        else:
            self.max_hp = float(self.config.get("max_hp", 1.0))
        if "hp" not in self._explicit_params:
            self.hp = float(self.max_hp)
            self.config["hp"] = self.hp
        else:
            self.hp = float(self.config.get("hp", self.max_hp))
        self.invulnerable = bool(self.config.get("invulnerable", False))
        self._dead: bool = False
        self._blows: deque[dict[str, Any]] = deque(maxlen=5)  # (the last it took, for ``explain``: numbers and names, never saved)

    def explain(self) -> dict[str, Any]:
        return {"doing": "beaten" if self._dead else f"{self.hp:g} of {self.max_hp:g}", "invulnerable": self.invulnerable,
                "guard": _guard(self.entity), "last_blows": list(self._blows)[::-1]}

    def update(self, dt: float) -> None:  # noqa: D401 ARG002
        self._follow_stats()

    def _follow_stats(self) -> None:
        """The player's maximum follows its stats at once (equipment, a perk, a level), as a door sets it: a higher one
        gives no health, only room to heal; a lower one takes what no longer fits. A maximum the game itself has set
        since is left alone, and the health with it."""
        gs = self.window.game_state_controller if self._stats_max_hp is not None else None
        if gs is None:
            return
        max_hp = float(gs.get_player_stats()["max_hp"])
        if self.max_hp == self._stats_max_hp:
            self.max_hp = max_hp
            self.hp = min(self.hp, max_hp)
        if self.max_hp == max_hp:
            self._stats_max_hp = max_hp  # (also after a load, whose maximum was saved with these stats)

    # ------------------------------------------------------------------ #
    # Save / Restore
    # ------------------------------------------------------------------ #

    def saveable_state(self) -> dict:
        """Return HP state for save serialization."""
        return {
            "version": self.STATE_VERSION,
            "hp": self.hp,
            "max_hp": self.max_hp,
            "invulnerable": self.invulnerable,
            "dead": self._dead,
        }

    def restore_state(self, state: dict) -> None:
        """Restore HP state from save data."""
        self.max_hp = float(state.get("max_hp", self.max_hp))
        hp_raw = float(state.get("hp", self.max_hp))
        # Clamp to [0, max_hp]
        self.hp = max(0.0, min(hp_raw, self.max_hp))
        self.invulnerable = bool(state.get("invulnerable", False))
        self._dead = bool(state.get("dead", self.hp <= 0))

    def heal(self, amount: float) -> float:
        """Give back up to ``amount`` health, never past ``max_hp``. Returns how much: 0 at full health or defeated."""
        self._follow_stats()  # (put on and healed in the bag, which holds the game: no update in between)
        missing = self.max_hp - self.hp
        if self.hp <= 0 or missing <= 0 or not amount > 0:
            return 0.0
        self.hp = self.max_hp if amount >= missing else self.hp + amount
        return min(amount, missing)

    def apply_damage(
        self,
        amount: float,
        *,
        source_entity: str | None = None,
        source_behaviour: str | None = None,
        attack_tags: tuple[str, ...] = (),
    ) -> None:
        """Apply incoming damage, respecting invulnerability and death state."""
        if self.invulnerable or self._dead:
            if not self._dead:
                self._note(amount, 0.0, source_entity, source_behaviour, 0.0)
            return
        incoming = float(amount)
        armoured = False  # (armour took the whole blow: ``combat_miss`` says so in its payload, ``reason``)
        if self._use_player_stats and is_player(self.entity, getattr(self.window, "scene_controller", None)):
            try:
                gs = self.window.game_state_controller
                defense = float(gs.get_player_stats().get("defense", 0)) if gs is not None else 0.0
                raw, incoming = incoming, max(0.0, incoming - defense)
                share = _least_share(self.window)  # (config ``defense_least_share``: 0 is no floor)
                incoming = max(incoming, raw * share, 1.0 if share > 0.0 and raw >= 1.0 else 0.0)  # (a blow of 1+ lets a whole point through)
                armoured = raw > 0.0 and incoming <= 0.0
            except Exception as exc:  # noqa: BLE001  # REASON: player stat access resilience fallback
                if not getattr(self, "_mesh_defense_error_logged", False):
                    print(f"[Mesh][Health] ERROR applying defense reduction: {exc}")
                    setattr(self, "_mesh_defense_error_logged", True)

        name = getattr(self.entity, "mesh_name", "<unnamed>")
        attacker_name = str(source_entity or "").strip() or "<unknown>"
        current_state = TargetState(
            hp=float(self.hp),
            max_hp=float(self.max_hp),
            dead=bool(self._dead),
            invulnerable=bool(self.invulnerable),
            guard=_guard(self.entity),  # a guarding entity's share (AutoAttack's Guard)
        )
        attack_spec = AttackSpec(
            source_id=attacker_name,
            target_id=name,
            base_damage=float(incoming),
            crit_chance=0.0,
            rng_stream="combat.default",
            tags=tuple(str(item) for item in attack_tags if str(item).strip()),
        )
        next_state, result = resolve_attack(attack_spec, current_state, rng=None)

        self.hp = float(next_state.hp)
        self._dead = bool(next_state.dead)
        self._note(amount, incoming, source_entity, source_behaviour, float(result.applied_damage))
        print(f"[Mesh][Health] '{name}' took {result.applied_damage} damage -> {self.hp}/{self.max_hp}")

        payload = {
            KEY_ATTACKER: attacker_name,
            KEY_SOURCE: attacker_name,
            KEY_TARGET: name,
            KEY_AMOUNT: float(result.applied_damage),
            KEY_WAS_CRIT: bool(result.was_crit),
            "target_id": str(getattr(self.entity, "mesh_id", "") or ""),  # (names can repeat; ids are exact)
            "attacker_behaviour": str(source_behaviour or ""),  # (source_behaviour in the record is the emitter: Health)
            "guarded": bool(result.guarded),
        }
        if armoured and result.applied_damage <= 0:
            payload["reason"] = "armour"  # (additive: a miss that was no miss; the number shown is still "Miss")
        source_entity_id = str(getattr(self.entity, "mesh_id", "") or "")
        if result.applied_damage > 0:
            emit_gameplay_event(
                self.window,
                EVENT_COMBAT_HIT,
                payload,
                source_entity_id=source_entity_id,
                source_behaviour="Health",
            )
            emit_gameplay_event(
                self.window,
                EVENT_COMBAT_DAMAGE,
                payload,
                source_entity_id=source_entity_id,
                source_behaviour="Health",
            )
            emit_gameplay_event(
                self.window,
                EVENT_DAMAGE_APPLIED_ALIAS,
                payload,
                source_entity_id=source_entity_id,
                source_behaviour="Health",
            )
        else:
            emit_gameplay_event(
                self.window,
                EVENT_COMBAT_MISS,
                payload,
                source_entity_id=source_entity_id,
                source_behaviour="Health",
            )
        if result.target_dead:
            emit_gameplay_event(
                self.window,
                EVENT_COMBAT_DEATH,
                payload,
                source_entity_id=source_entity_id,
                source_behaviour="Health",
            )

        if result.target_dead:
            # One "died" per bus: with a bus, only the one carrying the actor (below) is sent.
            legacy_bus = self.window.event_bus
            if legacy_bus is None:
                emit_gameplay_event(
                    self.window,
                    "died",
                    {"name": name, "entity": source_entity_id or name},
                    source_entity_id=source_entity_id,
                    source_behaviour="Health",
                )
            if legacy_bus is not None:
                # Legacy died payload (actor) for old event_bus subscribers.
                emit_gameplay_event(
                    SimpleNamespace(event_bus=legacy_bus),
                    "died",
                    {"actor": self.entity, "name": name},
                )
            self.entity.remove_from_sprite_lists()

    def _note(self, came: float, after_defence: float, source: str | None, by: str | None, took: float) -> None:
        self._blows.append({"at_s": game_clock(self.window), "from": str(source or ""), "by": str(by or ""), "came": came, "took": took,
                            "after_defence": after_defence, "guard": _guard(self.entity), "invulnerable": self.invulnerable, "left": self.hp})


def _least_share(window: BehaviourWindow) -> float:
    """Config ``defense_least_share`` (0 to 1): the share of a blow that always gets through the player's defence. 0 when it is
    not a real number, so a game without it, or a stand-in config, is exactly as before."""
    value = getattr(window.engine_config, "defense_least_share", 0.0)
    ok = isinstance(value, (int, float)) and not isinstance(value, bool) and value == value
    return min(1.0, max(0.0, float(value))) if ok else 0.0


def _guard(entity: object) -> float:
    """The entity's guard share (``mesh_guard``, set by AutoAttack while guarding): a real number, or 0."""
    value = getattr(entity, "mesh_guard", 0.0)
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0
