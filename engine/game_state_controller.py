from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from engine.window_pause import set_paused

from .config import EngineConfig
from .constants import EVENT_ENTERED_ZONE, EVENT_LEVEL_UP, KEY_NEXT_SPAWN_POINT
from .inventory import get_or_create_inventory, load_item_database
from .logging_tools import get_logger
from .perks import PerkManager
from .quest_manager import QuestManager
from .state_runtime import economy as state_economy
from .state_runtime import events as state_events
from .state_runtime import flags as state_flags
from .state_runtime import variables as state_variables

if TYPE_CHECKING:
    from .game import GameWindow

logger = get_logger(__name__)


@dataclass(slots=True)
class GameState:
    flags: dict[str, bool] = field(default_factory=dict)
    counters: dict[str, float] = field(default_factory=dict)
    values: dict[str, Any] = field(default_factory=dict)
    variables: dict[str, Any] = field(default_factory=dict)
    chapter: int = 1
    main_quest_id: str | None = None
    playtime_seconds: float = 0.0
    level: int = 1
    xp: int = 0
    equipment: dict[str, Any] = field(default_factory=dict)
    perks: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        # Keep values and variables pointing to the same mapping for compatibility
        if not isinstance(self.values, dict):
            self.values = {}
        if not isinstance(self.variables, dict):
            self.variables = {}
        if self.values is self.variables:
            return
        if self.values and not self.variables:
            self.variables = self.values
            return
        if self.variables and not self.values:
            self.values = self.variables
            return
        merged = dict(self.values)
        merged.update(self.variables)
        self.values = merged
        self.variables = self.values
        # Normalize equipment slots
        if not isinstance(self.equipment, dict):
            self.equipment = {}
        required_slots = ("weapon", "armor", "accessory")
        for slot in required_slots:
            if slot not in self.equipment:
                self.equipment[slot] = None

    def snapshot(self) -> dict[str, Any]:
        return {
            "flags": dict(self.flags),
            "counters": dict(self.counters),
            "values": dict(self.values),
            "variables": dict(self.variables),
            "chapter": int(self.chapter),
            "main_quest_id": self.main_quest_id,
            "playtime_seconds": float(self.playtime_seconds),
            "level": int(self.level),
            "xp": int(self.xp),
            "equipment": dict(self.equipment),
            "perks": sorted(list(self.perks)),
        }

    def restore(self, data: dict[str, Any]) -> None:
        self.flags = dict(data.get("flags", {}))
        self.counters = dict(data.get("counters", {}))
        self.values = dict(data.get("values", {}))
        self.variables = dict(data.get("variables", {}))
        self.chapter = int(data.get("chapter", 1))
        self.main_quest_id = data.get("main_quest_id")
        self.playtime_seconds = float(data.get("playtime_seconds", 0.0))
        self.level = int(data.get("level", 1))
        self.xp = int(data.get("xp", 0))
        self.equipment = dict(data.get("equipment", {}))
        self.perks = list(data.get("perks", []))
        self.__post_init__()


DEFAULT_EQUIPMENT_SLOTS = ("weapon", "armor", "accessory")


def slot_kind(slot: str) -> str:
    """A slot named ``<kind>_<n>`` (accessory_2) is of kind ``<kind>``; any other slot is its own kind."""
    head, _, tail = slot.rpartition("_")
    return head if head and tail.isdigit() else slot


class GameStateController:
    def __init__(self, window: GameWindow) -> None:
        self.window = window
        self.state = GameState()
        self.quests = QuestManager()
        self.perk_manager = PerkManager()
        self.perk_manager.load_perks()

    @property
    def _equipment_slots(self) -> tuple[str, ...]:
        """The configured slots, in order (config ``equipment_slots``); weapon, armor, accessory by default."""
        configured = getattr(getattr(self.window, "engine_config", None), "equipment_slots", None)
        if isinstance(configured, (list, tuple)):
            slots = tuple(dict.fromkeys(s.strip().lower() for s in configured if isinstance(s, str) and s.strip()))
            if slots:
                return slots
        return DEFAULT_EQUIPMENT_SLOTS

    def equipment_slots(self) -> list[str]:
        return list(self._equipment_slots)

    def equipped_in_kind(self, kind: str) -> str | None:
        """The item in the first filled configured slot of ``kind``, in config order (weapon: weapon_1, weapon_2)."""
        eq = self.get_equipment()
        return next((eq[s] for s in self._equipment_slots if slot_kind(s) == kind and eq.get(s)), None)

    def _ensure_game_state(self) -> GameState:
        if not isinstance(self.state, GameState):
            self.state = GameState()
        self._normalize_equipment()
        return self.state

    def _normalize_equipment(self) -> None:
        """Ensure equipment slots exist, each holding an item the inventory owns (#757).

        Every filled configured slot (config ``equipment_slots``) needs its own owned copy, counted in slot order: a
        slot whose item has no copy left is cleared. Slots the config doesn't list are inert (kept, never counted).
        So removing the last copy of an equipped item, by any path (a Vendor sale, the console, using it, a save
        that lost it), unequips it, and while another copy is owned the equipped one stays equipped. Loads repair an
        old save in memory, never on disk.

        It runs on effectively every controller call, through _ensure_game_state (counters, flags, update() every
        frame, export_state, import_state), not only on equipment reads. Hazard: code that empties the inventory and
        then refills it (a swap, a rebuild) must not touch the controller in between, or the item is unequipped."""
        if not isinstance(self.state.equipment, dict):
            self.state.equipment = {}
        equipment = self.state.equipment
        for slot in self._equipment_slots:
            if slot not in equipment:
                equipment[slot] = None
        # Slots the config doesn't list: kept while they hold something (so no save loses an item) but inert (no
        # bonuses, no owned copy counted, not shown); the empty ones (GameState's default three) go.
        for slot in [s for s, v in equipment.items() if s not in self._equipment_slots and not v]:
            del equipment[slot]
        if not any(equipment.values()):
            return
        values = self.state.values if isinstance(self.state.values, dict) else {}
        bucket = values.get("inventory")
        items = bucket.get("items") if isinstance(bucket, dict) else None
        owned = dict(items) if isinstance(items, dict) else {}
        for slot in self._equipment_slots:
            item_id = equipment[slot]
            if not item_id:
                continue
            try:
                left = int(owned.get(item_id, 0))
            except (TypeError, ValueError):
                left = 0
            if left <= 0:
                equipment[slot] = None
            else:
                owned[item_id] = left - 1

    def add_perk(self, perk_id: str) -> bool:
        """Add a perk to the player's active perks."""
        state = self._ensure_game_state()
        if perk_id in state.perks:
            return False

        perk = self.perk_manager.get_perk(perk_id)
        if not perk:
            logger.warning("[Mesh][GameState] Warning: Adding unknown perk '%s'", perk_id)

        state.perks.append(perk_id)
        logger.info("[Mesh][GameState] Added perk: %s", perk_id)

        # Apply immediate effects if any (e.g. heal on pickup?)
        # Most effects are passive and calculated on demand.
        return True

    def has_perk(self, perk_id: str) -> bool:
        """Check if the player has a specific perk."""
        state = self._ensure_game_state()
        return perk_id in state.perks

    def get_active_perks(self) -> list[str]:
        """Get list of active perk IDs."""
        state = self._ensure_game_state()
        return list(state.perks)

    def get_perk_bonus(self, effect_name: str) -> float:
        """Calculate total bonus for a specific effect from all active perks."""
        total = 0.0
        for perk_id in self.get_active_perks():
            perk = self.perk_manager.get_perk(perk_id)
            if perk:
                total += perk.effects.get(effect_name, 0.0)
        return total

    # ------------------------------------------------------------------
    # XP / Level / Stats
    # ------------------------------------------------------------------
    def get_level(self) -> int:
        return int(self._ensure_game_state().level)

    def get_xp(self) -> int:
        return int(self._ensure_game_state().xp)

    def add_xp(self, amount: int) -> dict[str, Any]:
        state = self._ensure_game_state()
        cfg: EngineConfig = getattr(self.window, "engine_config", EngineConfig())

        # Apply perk XP bonus
        bonus_pct = 0.0
        for perk_id in state.perks:
            perk = self.perk_manager.get_perk(perk_id)
            if perk:
                bonus_pct += perk.effects.get("xp_bonus_pct", 0.0)

        xp_gain = max(0, int(amount * (1.0 + bonus_pct)))
        state.xp += xp_gain
        leveled = False
        while True:
            needed = max(1, int(cfg.xp_base + cfg.xp_per_level * (state.level - 1)))
            if state.xp < needed:
                break
            state.xp -= needed
            state.level += 1
            leveled = True
        if leveled:
            bus = getattr(self.window, "event_bus", None)
            if bus is not None:
                try:
                    bus.emit(EVENT_LEVEL_UP, level=state.level, xp=state.xp, stats=self.get_player_stats())
                except Exception as exc:  # noqa: BLE001  # REASON: level-up event emission failures should log once without blocking XP progression
                    if not getattr(self, "_mesh_level_up_emit_error_logged", False):
                        logger.error("[Mesh][GameState] ERROR emitting level up event: %s", exc)
                        setattr(self, "_mesh_level_up_emit_error_logged", True)
            console_log = getattr(self.window, "console_log", None)
            if callable(console_log):
                try:
                    console_log(f"[XP] Level up! Reached level {state.level}")
                except Exception as exc:  # noqa: BLE001  # REASON: level-up console logging failures should log once without blocking XP progression
                    if not getattr(self, "_mesh_level_up_console_error_logged", False):
                        logger.error("[Mesh][GameState] ERROR writing level up console log: %s", exc)
                        setattr(self, "_mesh_level_up_console_error_logged", True)
        return {"level": state.level, "xp": state.xp, "leveled": leveled}

    def set_level(self, level: int) -> None:
        state = self._ensure_game_state()
        state.level = max(1, int(level))

    def set_xp(self, xp: int) -> None:
        state = self._ensure_game_state()
        state.xp = max(0, int(xp))

    def get_player_stats(self) -> dict[str, Any]:
        cfg: EngineConfig = getattr(self.window, "engine_config", EngineConfig())
        lvl = max(1, self.get_level())
        factor = max(0, lvl - 1)
        xp = self.get_xp()
        xp_needed = max(1, int(cfg.xp_base + cfg.xp_per_level * (lvl - 1)))
        xp_to_next = max(0, xp_needed - xp)
        stats: dict[str, Any] = {
            "level": lvl,
            "xp": xp,
            "xp_to_next": xp_to_next,
            "max_hp": cfg.player_base_max_hp + cfg.player_hp_per_level * factor,
            "attack": cfg.player_base_attack + cfg.player_attack_per_level * factor,
            "defense": cfg.player_base_defense + cfg.player_defense_per_level * factor,
            "speed": cfg.player_base_speed + cfg.player_speed_per_level * factor,
        }

        # Apply perk bonuses
        state = self._ensure_game_state()
        for perk_id in state.perks:
            perk = self.perk_manager.get_perk(perk_id)
            if perk:
                stats["max_hp"] += perk.effects.get("max_hp", 0.0)
                stats["attack"] *= (1.0 + perk.effects.get("damage_pct", 0.0))
                stats["speed"] += perk.effects.get("speed", 0.0)

        bonuses = self._equipment_bonuses()
        stats["max_hp"] += bonuses.get("max_hp", 0)
        stats["attack"] += bonuses.get("attack", 0)
        stats["defense"] += bonuses.get("defense", 0)
        stats["speed"] += bonuses.get("speed", 0.0)
        stats["equipment"] = dict(self.get_equipment())
        return stats

    def get_equipment(self) -> dict[str, str | None]:
        self._normalize_equipment()
        return dict(getattr(self.state, "equipment", {}) or {})

    def equip_item(self, item_id: str, slot: str | None = None) -> dict[str, Any]:
        """Equip an item into a slot if owned and recognized."""
        result: dict[str, Any] = {"ok": False}
        state = self._ensure_game_state()
        item_id = str(item_id or "").strip()
        if not item_id:
            result["reason"] = "invalid_item"
            return result

        try:
            db = load_item_database()
        except Exception:
            result["reason"] = "item_db_unavailable"
            return result

        item_def = db.get(item_id)
        if item_def is None:
            result["reason"] = "unknown_item"
            return result

        slots = self._equipment_slots
        wanted = (slot or "").strip().lower()
        if not wanted:
            # The item's own `slot`, else the first configured slot whose name or kind is one of its tags.
            wanted = item_def.slot or next((slot_kind(s) for s in slots if slot_kind(s) in item_def.tags), "")
        # A slot name is that slot; a kind (accessory) is its first free slot not blocked by an equipped item, else
        # its first unblocked slot (replaced), else its first.
        # Only items in configured slots block: a save-only slot is inert.
        blocked = {b for s in slots if (held := state.equipment.get(s)) and (d := db.get(held)) for b in d.blocks}
        candidates = [wanted] if wanted in slots else [s for s in slots if slot_kind(s) == wanted]
        if not wanted or not candidates:
            result["reason"] = "invalid_slot"
            return result
        open_ = [s for s in candidates if s not in blocked] or candidates
        slot_name = next((s for s in open_ if not state.equipment.get(s)), open_[0])
        if "equipment" not in item_def.tags and not (
            {slot_name, slot_kind(slot_name)} & {*item_def.tags, item_def.slot}
        ):
            result["reason"] = "not_equippable"
            return result

        inv = get_or_create_inventory(state.values)
        if not inv.has_item(item_id, 1):
            result["reason"] = "not_owned"
            return result

        self._normalize_equipment()
        # What comes off: the slot's old item, what this item blocks, and whatever blocks this slot.
        off = {slot_name} | (set(item_def.blocks) & set(slots))
        # The same item left in a slot the config doesn't list (an old save) comes out of it too.
        off |= {s for s, v in state.equipment.items() if v == item_id and s not in slots}
        for other in slots:
            held = state.equipment.get(other)
            held_def = db.get(held) if held else None
            if held_def is not None and slot_name in held_def.blocks:
                off.add(other)
        # Each slot needs its own copy (#757): the copies other slots keep aren't free to equip here.
        if inv.get_count(item_id) <= sum(1 for s in slots if s not in off and state.equipment.get(s) == item_id):
            result["reason"] = "no_spare_copy"
            return result
        unequipped = [{"slot": s, "item": state.equipment[s]} for s in dict.fromkeys((*slots, *state.equipment))
                      if s in off and state.equipment.get(s) and not (s == slot_name and state.equipment[s] == item_id)]
        old_item = state.equipment.get(slot_name)
        for s in off:
            if s in state.equipment:
                state.equipment[s] = None
        state.equipment[slot_name] = item_id
        # The bag owns every item, so what came off is back in it already.
        previous = old_item
        result.update({"ok": True, "slot": slot_name, "item": item_id, "previous": previous, "unequipped": unequipped})
        return result

    def unequip(self, slot: str) -> dict[str, Any]:
        """Clear an equipment slot (a configured slot, or one a save carries)."""
        result: dict[str, Any] = {"ok": False}
        slot_name = str(slot or "").lower()
        state = self._ensure_game_state()
        if slot_name not in state.equipment:
            result["reason"] = "invalid_slot"
            return result
        previous = state.equipment.get(slot_name)
        state.equipment[slot_name] = None
        result.update({
            "ok": True, "slot": slot_name, "previous": previous,
            "unequipped": [{"slot": slot_name, "item": previous}] if previous else [],
        })
        return result

    def _equipment_bonuses(self) -> dict[str, float]:
        """Compute bonus stats from equipped items."""
        self._normalize_equipment()
        bonuses = {"max_hp": 0.0, "attack": 0.0, "defense": 0.0, "speed": 0.0}
        eq = getattr(self.state, "equipment", {}) or {}
        try:
            db = load_item_database()
        except Exception as exc:  # noqa: BLE001  # REASON: equipment bonus calculation should log once and fall back to zero bonuses when item data fails to load
            if not getattr(self, "_mesh_item_db_error_logged", False):
                logger.error("[Mesh][GameState] ERROR loading item database for equipment bonuses: %s", exc)
                setattr(self, "_mesh_item_db_error_logged", True)
            return bonuses

        for slot, item_id in eq.items():
            if not item_id or slot not in self._equipment_slots:
                continue
            item_def = db.get(item_id)
            if item_def is None:
                continue
            effects = item_def.effects or {}
            bonuses["max_hp"] += float(effects.get("max_hp_bonus", effects.get("hp_bonus", effects.get("max_hp", 0))) or 0)
            bonuses["attack"] += float(effects.get("attack_bonus", effects.get("damage_bonus", effects.get("damage", effects.get("attack", 0)))) or 0)
            bonuses["defense"] += float(effects.get("defense_bonus", effects.get("defense", 0)) or 0)
            bonuses["speed"] += float(effects.get("speed_bonus", effects.get("speed", 0)) or 0.0)
        return bonuses

    # ------------------------------------------------------------------
    # Flags
    # ------------------------------------------------------------------
    def set_flag(self, name: str, value: bool = True) -> None:
        state = self._ensure_game_state()
        state_flags.set_flag(state, name, value)

    def get_flag(self, name: str, default: bool = False) -> bool:
        return state_flags.get_flag(getattr(self, "state", None), name, default)

    def toggle_flag(self, name: str) -> bool:
        state = self._ensure_game_state()
        return state_flags.toggle_flag(state, name)

    # ------------------------------------------------------------------
    # Counters
    # ------------------------------------------------------------------
    def set_counter(self, name: str, value: float = 0.0) -> float:
        state = self._ensure_game_state()
        return state_economy.set_counter(state, name, value)

    def inc_counter(self, name: str, amount: float = 1.0) -> float:
        return self.add_counter(name, amount)

    def add_counter(self, name: str, delta: float = 1.0) -> float:
        state = self._ensure_game_state()
        return state_economy.add_counter(state, name, delta, perk_manager=self.perk_manager)

    def get_counter(self, name: str, default: float = 0.0) -> float:
        return state_economy.get_counter(getattr(self, "state", None), name, default)

    def get_quest_counter(self, quest_id: str, name: str, default: float = 0.0) -> float:
        """Get a counter scoped to a specific quest."""
        state = self._ensure_game_state()
        # We store scoped counters in the main counters dict with a prefix
        # to avoid changing the GameState schema which expects dict[str, float].
        # Prefix format: "quest:{quest_id}:{name}"
        key = f"quest:{quest_id}:{name}"
        return state.counters.get(key, default)

    def inc_quest_counter(self, quest_id: str, name: str, amount: float = 1.0) -> float:
        """Increment a counter scoped to a specific quest."""
        state = self._ensure_game_state()
        key = f"quest:{quest_id}:{name}"
        current = state.counters.get(key, 0.0)
        new_val = current + amount
        state.counters[key] = new_val
        return new_val

    # ------------------------------------------------------------------
    # Arbitrary variables
    # ------------------------------------------------------------------
    def set_var(self, name: str, value: Any) -> None:
        state = self._ensure_game_state()
        state_variables.set_var(state, name, value)

    def get_var(self, name: str, default: Any = None) -> Any:
        return state_variables.get_var(getattr(self, "state", None), name, default)

    # ------------------------------------------------------------------
    # Spawn points
    # ------------------------------------------------------------------
    def set_next_spawn_point(self, spawn_id: str | None) -> None:
        state = self._ensure_game_state()
        key = KEY_NEXT_SPAWN_POINT
        if spawn_id is None:
            state.values.pop(key, None)
            return
        cleaned = str(spawn_id).strip()
        if cleaned:
            state.values[key] = cleaned
        else:
            state.values.pop(key, None)

    def get_next_spawn_point(self) -> str | None:
        state = self.state
        if not isinstance(state, GameState):
            return None
        value = state.values.get(KEY_NEXT_SPAWN_POINT)
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned or None
        if value is None:
            return None
        return str(value).strip() or None

    def consume_next_spawn_point(self) -> str | None:
        spawn_id = self.get_next_spawn_point()
        if not spawn_id:
            return None
        state = self._ensure_game_state()
        state.values.pop(KEY_NEXT_SPAWN_POINT, None)
        return spawn_id

    # ------------------------------------------------------------------
    # Campaign / quest state
    # ------------------------------------------------------------------
    def set_chapter(self, chapter: int) -> None:
        state = self._ensure_game_state()
        try:
            state.chapter = int(chapter)
        except (TypeError, ValueError):
            state.chapter = state.chapter

    def get_chapter(self) -> int:
        state = self._ensure_game_state()
        try:
            return int(state.chapter)
        except (TypeError, ValueError):
            return 0

    def set_main_quest(self, quest_id: str | None) -> None:
        state = self._ensure_game_state()
        state.main_quest_id = quest_id

    def get_main_quest(self) -> str | None:
        state = self._ensure_game_state()
        return state.main_quest_id

    # ------------------------------------------------------------------
    # Time tracking
    # ------------------------------------------------------------------
    def update(self, delta_time: float) -> None:
        state = self._ensure_game_state()
        try:
            dt = float(delta_time)
        except (TypeError, ValueError):
            return
        if dt <= 0.0:
            return
        state.playtime_seconds += dt
        # Auto-complete quests whose requirements now match flags/counters
        self.quests.update_quest_states(self)

    def get_playtime_seconds(self) -> float:
        state = self._ensure_game_state()
        try:
            return float(state.playtime_seconds)
        except (TypeError, ValueError):
            return 0.0

    def record_overworld_walk_distance(self, distance_px: float) -> None:
        """Quantize walked overworld distance into egg incubation steps."""

        if distance_px <= 0.0:
            return
        state = self._ensure_game_state()
        from engine.monster.overworld_egg_steps import record_overworld_walk_distance  # noqa: PLC0415

        steps = record_overworld_walk_distance(state.values, float(distance_px))
        if steps > 0:
            self._tick_monster_eggs(steps=steps)

    def _battle_terms(self) -> Any:
        cached = getattr(self.window, "battle_terms", None)
        if cached is not None:
            return cached
        from engine.monster.data_load import load_battle_terms  # noqa: PLC0415
        from engine.paths import resolve_monster_data_dir  # noqa: PLC0415

        terms, result = load_battle_terms(resolve_monster_data_dir())
        resolved = terms if result.ok else terms
        self.window.battle_terms = resolved
        return resolved

    def _tick_monster_eggs(self, *, steps: int = 1) -> None:
        state = self._ensure_game_state()
        from engine.monster.egg_lifecycle import MONSTER_EGGS_KEY, tick_monster_eggs  # noqa: PLC0415

        eggs = state.values.get(MONSTER_EGGS_KEY)
        if not isinstance(eggs, list) or not eggs:
            return

        from engine.monster.data_load import MonsterCatalog, load_monster_catalog  # noqa: PLC0415
        from engine.paths import resolve_monster_data_dir  # noqa: PLC0415

        catalog = getattr(self.window, "monster_catalog", None)
        if not isinstance(catalog, MonsterCatalog):
            loaded, validation = load_monster_catalog(resolve_monster_data_dir())
            if not validation.ok or loaded is None:
                return
            catalog = loaded
            self.window.monster_catalog = catalog

        events = tick_monster_eggs(state.values, species_by_id=catalog.species, steps=max(1, int(steps)))
        console_log = getattr(self.window, "console_log", None)
        if not callable(console_log):
            return
        terms = self._battle_terms()
        for event in events:
            display_name = str(event.species_id).replace("_", " ").replace("-", " ").title()
            console_log(terms.format_egg_hatched(name=display_name))

    # ------------------------------------------------------------------
    # Persistence helpers
    # ------------------------------------------------------------------
    def export_state(self) -> dict[str, Any]:
        """Return a JSON-serializable snapshot of game state."""
        state = self._ensure_game_state()
        payload = state.snapshot()
        payload["quests"] = self.quests.to_dict()
        return payload

    def import_state(self, data: dict[str, Any]) -> None:
        """Load game state from a JSON-friendly dict, with defaults."""
        if not isinstance(data, dict):
            return
        state = self._ensure_game_state()
        flags = data.get("flags") or {}
        counters = data.get("counters") or {}
        variables = data.get("variables") or data.get("values") or {}

        if isinstance(flags, dict):
            state.flags = {str(k): bool(v) for k, v in flags.items()}

        if isinstance(counters, dict):
            cleaned: dict[str, float] = {}
            for k, v in counters.items():
                try:
                    cleaned[str(k)] = float(v)
                except (TypeError, ValueError):
                    continue
            state.counters = cleaned

        if isinstance(variables, dict):
            state.variables = dict(variables)
            state.values = state.variables

        try:
            state.chapter = int(data.get("chapter", state.chapter))
        except (TypeError, ValueError):
            pass

        state.main_quest_id = data.get("main_quest_id", state.main_quest_id)

        try:
            state.playtime_seconds = float(
                data.get("playtime_seconds", state.playtime_seconds)
            )
        except (TypeError, ValueError):
            pass
        try:
            state.level = int(data.get("level", state.level))
        except (TypeError, ValueError):
            pass
        try:
            state.xp = int(data.get("xp", state.xp))
        except (TypeError, ValueError):
            pass
        equipment = data.get("equipment")
        if isinstance(equipment, dict):
            state.equipment = dict(equipment)
        self._normalize_equipment()

        perks = data.get("perks")
        if isinstance(perks, list):
            state.perks = list(perks)

        quests_data = data.get("quests")
        if quests_data is not None:
            self.quests.load_from_dict(quests_data)

    def replace_state(self, state_data: dict[str, Any]) -> None:
        """Completely replace the current game state with the provided data. A replacement that fails part-way
        (the quests can't be re-synced, say) raises with the state it found put back, never a blank one half-made."""
        old, replaced = self.state, False
        self.state = GameState()  # Reset to clean state
        try:
            self.import_state(state_data)
            # Quests begin as in a fresh game: auto_start quests start, pending stages sync with the new flags.
            # (The full manager GameWindow installs has this; the windowless lightweight one does not.)
            resync = getattr(self.quests, "reload_from_state", None)
            if callable(resync):
                resync()
            replaced = True
        finally:
            if not replaced:
                self.state = old
        # ... and isn't over: a game that ended (the player died) ends with it, as the restart key ends it: its screen
        # gone, unpaused. (It stayed set through New Game and Studio's Play and Stop: every later play-test began over.)
        window = getattr(self, "window", None)
        if window is not None and getattr(window, "game_over", False):
            window.game_over = False
            screen = getattr(window, "game_over_screen", None)
            if screen is not None:
                screen.visible = False
            set_paused(window, False, "game over cleared by state reset")

    def handle_event(self, event: Any) -> None:
        """Centralized event handler for game state updates."""
        # 1. Normalize event
        # If it's a dict (from trace), wrap it or use as is.
        # If it's MeshEvent, use it.
        # For simplicity, we pass it down as is, consumers should handle both or we normalize here.

        # 2. Pass to QuestManager
        # QuestManager needs access to this controller to check flags/counters
        self.quests.handle_event(event, self)

        # 2b. Persist last entered zone anchor for deterministic respawn.
        event_type = getattr(event, "type", None)
        payload = getattr(event, "payload", None)
        if event_type is None and isinstance(event, dict):
            event_type = event.get("type")
            payload = event.get("payload")
        if event_type == EVENT_ENTERED_ZONE:
            if isinstance(payload, dict):
                state_events.apply_event(self, str(event_type), dict(payload))
            elif isinstance(event, dict):
                # Some callers may inline payload at top-level.
                state_events.apply_event(self, str(event_type), {"zone": event.get("zone")})

        # 3. Future: Update global stats/counters based on event type?
        # e.g. if event.type == "died", self.inc_counter("total_kills")


# What one game session leaves on the window, outside the game state (C-06): the HUD's shown-once hints and toasts
# (the hints' first store is a game-state flag, this their fallback) and the demo's hints. Read where they are set,
# engine/ui_overlays/hud.py and demo_complete_overlay.py. And an older save's load still waiting for its room (S4-D1:
# engine/savegame.py apply_savegame_to_window): a New Game must not land in that room, at that spot.
_SESSION_ATTRS = (
    "_mesh_pending_savegame_scene_path", "_mesh_pending_savegame_player_pos",
    "_mesh_auto_opened_quest_log", "_mesh_hint_shown_quest_log", "_mesh_hint_shown_controls",
    "_mesh_boss_toast_seen", "_mesh_boss_toast_scene_id", "_mesh_boss_reward_pending",
    "_mesh_demo_complete_endcap_seen", "_mesh_demo_interior_hint_shown", "_mesh_demo_interior_hint_start_time",
    "_mesh_demo_interior_hint_remaining", "_mesh_demo_interior_hint_started",
)


def reset_session(window: Any) -> None:
    """A new game session: New Game (both main menus), another project, Studio's Play and Stop. A clean game state
    (``replace_state({})``: flags, counters, values, quests restarted, not over) and none of the last session's
    window state: its shown-once hints and toasts, the events its room queued, a running cutscene, a scene fade, keys
    held down. (The new game's own events, its quests starting, are queued by ``replace_state`` and kept.)

    Continue and loading a save don't come here, by design: they load into the same session (``import_state``).
    Raises if the game state can't be replaced, with the game it found left as it was (its state and queued events);
    the caller refuses to start the session then (MAIN-001)."""
    if window is None:
        return
    queued = getattr(window, "_mesh_event_queue", None)
    if isinstance(queued, list):
        window._mesh_event_queue = []
    replaced = False
    try:
        controller: Any = getattr(window, "game_state_controller", None)
        if callable(getattr(controller, "replace_state", None)):
            controller.replace_state({})
        elif hasattr(getattr(controller, "state", None), "flags"):  # (a state holder without the controller's API)
            controller.state.flags = {}
        replaced = True
    finally:
        if not replaced and isinstance(queued, list):
            window._mesh_event_queue = queued
    if isinstance(queued, list):  # (the new game's own events: its room's load keeps them, S4-D4)
        window._mesh_session_events = list(window._mesh_event_queue)
    attrs = getattr(window, "__dict__", {})
    for name in _SESSION_ATTRS:
        attrs.pop(name, None)
    for owner, method in (("cutscene_controller", "stop"), ("transition_fade_overlay", "reset"),
                          ("input", "release_all"), ("player_hud", "clear_toasts")):  # (S4-D3: the last game's toasts)
        call = getattr(getattr(window, owner, None), method, None)
        if callable(call):
            call()
