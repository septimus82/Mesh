from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, cast
from unittest.mock import MagicMock

from engine.encounter_cost import encounter_tier, get_effective_encounter_cost
from engine.encounter_sets import get_theme_manager
from engine.encounter_spawns import encounter_rules, resolve_budgeted_spawns, room_encounter
from engine.path_norm import normalize_scene_path
from engine.prefabs import get_prefab_manager
from engine.scene_loader import SceneLoader
from engine.swallowed_exceptions import _log_swallow


@dataclass
class EncounterGroupReport:
    group_id: str
    budget: float
    spawn_count: int
    elite_count: int
    cost: float
    mini_boss_count: int = 0
    mini_boss_cost: float = 0.0
    mini_boss_cost_share: float = 0.0
    elite_cost: float = 0.0
    elite_cost_share: float = 0.0


@dataclass
class EncounterSceneReport:
    scene_path: str
    difficulty: str
    encounter_budget: float
    boss_budget_reserve: float
    elite_cap: int | None
    allow_elites: bool
    encounter_layout: str
    encounter_seed: int
    total_spawn_cost: float
    spawn_count: int
    elite_count: int
    boss_guard_heuristic: bool
    encounter_preset_id: str | None = None
    mini_boss_cap: int | None = None
    allow_mini_bosses: bool | None = None
    effective_mini_boss_cap: int | None = None
    effective_allow_mini_bosses: bool = True
    elite_cost: float = 0.0
    elite_cost_share: float = 0.0
    mini_boss_count: int = 0
    mini_boss_cost: float = 0.0
    mini_boss_cost_share: float = 0.0
    groups: List[EncounterGroupReport] = field(default_factory=list)


@dataclass
class EncounterReport:
    schema_version: int = 1
    scenes: List[EncounterSceneReport] = field(default_factory=list)


class HeadlessSceneController:
    def __init__(self, profiles: Dict[str, float]):
        # Mock window and config
        self.window = MagicMock()
        self.window.engine_config = MagicMock()
        self.window.engine_config.encounter_budget_profiles = profiles
        self.current_scene_path = ""
        # We don't need layers or sprites for this report
        self.layers: Dict[str, Any] = {}

    def resolve_spawns(self, scene_data: Dict[str, Any]) -> None:
        settings = scene_data.get("settings", {})
        found = room_encounter(settings, get_theme_manager)
        if found is not None and settings.get("use_theme_spawns") and found[0].enemy_prefab_ids:
            self._resolve_budgeted_spawns(scene_data, *found)

    def _resolve_budgeted_spawns(self, scene_data: Dict[str, Any], encounter_set: Any, theme: Any) -> None:
        resolve_budgeted_spawns(
            scene_data, encounter_set, theme,
            scene_path=self.current_scene_path,
            find_preset=_find_preset,
            profiles=lambda: self.window.engine_config.encounter_budget_profiles,
            prefabs=get_prefab_manager,
        )


def _find_preset(preset_id: str) -> dict[str, Any] | None:
    return get_theme_manager().get_encounter_preset(preset_id)


def generate_encounter_report(
    scene_paths: List[str],
    difficulties: List[str] | None = None,
    theme_filter: List[str] | None = None,
    only_dungeons: bool = False
) -> EncounterReport:
    if difficulties is None:
        difficulties = ["easy", "normal", "hard"]

    # We need to know the profiles to set up the controller
    # In a real run, these come from config.py or config.json
    # For now, we'll assume standard defaults if not loaded,
    # but ideally we should load them from the actual config.
    # Let's try to load from engine.config if available, or default.

    # We can't easily instantiate EngineConfig without a lot of context,
    # but we can check if there's a way to get defaults.
    # For this report, we will assume the standard multipliers:
    # easy: 0.5, normal: 1.0, hard: 1.5 (or whatever is in config.json)

    # Actually, we should load config.json to be accurate.
    config_path = Path("config.json")
    profiles = {"easy": 0.5, "normal": 1.0, "hard": 1.5}  # Fallback
    if config_path.exists():
        try:
            with open(config_path, "r") as f:
                data = json.load(f)
                if "encounter_budget_profiles" in data:
                    profiles = data["encounter_budget_profiles"]
        except Exception as exc:  # noqa: BLE001  # REASON: broken budget profile config should log once and fall back to default encounter profiles
            _log_swallow("ENCR-002", "engine/encounter_report.py blanket swallow", once=True)
            if not getattr(generate_encounter_report, "_mesh_profile_load_error_logged", False):
                print(f"[Mesh][EncounterReport] ERROR loading encounter budget profiles: {exc}")
                setattr(generate_encounter_report, "_mesh_profile_load_error_logged", True)

    report = EncounterReport()
    loader = SceneLoader()

    # Sort paths for stability
    scene_paths = sorted(scene_paths)

    for path in scene_paths:
        if not os.path.exists(path):
            continue

        try:
            # Load raw scene data
            original_scene_data = loader.load_scene(path)
        except Exception as e:
            _log_swallow("ENCR-003", "engine/encounter_report.py blanket swallow", once=True)
            print(f"Failed to load {path}: {e}")
            continue

        settings = original_scene_data.get("settings", {})

        # Filter by dungeon/theme
        if only_dungeons:
            # Heuristic: dungeons usually have "dungeon" in path or type
            # Or check if it has encounter settings
            if "dungeon" not in path.lower() and settings.get("type") != "dungeon":
                continue

        theme_id = settings.get("region_theme")
        if theme_filter and theme_id not in theme_filter:
            continue

        # Skip if no encounter logic would run
        if not settings.get("use_theme_spawns"):
            continue

        for difficulty in difficulties:
            # Deep copy scene data to avoid pollution between difficulties
            scene_data = json.loads(json.dumps(original_scene_data))
            scene_settings = scene_data.get("settings", {})

            # Apply difficulty override
            scene_settings["encounter_budget_profile"] = difficulty

            # Run simulation
            controller = HeadlessSceneController(profiles)
            controller.current_scene_path = path

            # This modifies scene_data in-place
            controller.resolve_spawns(scene_data)

            # Collect stats
            stats = _extract_stats(scene_data, path, difficulty, controller)
            report.scenes.append(stats)

    return report


def _extract_stats(scene_data: Dict[str, Any], path: str, difficulty: str, controller: HeadlessSceneController) -> EncounterSceneReport:
    settings = scene_data.get("settings", {})
    entities = scene_data.get("entities", [])

    rules = encounter_rules(settings, _find_preset)

    total_cost = 0.0
    spawn_count = 0
    elite_count = 0
    mini_boss_count = 0
    mini_boss_cost = 0.0
    elite_cost = 0.0

    groups: Dict[str, EncounterGroupReport] = {}

    # We need to know the cost of prefabs.
    # The SceneController logic resolves prefabs but doesn't explicitly store cost on the entity
    # unless we look up the prefab again.
    # However, _resolve_budgeted_spawns replaces placeholders with actual prefabs.

    pm = get_prefab_manager()

    for entity in entities:
        # Check if this was a spawned entity (or pre-existing one that counts?)
        # The report asks for "spawn_count", implying things that were resolved.
        # But _resolve_budgeted_spawns modifies existing placeholders.
        # So we look for entities that are NOT placeholders anymore.

        # We can check if it has an 'encounter_group' tag, which placeholders usually have.
        group_id = entity.get("encounter_group", "default")

        prefab_id = entity.get("prefab_id")
        if not prefab_id:
            continue

        # If it's still a placeholder, it wasn't spawned (maybe budget ran out)
        if prefab_id == "theme_enemy_placeholder":
            continue

        # Resolve prefab (respect variant_id if present) to get tier-aware cost.
        variant_id = entity.get("variant_id")
        prefab = pm.resolve_with_variant(prefab_id, variant_id) if variant_id else pm.get_prefab(prefab_id)
        if not prefab:
            continue

        tags = prefab.get("tags", []) if isinstance(prefab, dict) else []
        if "enemy" not in tags and "boss" not in tags:
            # Might be a prop, ignore?
            # The prompt implies we are analyzing the result of spawn resolution.
            # If the placeholder turned into a crate, does it count?
            # Usually encounter logic spawns enemies.
            pass

        cost = float(get_effective_encounter_cost(prefab, default=1.0))
        tier = encounter_tier(prefab)
        is_mini_boss, is_elite = tier == "mini_boss", tier == "elite"

        # Update totals
        total_cost += cost
        spawn_count += 1
        if is_elite:
            elite_count += 1
            elite_cost += cost
        if is_mini_boss:
            mini_boss_count += 1
            mini_boss_cost += cost

        # Update group stats
        if group_id not in groups:
            groups[group_id] = EncounterGroupReport(
                group_id=group_id,
                budget=0.0,  # We'll fill this later if possible, or infer
                spawn_count=0,
                elite_count=0,
                cost=0.0
            )

        groups[group_id].spawn_count += 1
        groups[group_id].cost += cost
        if is_elite:
            groups[group_id].elite_count += 1
            groups[group_id].elite_cost += cost
        if is_mini_boss:
            groups[group_id].mini_boss_count += 1
            groups[group_id].mini_boss_cost += cost

    # Fill in budget info from settings
    base_budget = float(rules.budget or 0.0)

    # We need to calculate the effective budget per group to report it accurately
    # This logic duplicates some of _resolve_budgeted_spawns but is needed for reporting
    # unless we capture it during resolution.
    # For now, we'll just report the configured budgets.
    group_budgets = settings.get("encounter_group_budgets", {})

    # Update group objects with configured budgets
    # Note: This doesn't account for the multiplier!
    multiplier = controller.window.engine_config.encounter_budget_profiles.get(difficulty, 1.0)

    for g_id, g_report in groups.items():
        raw_budget = group_budgets.get(g_id, base_budget)
        g_report.budget = float(raw_budget) * multiplier
        if g_report.cost > 0.0:
            g_report.mini_boss_cost_share = g_report.mini_boss_cost / g_report.cost
            g_report.elite_cost_share = g_report.elite_cost / g_report.cost

    # Boss guard heuristic check
    # If boss_budget_reserve > 0 and we have a boss_guard group
    boss_reserve = float(rules.boss_reserve or 0.0)
    boss_guard_heuristic = False
    if boss_reserve > 0 and "boss_guard" in groups:
        boss_guard_heuristic = True

    # Seed
    seed_val = settings.get("encounter_seed")
    if seed_val is None:
        seed_val = int(hashlib.sha256(path.encode('utf-8')).hexdigest(), 16)

    mini_boss_cost_share = (mini_boss_cost / total_cost) if total_cost > 0.0 else 0.0
    elite_cost_share = (elite_cost / total_cost) if total_cost > 0.0 else 0.0

    elite_cap = int(rules.elite_cap) if rules.elite_cap is not None else None
    mini_boss_cap = int(rules.mini_boss_cap) if rules.mini_boss_cap is not None else None
    allow_mini_bosses = bool(rules.allow_mini_bosses) if rules.allow_mini_bosses is not None else None

    return EncounterSceneReport(
        scene_path=path,
        difficulty=difficulty,
        encounter_budget=base_budget * multiplier,
        boss_budget_reserve=boss_reserve,
        elite_cap=elite_cap,
        allow_elites=rules.allow_elites,
        encounter_layout=settings.get("encounter_layout", ""),
        encounter_seed=seed_val,
        total_spawn_cost=total_cost,
        spawn_count=spawn_count,
        elite_count=elite_count,
        mini_boss_count=mini_boss_count,
        mini_boss_cost=mini_boss_cost,
        mini_boss_cost_share=mini_boss_cost_share,
        boss_guard_heuristic=boss_guard_heuristic,
        encounter_preset_id=rules.preset_id,
        mini_boss_cap=mini_boss_cap,
        allow_mini_bosses=allow_mini_bosses,
        effective_mini_boss_cap=mini_boss_cap if mini_boss_cap is not None else elite_cap,
        effective_allow_mini_bosses=allow_mini_bosses if allow_mini_bosses is not None else rules.allow_elites,
        elite_cost=elite_cost,
        elite_cost_share=elite_cost_share,
        groups=sorted(groups.values(), key=lambda g: g.group_id)
    )


def compute_current_scene_encounter_report(scene_controller: Any) -> EncounterSceneReport | None:
    """
    Build an EncounterSceneReport for the currently loaded scene (post spawn-resolution).

    Tooling/UI helper: reuses the existing EncounterSceneReport structure and extraction logic.
    """
    if scene_controller is None:
        return None
    scene_data = getattr(scene_controller, "loaded_scene_data", None)
    if not isinstance(scene_data, dict):
        return None
    scene_path = getattr(scene_controller, "current_scene_path", None)
    if not isinstance(scene_path, str) or not scene_path.strip():
        return None
    settings = scene_data.get("settings", {})
    profile = settings.get("encounter_budget_profile") if isinstance(settings, dict) else None
    difficulty = str(profile).strip() if isinstance(profile, str) and profile.strip() else "normal"
    try:
        return _extract_stats(scene_data, scene_path, difficulty, cast(HeadlessSceneController, scene_controller))
    except Exception:  # noqa: BLE001  # REASON: scene stat extraction is best-effort and should not abort encounter report generation
        _log_swallow("ENCR-005", "engine/encounter_report.py blanket swallow", once=True)
        return None


def encounter_report_to_audit_payload(report: EncounterReport | list[EncounterSceneReport]) -> dict[str, Any]:
    scenes = report.scenes if isinstance(report, EncounterReport) else list(report)

    def _sort_key(s: EncounterSceneReport) -> tuple[str, str]:
        return (
            normalize_scene_path(str(getattr(s, "scene_path", "") or "")),
            str(getattr(s, "difficulty", "") or ""),
        )

    lines: list[str] = []
    for scene in sorted(scenes, key=_sort_key):
        scene_path = normalize_scene_path(str(scene.scene_path))
        difficulty = str(scene.difficulty)
        preset = scene.encounter_preset_id if getattr(scene, "encounter_preset_id", None) else "-"

        budget = float(scene.encounter_budget)
        reserve = float(scene.boss_budget_reserve)

        elite_cap = getattr(scene, "elite_cap", None)
        elite_cap_str = "-" if elite_cap is None else str(int(elite_cap))

        mb_cap = getattr(scene, "mini_boss_cap", None)
        if mb_cap is None:
            mb_cap_display = f"->elite({elite_cap_str})"
        else:
            mb_cap_display = str(int(mb_cap))

        allow_elites = bool(scene.allow_elites)
        allow_elites_display = "Y" if allow_elites else "N"

        allow_mb = getattr(scene, "allow_mini_bosses", None)
        if allow_mb is None:
            mb_allow_display = f"->elites({allow_elites_display})"
        else:
            mb_allow_display = "Y" if bool(allow_mb) else "N"

        spawn_count = int(scene.spawn_count)
        elite_count = int(scene.elite_count)
        mini_count = int(getattr(scene, "mini_boss_count", 0))

        total_cost = float(scene.total_spawn_cost)
        elite_share = float(getattr(scene, "elite_cost_share", 0.0))
        mini_share = float(getattr(scene, "mini_boss_cost_share", 0.0))

        line = (
            f"{scene_path} | diff={difficulty} preset={preset} | budget={budget:.2f} reserve={reserve:.2f} | "
            f"caps e={elite_cap_str} mb={mb_cap_display} | allow e={allow_elites_display} mb={mb_allow_display} | "
            f"spawns={spawn_count} elite={elite_count} mini={mini_count} | cost={total_cost:.2f} "
            f"shares e={elite_share:.4f} mb={mini_share:.4f}"
        )
        lines.append(line)

    return {"ok": True, "scene_count": len(lines), "lines": lines}


def encounter_report_to_compact_payload(report: EncounterReport | list[EncounterSceneReport]) -> dict[str, Any]:
    scenes = report.scenes if isinstance(report, EncounterReport) else list(report)

    def _sort_key(s: EncounterSceneReport) -> tuple[str, str]:
        return (
            normalize_scene_path(str(getattr(s, "scene_path", "") or "")),
            str(getattr(s, "difficulty", "") or ""),
        )

    rows: list[dict[str, Any]] = []
    for scene in sorted(scenes, key=_sort_key):
        rows.append(
            {
                "scene_path": normalize_scene_path(str(scene.scene_path)),
                "difficulty": str(scene.difficulty),
                "encounter_preset_id": scene.encounter_preset_id,
                "encounter_budget": float(scene.encounter_budget),
                "boss_budget_reserve": float(scene.boss_budget_reserve),
                "elite_cap": scene.elite_cap,
                "mini_boss_cap": scene.mini_boss_cap,
                "allow_elites": bool(scene.allow_elites),
                "allow_mini_bosses": scene.allow_mini_bosses,
                "spawn_count": int(scene.spawn_count),
                "elite_count": int(scene.elite_count),
                "mini_boss_count": int(getattr(scene, "mini_boss_count", 0)),
                "total_spawn_cost": float(scene.total_spawn_cost),
                "elite_cost_share": float(getattr(scene, "elite_cost_share", 0.0)),
                "mini_boss_cost_share": float(getattr(scene, "mini_boss_cost_share", 0.0)),
            }
        )

    return {"ok": True, "scene_count": len(rows), "rows": rows}


def encounter_report_to_headroom_payload(report: EncounterReport | list[EncounterSceneReport]) -> dict[str, Any]:
    scenes = report.scenes if isinstance(report, EncounterReport) else list(report)

    def _sort_key(s: EncounterSceneReport) -> tuple[str, str]:
        return (
            normalize_scene_path(str(getattr(s, "scene_path", "") or "")),
            str(getattr(s, "difficulty", "") or ""),
        )

    rows: list[dict[str, Any]] = []
    for scene in sorted(scenes, key=_sort_key):
        scene_path = normalize_scene_path(str(scene.scene_path))
        difficulty = str(scene.difficulty)
        budget = float(scene.encounter_budget)
        reserve = float(scene.boss_budget_reserve)
        effective_budget = max(budget - reserve, 0.0)

        total_cost = float(scene.total_spawn_cost)
        headroom = float(effective_budget - total_cost)
        utilization = float(total_cost / max(effective_budget, 0.01))

        rows.append(
            {
                "scene_path": scene_path,
                "difficulty": difficulty,
                "budget": budget,
                "reserve": reserve,
                "effective_budget": effective_budget,
                "total_spawn_cost": total_cost,
                "headroom": headroom,
                "utilization": utilization,
            }
        )

    return {"ok": True, "scene_count": len(rows), "rows": rows}
