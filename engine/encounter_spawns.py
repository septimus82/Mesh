"""Which enemies a room's theme placeholders become: the one resolver, for the game (``SceneController``) and for the
encounter report (``mesh encounter-report``), so the report shows what the game spawns.

A placeholder is an entity with the prefab ``theme_enemy_placeholder``. A room with a budget (its own, a preset's or a
group's) is resolved within it; a room without one picks freely (``resolve_legacy_spawns``). The same scene path and
settings always give the same enemies. Callers pass the managers in: this module loads nothing.
"""

from __future__ import annotations

import hashlib
import random
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from .encounter_cost import encounter_tier, get_effective_encounter_cost
from .swallowed_exceptions import _log_swallow

PLACEHOLDER = "theme_enemy_placeholder"


@dataclass(frozen=True)
class EncounterRules:
    """A room's encounter settings, each the room's own or else its preset's. ``None``: neither says."""

    preset_id: str | None  # the preset that was found
    budget: Any
    boss_reserve: Any
    elite_cap: Any
    allow_elites: bool
    mini_boss_cap: Any  # None: the elite cap counts for mini bosses too
    allow_mini_bosses: Any  # None: as elites


def encounter_rules(settings: Mapping[str, Any], find_preset: Callable[[str], dict | None]) -> EncounterRules:
    """``find_preset``: the theme manager's ``get_encounter_preset``. A room names its preset in ``encounter_preset_id``,
    else its budget profile's name is one."""
    preset_id = _text(settings.get("encounter_preset_id")) or _text(settings.get("encounter_budget_profile"))
    preset: dict | None = None
    if preset_id:
        try:
            preset = find_preset(preset_id)
        except Exception:  # (a broken preset file leaves the room its own settings)
            _log_swallow("ENSP-001", f"encounter preset '{preset_id}' can't be looked up")

    def value(key: str) -> Any:
        own = settings.get(key)
        return own if own is not None or preset is None else preset.get(key)

    allow_elites = value("allow_elites")
    return EncounterRules(
        preset_id=preset_id if preset is not None else None,
        budget=value("encounter_budget"),
        boss_reserve=value("boss_budget_reserve"),
        elite_cap=value("elite_cap"),
        allow_elites=True if allow_elites is None else bool(allow_elites),
        mini_boss_cap=value("mini_boss_cap"),
        allow_mini_bosses=value("allow_mini_bosses"),
    )


def budget_multiplier(settings: Mapping[str, Any], profiles: Callable[[], Mapping[str, float] | None]) -> float:
    """What the room's budgets are multiplied by: its profile's number in the config's table, else 1."""
    profile = settings.get("encounter_budget_profile")
    return (profiles() or {}).get(profile, 1.0) if profile else 1.0


def group_budget(settings: Mapping[str, Any], rules: EncounterRules, group: str) -> float:
    """The group's own budget, else the room's, before the multiplier and the boss reserve."""
    own = settings.get("encounter_group_budgets", {}).get(group)
    if own is None:
        own = rules.budget if rules.budget is not None else 0.0
    return float(own)


def _text(value: Any) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def room_encounter(settings: Mapping[str, Any], themes: Callable[[], Any]) -> tuple[Any, Any] | None:
    """The room's (encounter set, theme): the set it names, else its theme's. None: no theme, or neither has one."""
    theme_id = settings.get("region_theme")
    if not theme_id:
        return None
    manager = themes()
    theme = manager.get_theme(theme_id)
    if not theme:
        return None
    set_id = settings.get("encounter_set_id")
    encounter_set = manager.get_encounter_set(set_id) if set_id else manager.resolve_encounter_set_for_theme(theme_id)
    return (encounter_set, theme) if encounter_set else None


def resolve_legacy_spawns(scene_data: dict[str, Any], encounter_set: Any, theme: Any, *, scene_path: str | None) -> None:
    """No budget: each placeholder becomes any enemy of the set."""
    rng = random.Random(sum(ord(c) for c in scene_path) if scene_path else 0)
    variant_id = encounter_set.variant_id or theme.default_variant_id

    for entity in scene_data.get("entities", []):
        if entity.get("prefab_id") != PLACEHOLDER:
            continue
        chosen = rng.choice(encounter_set.enemy_prefab_ids)
        if isinstance(chosen, dict):
            pid = _text(chosen.get("prefab_id"))
            if pid is None:
                continue
            entity["prefab_id"] = pid
            own_variant = _text(chosen.get("variant_id"))
            if "variant_id" not in entity and own_variant:
                entity["variant_id"] = own_variant
        else:
            entity["prefab_id"] = chosen
        if encounter_set.drop_table_id and "drop_table_id" not in entity:
            entity["drop_table_id"] = encounter_set.drop_table_id
        if variant_id and "variant_id" not in entity:
            entity["variant_id"] = variant_id


@dataclass(frozen=True)
class _Candidate:
    pid: str
    variant_id: str | None
    cost: float
    is_mini_boss: bool
    is_elite: bool


def _candidates(encounter_set: Any, default_variant_id: Any, prefabs: Any) -> list[_Candidate]:
    """The set's enemies with their cost and tier, cheapest first."""
    out: list[_Candidate] = []
    for entry in encounter_set.enemy_prefab_ids:
        own_variant = _text(entry.get("variant_id")) if isinstance(entry, dict) else None
        pid = _text(entry.get("prefab_id") if isinstance(entry, dict) else entry)
        if pid is None:
            continue
        variant_id = own_variant or default_variant_id
        data = prefabs.resolve_with_variant(pid, variant_id) if variant_id else prefabs.get_prefab(pid)
        if data:
            tier = encounter_tier(data)
            out.append(_Candidate(
                pid=pid,
                variant_id=own_variant,
                cost=float(get_effective_encounter_cost(data, default=1.0)),
                is_mini_boss=tier == "mini_boss",
                is_elite=tier == "elite",
            ))
    return sorted(out, key=lambda c: c.cost)


def resolve_budgeted_spawns(
    scene_data: dict[str, Any],
    encounter_set: Any,
    theme: Any,
    *,
    scene_path: str | None,
    find_preset: Callable[[str], dict | None],
    profiles: Callable[[], Mapping[str, float] | None],
    prefabs: Callable[[], Any],
) -> None:
    """Replace the room's placeholders, group by group, with enemies its budget pays for; a placeholder it can't pay for
    is removed (each group gets at least one). ``profiles``: the config's budget multiplier per difficulty."""
    settings = scene_data.get("settings", {})
    rules = encounter_rules(settings, find_preset)
    if rules.budget is None and not settings.get("encounter_group_budgets", {}):
        resolve_legacy_spawns(scene_data, encounter_set, theme, scene_path=scene_path)
        return

    profile = settings.get("encounter_budget_profile")
    multiplier = budget_multiplier(settings, profiles)
    boss_reserve = float(rules.boss_reserve or 0.0)
    group_elite_caps = settings.get("encounter_group_elite_caps", {})
    group_allow_elites = settings.get("encounter_group_allow_elites", {})

    seed = settings.get("encounter_seed")
    if seed is None and scene_path:
        seed = int(hashlib.sha256(scene_path.encode("utf-8")).hexdigest(), 16)
    rng = random.Random(seed)

    entities = scene_data.get("entities", [])
    spots: dict[str, list[int]] = {}
    for idx, entity in enumerate(entities):
        if entity.get("prefab_id") == PLACEHOLDER:
            spots.setdefault(entity.get("encounter_group", "default"), []).append(idx)
    if not spots:
        return

    groups = sorted(spots)  # (a fixed order: the random stream is shared)
    for group in groups:
        rng.shuffle(spots[group])

    budgets = {group: group_budget(settings, rules, group) * multiplier for group in groups}
    if boss_reserve > 0:
        target = "boss_guard" if "boss_guard" in spots else "default"
        if target in budgets:
            budgets[target] -= boss_reserve

    # theme_spawn_variant_id: the room's variant for its themed enemies (variant_id is its older name).
    room_variant_id = settings.get("theme_spawn_variant_id")
    if room_variant_id is None:
        room_variant_id = settings.get("variant_id")
    default_variant_id = room_variant_id or encounter_set.variant_id or theme.default_variant_id
    all_candidates = _candidates(encounter_set, default_variant_id, prefabs())
    if not all_candidates:
        return

    unspawned: list[int] = []
    for group in groups:
        budget = budgets[group]
        elite_cap = group_elite_caps.get(group, rules.elite_cap)
        allow_elites = group_allow_elites.get(group, rules.allow_elites)
        if group == "boss_guard" and profile != "hard" and group not in group_allow_elites:
            allow_elites = False  # (a boss's guards stay ordinary below "hard", unless the room says otherwise)
        allow_mini_bosses = rules.allow_mini_bosses if rules.allow_mini_bosses is not None else allow_elites

        candidates = [c for c in all_candidates
                      if not ((c.is_elite and not allow_elites) or (c.is_mini_boss and not allow_mini_bosses))]
        if not candidates:
            unspawned.extend(spots[group])
            continue

        elites = mini_bosses = spawned = 0

        def capped(c: _Candidate, cap: Any = elite_cap) -> bool:
            if c.is_mini_boss and rules.mini_boss_cap is not None:
                return bool(mini_bosses >= rules.mini_boss_cap)
            return (c.is_elite or c.is_mini_boss) and cap is not None and elites >= cap

        for idx in spots[group]:
            affordable = [c for c in candidates if c.cost <= budget and not capped(c)]
            if affordable:
                chosen = rng.choice(affordable)
            elif spawned == 0:  # at least one per group: the cheapest
                chosen = ([c for c in candidates if not capped(c)] or candidates)[0]
            else:
                unspawned.append(idx)
                continue

            entity = entities[idx]
            entity["prefab_id"] = chosen.pid
            if encounter_set.drop_table_id and "drop_table_id" not in entity:
                entity["drop_table_id"] = encounter_set.drop_table_id
            variant_id = chosen.variant_id or default_variant_id
            if variant_id and "variant_id" not in entity:
                entity["variant_id"] = variant_id

            budget -= chosen.cost
            spawned += 1
            if chosen.is_mini_boss and rules.mini_boss_cap is not None:
                mini_bosses += 1
            elif chosen.is_elite or chosen.is_mini_boss:
                elites += 1

    for idx in sorted(unspawned, reverse=True):
        del entities[idx]
