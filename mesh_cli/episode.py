"""Episode replay-check command for deterministic playtest artifacts."""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import math
import re
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.diagnostics import Diagnostic, DiagnosticLevel
from engine.event_emit import emit_gameplay_event
from engine.logging_tools import suppress_stdout
from engine.persistence_io import (
    dumps_json_deterministic,
    write_json_atomic,
    write_text_atomic,
)
from engine.player_identity import find_player_sprite
from engine.project_context import working_in
from engine.provenance import get_provenance, provenance_to_dict
from engine.save_runtime.digest import compute_world_digest
from engine.save_runtime.normalize import normalize_save_payload
from engine.save_runtime.save_diagnostics import SaveDiagnosticsAggregator

from .replay_digest_projection import (
    project_event_for_digest as _project_event_for_digest,
)
from .replay_digest_projection import (
    project_final_state_for_digest as _project_final_state_for_digest,
)
from .replay_digest_projection import (
    project_world_digests_for_digest as _project_world_digests_for_digest,
)
from .replay_digest_projection import scope_quest_state

SCHEMA_VERSION = 1
DEFAULT_SEED = 123
# Most executions (run_1, run_2 and timing-only repeats) one replay-check may run to reach its tick-sample minimum.
MAX_TIMING_EXECUTIONS = 10
PREFIX_PATTERN = re.compile(r"^([a-z]+[0-9]+)_")

DEFAULT_PREFABS_PATH = Path("assets/prefabs.json")
DEFAULT_QUESTS_PATH = Path("assets/data/quests.json")
DEFAULT_DIALOGUES_PATH = Path("assets/data/dialogues.json")
DEFAULT_CUTSCENES_PATH = Path("cutscenes.json")


@dataclass(frozen=True, slots=True)
class RuntimeSpec:
    repo_root: Path
    scene_path: Path
    scene_rel: str
    script_path: Path
    script_rel: str
    out_dir: Path
    out_dir_rel: str
    seed: int
    episode_prefix: str
    quest_id: str | None
    intro_cutscene_id: str | None
    outro_cutscene_id: str | None
    prefabs_path: Path = DEFAULT_PREFABS_PATH
    quests_path: Path = DEFAULT_QUESTS_PATH
    dialogues_path: Path = DEFAULT_DIALOGUES_PATH
    cutscenes_path: Path = DEFAULT_CUTSCENES_PATH


@dataclass(slots=True)
class ReplayContext:
    spec: RuntimeSpec
    window: Any  # the hidden GameWindow the scene is loaded in (tooling.replay_window)
    tap: Any  # tooling.replay_window.EventTap: the events on window.event_bus, in order
    slots: Any  # tooling.replay_window.SaveSlots: the game's SaveManager on a private folder
    player_entity_id: str = ""
    quest_baseline: dict[str, Any] = field(default_factory=dict)  # the game's quest state before the replay touched it


@dataclass(frozen=True, slots=True)
class ParsedAction:
    tick: int
    index: int
    data: dict[str, Any]


@dataclass(slots=True)
class ReplayRunResult:
    ok: bool
    error: str | None
    events: list[dict[str, Any]]
    digests: list[dict[str, Any]]
    snapshots: list[dict[str, Any]]
    final_state_bundle: dict[str, Any]
    save_actions: int
    restore_actions: int
    tick_ms_list: list[float]
    total_ms: float
    tick_ms_p50: float
    tick_ms_p95: float
    tick_ms_max: float
    save_restore_diagnostics: dict[str, Any]
    # #612: report-only per-tick breakdown (never judged, never replay state); see _run_replay_once.
    tick_details: list[dict[str, Any]] = field(default_factory=list)
    saves: list[dict[str, Any]] = field(default_factory=list)  # timing only: how long each save held the game


def register(subparsers: argparse._SubParsersAction) -> None:
    episode_parser = subparsers.add_parser(
        "episode",
        help="Episode tooling commands",
        description="Deterministic episode replay checks",
    )
    episode_subparsers = episode_parser.add_subparsers(dest="episode_command", help="Episode subcommand")

    replay_parser = episode_subparsers.add_parser(
        "replay-check",
        help="Run deterministic replay-check for an episode scene",
        description=(
            "Loads an episode scene, executes scripted actions on a deterministic dt schedule, "
            "captures events/digests/state snapshots, and verifies run-to-run determinism."
        ),
    )
    replay_parser.add_argument("--scene", required=True, help="Episode scene file path")
    replay_parser.add_argument("--script", required=True, help="Replay script JSON path")
    replay_parser.add_argument("--out-dir", required=True, help="Output artifacts directory")
    replay_parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help=f"Deterministic seed (default: {DEFAULT_SEED})")
    replay_parser.add_argument("--json", action="store_true", dest="episode_json", help="Print report JSON to stdout")
    replay_parser.add_argument("--quiet", action="store_true", help="Suppress non-essential stdout")


def handle(args: argparse.Namespace) -> int:
    subcommand = getattr(args, "episode_command", None)
    if subcommand == "replay-check":
        return _handle_replay_check(args)
    print("[Mesh][Episode] Error: missing episode subcommand")
    return 2


def _handle_replay_check(args: argparse.Namespace) -> int:
    quiet = bool(getattr(args, "quiet", False))
    json_stdout = bool(getattr(args, "episode_json", False))
    seed = int(getattr(args, "seed", DEFAULT_SEED))

    try:
        repo_root = _get_repo_root()
        scene_path = _resolve_scene_path(str(getattr(args, "scene", "") or "").strip(), repo_root)
        script_path = _resolve_script_path(str(getattr(args, "script", "") or "").strip(), repo_root)
        out_dir = _resolve_output_dir(str(getattr(args, "out_dir", "") or "").strip(), repo_root)
        out_dir.mkdir(parents=True, exist_ok=True)
        script_payload = _load_json_file(script_path)
        if not isinstance(script_payload, dict):
            raise ValueError(f"Replay script must be a JSON object: {_rel_path(script_path, repo_root)}")

        scene_payload = _load_json_file(scene_path)
        if not isinstance(scene_payload, dict):
            raise ValueError(f"Scene file must be a JSON object: {_rel_path(scene_path, repo_root)}")

        prefabs_payload = _load_json_file(repo_root / DEFAULT_PREFABS_PATH)
        if not isinstance(prefabs_payload, list):
            raise ValueError(f"{DEFAULT_PREFABS_PATH.as_posix()} must be a JSON array")
        prefabs_map = _prefab_map(prefabs_payload)

        cutscenes_payload = _load_json_file(repo_root / DEFAULT_CUTSCENES_PATH)
        if not isinstance(cutscenes_payload, dict):
            raise ValueError(f"{DEFAULT_CUTSCENES_PATH.as_posix()} must be a JSON object")

        quests_payload = _load_json_file(repo_root / DEFAULT_QUESTS_PATH)
        if not isinstance(quests_payload, dict):
            raise ValueError(f"{DEFAULT_QUESTS_PATH.as_posix()} must be a JSON object")

        episode_prefix = _derive_episode_prefix(
            scene_payload=scene_payload,
            prefabs_map=prefabs_map,
            replay_payload=script_payload,
        )
        intro_cutscene_id, outro_cutscene_id = _detect_cutscene_ids(episode_prefix, cutscenes_payload)
        quest_id = _detect_quest_id(episode_prefix, quests_payload)

        spec = RuntimeSpec(
            repo_root=repo_root,
            scene_path=scene_path,
            scene_rel=_rel_path(scene_path, repo_root),
            script_path=script_path,
            script_rel=_rel_path(script_path, repo_root),
            out_dir=out_dir,
            out_dir_rel=_rel_path(out_dir, repo_root),
            seed=seed,
            episode_prefix=episode_prefix,
            quest_id=quest_id,
            intro_cutscene_id=intro_cutscene_id,
            outro_cutscene_id=outro_cutscene_id,
        )

        # Timing-only repeats (T-07): extra fresh executions when run_1 + run_2 give too few tick samples. Their
        # digests/events/final state must equal run_1's, but nothing from them is ever written as replay state.
        timing_min_samples = int(getattr(args, "timing_min_samples", 0) or 0)
        repeats_consistent = True
        # Every timed execution runs with the host process's existing heap frozen (#612).
        with _host_heap_frozen(), suppress_stdout():
            run_1 = _run_replay_once(spec, script_payload)
            run_2 = _run_replay_once(spec, script_payload) if run_1.ok else ReplayRunResult(
                ok=False,
                error="skipped: run_1 failed",
                events=[],
                digests=[],
                snapshots=[],
                final_state_bundle={},
                save_actions=0,
                restore_actions=0,
                tick_ms_list=[],
                total_ms=0.0,
                tick_ms_p50=0.0,
                tick_ms_p95=0.0,
                tick_ms_max=0.0,
                save_restore_diagnostics={"counts": {"total": 0, "errors": 0, "warnings": 0, "infos": 0}, "diagnostics": []},
            )
            timing_runs: list[ReplayRunResult] = [run_1, run_2]
            if timing_min_samples > 0 and run_1.ok and run_2.ok:
                while (
                    sum(len(r.tick_ms_list) for r in timing_runs) < timing_min_samples
                    and len(timing_runs) < MAX_TIMING_EXECUTIONS
                ):
                    repeat = _run_replay_once(spec, script_payload)
                    timing_runs.append(repeat)
                    if not (
                        repeat.ok
                        and repeat.digests == run_1.digests
                        and repeat.events == run_1.events
                        and repeat.final_state_bundle == run_1.final_state_bundle
                    ):
                        repeats_consistent = False
                        break
        pooled_timing = (
            pooled_timing_summary(
                [r.tick_ms_list for r in timing_runs],
                min_samples=timing_min_samples,
                tick_details=[r.tick_details for r in timing_runs],
            )
            if timing_min_samples > 0 and run_1.ok and run_2.ok
            else None
        )

        determinism = {
            "digests_match": run_1.ok and run_2.ok and run_1.digests == run_2.digests,
            "events_match": run_1.ok and run_2.ok and run_1.events == run_2.events,
            "final_state_match": run_1.ok and run_2.ok and run_1.final_state_bundle == run_2.final_state_bundle,
        }
        ok = run_1.ok and run_2.ok and all(bool(v) for v in determinism.values()) and repeats_consistent
        digest_triplet = {
            "expected_event_digest": "",
            "expected_world_digest": "",
            "expected_final_state_digest": "",
        }
        if run_1.ok:
            run_1_final_state_payload = {
                "schema_version": 1,
                "final_state": run_1.final_state_bundle,
                "snapshots": run_1.snapshots,
            }
            digest_triplet = _compute_replay_artifact_digest_triplet(
                events=run_1.events,
                world_digests=run_1.digests,
                final_state_payload=run_1_final_state_payload,
            )

        report = {
            "schema_version": SCHEMA_VERSION,
            "ok": ok,
            "seed": seed,
            "scene": spec.scene_rel,
            "script": spec.script_rel,
            "out_dir": spec.out_dir_rel,
            "episode": {
                "prefix": spec.episode_prefix,
                "quest_id": spec.quest_id,
                "intro_cutscene_id": spec.intro_cutscene_id,
                "outro_cutscene_id": spec.outro_cutscene_id,
            },
            "determinism": determinism,
            "run_1": _summarize_run(run_1),
            "run_2": _summarize_run(run_2),
            "expected_event_digest": digest_triplet["expected_event_digest"],
            "expected_world_digest": digest_triplet["expected_world_digest"],
            "expected_final_state_digest": digest_triplet["expected_final_state_digest"],
            "artifacts": {
                "report_json": "replay_report.json",
                "report_txt": "replay_report.txt",
                "events_ndjson": "events.ndjson",
                "digests_json": "digests.json",
                "final_state_bundle_json": "final_state_bundle.json",
                "timings_json": "timings.json",
                "save_restore_diagnostics_json": "save_restore_diagnostics.json",
                "save_restore_diagnostics_txt": "save_restore_diagnostics.txt",
            },
            "provenance": provenance_to_dict(get_provenance(deterministic=True)),
        }
        saves = saves_per_execution([r.saves for r in timing_runs])
        _write_replay_artifacts(out_dir=out_dir, report=report, run=run_1, pooled_timing=pooled_timing, saves=saves)

        if json_stdout:
            sys.stdout.write(dumps_json_deterministic(report))
            sys.stdout.write("\n")
        elif not quiet:
            print(_format_replay_report_text(report), end="")

        return 0 if ok else 1
    except ValueError as exc:
        print(f"[Mesh][Episode] ERROR: {exc}")
        return 2
    except Exception as exc:  # noqa: BLE001  # REASON: episode CLI should collapse unexpected runtime failures into a deterministic nonzero exit with context
        print(f"[Mesh][Episode] ERROR: {type(exc).__name__}: {exc}")
        return 1


def _get_repo_root() -> Path:
    try:
        from engine.repo_root import get_repo_root

        return get_repo_root(start=Path.cwd(), strict=True)
    except Exception:
        return Path.cwd().resolve()


def _resolve_scene_path(raw: str, repo_root: Path) -> Path:
    if not raw:
        raise ValueError("--scene is required")
    candidate = Path(raw)
    if not candidate.is_absolute():
        direct = repo_root / candidate
        scene_dir = repo_root / "scenes" / candidate
        if direct.exists():
            candidate = direct
        elif scene_dir.exists():
            candidate = scene_dir
        else:
            raise ValueError(f"scene not found: {raw}")
    if not candidate.exists() or not candidate.is_file():
        raise ValueError(f"scene not found: {raw}")
    return candidate.resolve()


def _resolve_script_path(raw: str, repo_root: Path) -> Path:
    if not raw:
        raise ValueError("--script is required")
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = (repo_root / candidate).resolve()
    if not candidate.exists() or not candidate.is_file():
        raise ValueError(f"script not found: {raw}")
    return candidate


def _resolve_output_dir(raw: str, repo_root: Path) -> Path:
    if not raw:
        raise ValueError("--out-dir is required")
    path = Path(raw)
    if not path.is_absolute():
        path = repo_root / path
    return path.resolve()


def _rel_path(path: Path, repo_root: Path) -> str:
    try:
        return path.resolve().relative_to(repo_root.resolve()).as_posix()
    except Exception:
        return path.name


def _load_json_file(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON at {path.as_posix()}: {exc}") from exc


def _prefab_map(prefabs: list[Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for entry in prefabs:
        if not isinstance(entry, dict):
            continue
        prefab_id = str(entry.get("id", "")).strip()
        if prefab_id:
            out[prefab_id] = entry
    return out


def _derive_episode_prefix(
    *,
    scene_payload: dict[str, Any],
    prefabs_map: dict[str, dict[str, Any]],
    replay_payload: dict[str, Any],
) -> str:
    counts: Counter[str] = Counter()

    for action in replay_payload.get("actions", []):
        if not isinstance(action, dict):
            continue
        if str(action.get("type", "")).strip() != "emit":
            continue
        event_name = str(action.get("event", action.get("event_type", ""))).strip()
        prefix = _event_prefix(event_name)
        if prefix:
            counts[prefix] += 1

    entities = scene_payload.get("entities", [])
    if isinstance(entities, list):
        for entity in entities:
            if not isinstance(entity, dict):
                continue
            merged_cfg = _merged_behaviour_configs(entity, prefabs_map)
            for behaviour_name, cfg in merged_cfg.items():
                if not isinstance(cfg, dict):
                    continue
                if behaviour_name == "TriggerVolume":
                    for key in ("on_enter_event", "on_exit_event"):
                        prefix = _event_prefix(str(cfg.get(key, "")).strip())
                        if prefix:
                            counts[prefix] += 1
                elif behaviour_name == "Interactable":
                    prefix = _event_prefix(str(cfg.get("interact_event", "")).strip())
                    if prefix:
                        counts[prefix] += 1
                elif behaviour_name == "ActionListRunner":
                    listen_events = cfg.get("listen_events", [])
                    if isinstance(listen_events, list):
                        for event_name in listen_events:
                            prefix = _event_prefix(str(event_name).strip())
                            if prefix:
                                counts[prefix] += 1
                    actions = cfg.get("actions", [])
                    if isinstance(actions, list):
                        for action in actions:
                            if not isinstance(action, dict):
                                continue
                            if str(action.get("type", "")).strip() != "emit_event":
                                continue
                            event_name = str(action.get("event_type", "")).strip()
                            prefix = _event_prefix(event_name)
                            if prefix:
                                counts[prefix] += 1

    if not counts:
        raise ValueError(
            "could not infer episode prefix; ensure scene or replay emits events like 'ep02_entered'"
        )

    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return ranked[0][0]


def _event_prefix(event_name: str) -> str | None:
    match = PREFIX_PATTERN.match(event_name)
    if match is None:
        return None
    return match.group(1)


def _detect_cutscene_ids(prefix: str, cutscenes_payload: dict[str, Any]) -> tuple[str | None, str | None]:
    cutscenes = cutscenes_payload.get("cutscenes", [])
    if not isinstance(cutscenes, list):
        return (None, None)
    ids = {
        str(entry.get("id", "")).strip()
        for entry in cutscenes
        if isinstance(entry, dict)
    }
    intro = f"{prefix}_intro"
    outro = f"{prefix}_outro"
    return (intro if intro in ids else None, outro if outro in ids else None)


def _detect_quest_id(prefix: str, quests_payload: dict[str, Any]) -> str | None:
    quests = quests_payload.get("quests", [])
    if not isinstance(quests, list):
        return None

    ranked: list[tuple[int, str]] = []
    for entry in quests:
        if not isinstance(entry, dict):
            continue
        quest_id = str(entry.get("id", "")).strip()
        if not quest_id:
            continue
        score = 0
        if prefix in quest_id:
            score += 1
        stages = entry.get("stages", [])
        if isinstance(stages, list):
            for stage in stages:
                if not isinstance(stage, dict):
                    continue
                for key in ("complete_on", "start_on"):
                    event_name = str(stage.get(key, "")).strip()
                    if event_name.startswith(f"{prefix}_"):
                        score += 3
                emitted = stage.get("emit_events_on_complete", [])
                if isinstance(emitted, list):
                    for emitted_event in emitted:
                        event_name = str(emitted_event).strip()
                        if event_name.startswith(f"{prefix}_"):
                            score += 1
        if score > 0:
            ranked.append((score, quest_id))

    if not ranked:
        return None
    ranked.sort(key=lambda item: (-item[0], item[1]))
    return ranked[0][1]


def _merged_behaviour_configs(entity: dict[str, Any], prefabs_map: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    prefab_id = str(entity.get("prefab_id", "")).strip()
    prefab = prefabs_map.get(prefab_id, {})
    prefab_entity = prefab.get("entity", {}) if isinstance(prefab, dict) else {}
    base_cfg = prefab_entity.get("behaviour_config", {}) if isinstance(prefab_entity, dict) else {}
    override_cfg = entity.get("behaviour_config", {})
    if not isinstance(base_cfg, dict):
        base_cfg = {}
    if not isinstance(override_cfg, dict):
        override_cfg = {}
    merged: dict[str, dict[str, Any]] = {}
    behaviour_names: list[str] = []
    raw_behaviours = prefab_entity.get("behaviours", []) if isinstance(prefab_entity, dict) else []
    if isinstance(raw_behaviours, list):
        behaviour_names.extend(str(name) for name in raw_behaviours)
    behaviour_names.extend(str(name) for name in override_cfg.keys())
    for behaviour_name in sorted(set(name for name in behaviour_names if name)):
        cfg: dict[str, Any] = {}
        base_value = base_cfg.get(behaviour_name, {})
        if isinstance(base_value, dict):
            cfg.update(base_value)
        override_value = override_cfg.get(behaviour_name, {})
        if isinstance(override_value, dict):
            cfg.update(override_value)
        merged[behaviour_name] = cfg
    return merged


def _unwrap_state_wrapper(value: Any) -> Any:
    if isinstance(value, dict):
        if set(value.keys()) == {"type", "state_version", "state"} and isinstance(value.get("state"), dict):
            return _unwrap_state_wrapper(value["state"])
        return {
            str(key): _unwrap_state_wrapper(value[key])
            for key in sorted(value.keys(), key=lambda item: str(item))
        }
    if isinstance(value, list):
        return [_unwrap_state_wrapper(item) for item in value]
    return value


def _build_context(spec: RuntimeSpec, *, start_quest: bool) -> ReplayContext:
    """The shipped game: a hidden GameWindow with the episode's scene loaded and, if it has one, its quest started."""
    from tooling.replay_window import EventTap, SaveSlots, hold_scene_changes, open_replay_window

    window = open_replay_window()
    hold_scene_changes(window)  # (the episode's replay stops at its own exit: the next episode has its own replay)
    tap = EventTap(window, root=spec.repo_root)
    slots = SaveSlots(window, tap)
    ctx = ReplayContext(spec=spec, window=window, tap=tap, slots=slots)
    window.load_scene(spec.scene_rel)
    player = find_player_sprite(window.scene_controller)  # (as the game finds its player)
    if player is None:
        raise ValueError(f"no player entity found in scene: {spec.scene_rel}")
    ctx.player_entity_id = str(getattr(player, "mesh_id", "") or "")
    ctx.quest_baseline = _quest_state(ctx)
    if start_quest and spec.quest_id:
        if not window.quest_manager.start_quest(spec.quest_id):
            raise ValueError(f"failed to start quest '{spec.quest_id}'")
    return ctx


def _close_context(ctx: ReplayContext) -> None:
    from tooling.replay_window import close_replay_window

    ctx.slots.close()
    close_replay_window(ctx.window)


def _sprites(ctx: ReplayContext) -> dict[str, Any]:
    """The room's entities by id (an entity without one is keyed by its name and place)."""
    found: dict[str, Any] = {}
    for sprite in ctx.window.scene_controller.all_sprites:
        key = str(getattr(sprite, "mesh_id", "") or "") or (
            f"{getattr(sprite, 'mesh_name', '')}@{round(float(sprite.center_x), 3)},{round(float(sprite.center_y), 3)}"
        )
        found[key] = sprite
    return found


def _behaviour_states(sprite: Any) -> dict[str, Any]:
    states: dict[str, Any] = {}
    for behaviour in getattr(sprite, "mesh_behaviours_runtime", None) or []:
        saveable = getattr(behaviour, "saveable_state", None)
        if callable(saveable):
            states[type(behaviour).__name__] = _unwrap_state_wrapper(saveable())
    return states


def _behaviours_of(sprite: Any, kind: str) -> list[Any]:
    return [b for b in getattr(sprite, "mesh_behaviours_runtime", None) or [] if type(b).__name__ == kind]


def _flags(ctx: ReplayContext) -> dict[str, Any]:
    return dict(sorted(ctx.window.game_state_controller.state.flags.items()))


def _scoped_quest_state(ctx: ReplayContext) -> dict[str, Any]:
    """Quest state as digested: the episode's own quest plus any quest the replay touched (R-1)."""
    declared = (ctx.spec.quest_id,) if ctx.spec.quest_id else ()
    return scope_quest_state(_quest_state(ctx), declared, ctx.quest_baseline)


def _quest_state(ctx: ReplayContext) -> dict[str, Any]:
    states = ctx.window.quest_manager.get_state_snapshot() or {}
    return {"quests": {qid: _unwrap_state_wrapper(states[qid]) for qid in sorted(states)}}


def _cutscene_state(ctx: ReplayContext) -> dict[str, Any]:
    controller = ctx.window.cutscene_controller
    active = controller.active
    return {
        "active": str(active.id) if active is not None else None,
        "step_index": int(controller.step_index),
        "step_elapsed": round(float(controller.step_elapsed), 6),
    }


def _dialogue_states(ctx: ReplayContext) -> dict[str, Any]:
    return {
        entity_id: states["DialogueRunnerBehaviour"]
        for entity_id, states in ((k, _behaviour_states(s)) for k, s in sorted(_sprites(ctx).items()))
        if "DialogueRunnerBehaviour" in states
    }


def _compute_digest(ctx: ReplayContext, frame: int) -> str:
    entities_payload: list[dict[str, Any]] = []
    for entity_id, sprite in sorted(_sprites(ctx).items()):
        entities_payload.append(
            {
                "entity_id": entity_id,
                "x": float(getattr(sprite, "center_x", 0.0)),
                "y": float(getattr(sprite, "center_y", 0.0)),
                "behaviour_state": _behaviour_states(sprite),
            }
        )

    entities_payload.append(
        {
            "entity_id": f"{ctx.spec.episode_prefix}_runtime_state",
            "x": 0.0,
            "y": 0.0,
            "behaviour_state": {
                "flags": _flags(ctx),
                "quest_state": _scoped_quest_state(ctx),
                "cutscenes": _cutscene_state(ctx),
                "events_so_far": len(ctx.tap.events),
            },
        }
    )
    return compute_world_digest(entities=entities_payload, quests=[], frame=frame)


def _build_state_snapshot(ctx: ReplayContext, *, frame: int, label: str, tick: int, dt: float) -> dict[str, Any]:
    return {
        "frame": frame,
        "label": label,
        "tick": tick,
        "dt": float(dt),
        "flags": _flags(ctx),
        "quest_state": _scoped_quest_state(ctx),
        "cutscenes": _cutscene_state(ctx),
        "dialogues": _dialogue_states(ctx),
    }


def _build_final_state_bundle(ctx: ReplayContext, *, seed: int, scene_rel: str, script_rel: str) -> dict[str, Any]:
    entities_payload: list[dict[str, Any]] = []
    for entity_id, sprite in sorted(_sprites(ctx).items()):
        entities_payload.append(
            {
                "entity_id": entity_id,
                "name": str(getattr(sprite, "mesh_name", "")),
                "x": float(getattr(sprite, "center_x", 0.0)),
                "y": float(getattr(sprite, "center_y", 0.0)),
                "behaviour_state": _behaviour_states(sprite),
            }
        )
    return {
        "schema_version": 1,
        "seed": seed,
        "scene": scene_rel,
        "script": script_rel,
        "episode_prefix": ctx.spec.episode_prefix,
        "quest_id": ctx.spec.quest_id,
        "flags": _flags(ctx),
        "quest_state": _scoped_quest_state(ctx),
        "cutscene_state": _cutscene_state(ctx),
        "dialogue_state": _dialogue_states(ctx),
        "entities": entities_payload,
        "event_log_count": len(ctx.tap.events),
    }


def _settle(ctx: ReplayContext) -> None:
    """Run zero-time frames until the game has said everything it is going to say (the old harness' drain)."""
    from tooling.replay_window import MAX_SETTLE_FRAMES

    for _ in range(MAX_SETTLE_FRAMES):
        before = len(ctx.tap.events)
        ctx.window.on_update(0.0)
        if len(ctx.tap.events) == before:
            return
    raise ValueError(f"the game kept sending events for {MAX_SETTLE_FRAMES} zero-time frames")


def _advance(ctx: ReplayContext, dt: float) -> None:
    ctx.window.on_update(float(dt))
    _settle(ctx)


def _resolve_entity(ctx: ReplayContext, identifier: str) -> Any:
    token = str(identifier or "").strip()
    if not token:
        raise ValueError("entity identifier is required")
    entities = _sprites(ctx)
    if token in entities:
        return entities[token]

    lower = token.lower()
    exact_matches = [
        entity
        for entity in entities.values()
        if str(getattr(entity, "mesh_id", "")).lower() == lower
        or str(getattr(entity, "mesh_name", "")).lower() == lower
    ]
    if len(exact_matches) == 1:
        return exact_matches[0]
    if len(exact_matches) > 1:
        ids = sorted(str(getattr(entity, "mesh_id", "")) for entity in exact_matches)
        raise ValueError(f"entity '{token}' is ambiguous among: {ids}")

    suffix_matches = [
        entity
        for entity in entities.values()
        if str(getattr(entity, "mesh_id", "")).lower().endswith(lower)
        or str(getattr(entity, "mesh_name", "")).lower().endswith(lower)
    ]
    if len(suffix_matches) == 1:
        return suffix_matches[0]
    if len(suffix_matches) > 1:
        ids = sorted(str(getattr(entity, "mesh_id", "")) for entity in suffix_matches)
        raise ValueError(f"entity suffix '{token}' is ambiguous among: {ids}")

    sample = sorted(entities.keys())[:8]
    raise ValueError(f"entity '{token}' not found (available: {sample})")


def _select_dialogue_runner(ctx: ReplayContext, action: dict[str, Any]) -> Any:
    entity_token = str(action.get("entity", "")).strip()
    if entity_token:
        runners = _behaviours_of(_resolve_entity(ctx, entity_token), "DialogueRunnerBehaviour")
        if not runners:
            raise ValueError(f"entity '{entity_token}' has no DialogueRunner")
        return runners[0]

    active = [
        runner
        for _, sprite in sorted(_sprites(ctx).items())
        for runner in _behaviours_of(sprite, "DialogueRunnerBehaviour")
        if bool(getattr(runner, "is_running", False))
    ]
    if active:
        return active[0]
    raise ValueError("no active dialogue runner")

def _sha256_payload(payload: Any) -> str:
    canonical = dumps_json_deterministic(payload, trailing_newline=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _replay_diagnostic(
    *,
    level: DiagnosticLevel,
    code: str,
    message: str,
    source: str,
    pointer: str,
    hint: str | None = None,
) -> Diagnostic:
    return Diagnostic(
        level=level,
        code=code,
        message=str(message),
        context={"pointer": str(pointer), "source": str(source)},
        hint=hint,
    )


def _compute_replay_artifact_digest_triplet(
    *,
    events: list[dict[str, Any]],
    world_digests: list[dict[str, Any]],
    final_state_payload: dict[str, Any],
) -> dict[str, str]:
    events_for_digest = [_project_event_for_digest(event) for event in events]
    world_for_digest = _project_world_digests_for_digest(world_digests)
    normalized_final_state_payload, _ = normalize_save_payload(
        final_state_payload,
        source="episode_replay/final_state_payload",
    )
    final_for_digest = _project_final_state_for_digest(normalized_final_state_payload)
    return {
        "expected_event_digest": _sha256_payload(events_for_digest),
        "expected_world_digest": _sha256_payload(world_for_digest),
        "expected_final_state_digest": _sha256_payload(final_for_digest),
    }



def _parse_replay_script(payload: dict[str, Any]) -> tuple[list[float], list[ParsedAction], int, int]:
    dt_schedule_raw = payload.get("dt_schedule")
    if not isinstance(dt_schedule_raw, list) or not dt_schedule_raw:
        raise ValueError("replay script must contain a non-empty 'dt_schedule' array")
    dt_schedule: list[float] = []
    for index, value in enumerate(dt_schedule_raw):
        try:
            dt = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"dt_schedule[{index}] must be numeric") from exc
        if dt < 0:
            raise ValueError(f"dt_schedule[{index}] must be >= 0")
        dt_schedule.append(dt)

    actions_raw = payload.get("actions", [])
    if not isinstance(actions_raw, list):
        raise ValueError("replay script 'actions' must be an array")
    actions: list[ParsedAction] = []
    save_actions = 0
    restore_actions = 0
    for index, raw in enumerate(actions_raw):
        if not isinstance(raw, dict):
            raise ValueError(f"actions[{index}] must be an object")
        tick_raw = raw.get("t")
        if not isinstance(tick_raw, int):
            raise ValueError(f"actions[{index}].t must be an integer tick index")
        if tick_raw < 0:
            raise ValueError(f"actions[{index}].t must be >= 0")
        if tick_raw >= len(dt_schedule):
            raise ValueError(
                f"actions[{index}].t={tick_raw} out of range for dt_schedule size {len(dt_schedule)}"
            )
        kind = str(raw.get("type", "")).strip()
        if not kind:
            raise ValueError(f"actions[{index}].type is required")
        if kind == "save":
            save_actions += 1
        elif kind == "restore":
            restore_actions += 1
        actions.append(ParsedAction(tick=tick_raw, index=index, data=dict(raw)))
    actions.sort(key=lambda action: (action.tick, action.index))
    return dt_schedule, actions, save_actions, restore_actions


class _GcPauseProbe:
    """#612 (report-only): gc pause time and collections per generation while it sits in ``gc.callbacks``."""

    __slots__ = ("ms", "collections", "_started")

    def __init__(self) -> None:
        self.ms = 0.0
        self.collections = [0, 0, 0]
        self._started = 0.0

    def __call__(self, phase: str, info: dict[str, Any]) -> None:
        now = time.perf_counter()
        if phase == "start":
            self._started = now
        else:
            self.ms += (now - self._started) * 1000.0
            self.collections[min(int(info.get("generation", 0)), 2)] += 1


@contextmanager
def _host_heap_frozen() -> Iterator[None]:
    """#612: keep the host process's existing heap out of the timed replay executions' garbage collections.

    Replay harness only, never the game runtime. A long-lived host (the pytest process, ~1.5M tracked objects late in
    a CI run) can land a full collection of its own heap inside a timed tick: CI saw one 1155 ms tick, 1145 ms of it gc.
    Collecting first drops the host's garbage, then freezing moves its live objects to the permanent generation, so
    collections during the run scan only what the replay itself allocates; those still happen and are still timed.
    ``gc.unfreeze()`` releases every frozen object, so a host that froze objects of its own is left exactly as it was:
    no collect, no freeze. Enabled state and thresholds are never touched.
    """
    if gc.get_freeze_count():
        yield
        return
    gc.collect()
    gc.freeze()
    try:
        yield
    finally:
        gc.unfreeze()


def _run_replay_once(spec: RuntimeSpec, replay_payload: dict[str, Any]) -> ReplayRunResult:
    execution_start = time.perf_counter()
    gc_probe = _GcPauseProbe()
    gc.callbacks.append(gc_probe)
    stack = ExitStack()  # (the window, its save folder and the working folder, closed whichever way the run ends)
    try:
        dt_schedule, actions, save_actions, restore_actions = _parse_replay_script(replay_payload)
        stack.enter_context(working_in(spec.repo_root))  # (the game reads its assets relative to the working folder)
        ctx = _build_context(spec, start_quest=spec.quest_id is not None)
        stack.callback(_close_context, ctx)
        _settle(ctx)
        save_restore_diags = SaveDiagnosticsAggregator()

        snapshots: list[dict[str, Any]] = []
        digests: list[dict[str, Any]] = []
        tick_ms_list: list[float] = []
        tick_details: list[dict[str, Any]] = []
        saves: list[dict[str, Any]] = []
        frame = 0

        def _record(label: str, *, tick: int, dt: float) -> None:
            nonlocal frame
            digest = _compute_digest(ctx, frame)
            digests.append({"frame": frame, "label": label, "tick": tick, "digest": digest})
            snap = _build_state_snapshot(ctx, frame=frame, label=label, tick=tick, dt=dt)
            snapshots.append(snap)
            frame += 1

        _record("initial", tick=-1, dt=0.0)

        actions_by_tick: dict[int, list[ParsedAction]] = defaultdict(list)
        for action in actions:
            actions_by_tick[action.tick].append(action)

        for tick_index, dt in enumerate(dt_schedule):
            # #612 probes are read outside the timed window; inside it only two phase marks are added.
            gc_ms_before, gc_collections_before = gc_probe.ms, list(gc_probe.collections)
            modules_before = len(sys.modules)
            cpu_before = time.process_time()  # every thread of this process; steps of ~15.6 ms on Windows (TD4 Q10)
            tick_start = time.perf_counter()
            for action in actions_by_tick.get(tick_index, []):
                ctx = _execute_action(
                    ctx=ctx,
                    action=action.data,
                    action_index=action.index,
                    tick=tick_index,
                    save_restore_diags=save_restore_diags,
                )
                _record(
                    f"t{tick_index}:action{action.index}:{str(action.data.get('type', '')).strip()}",
                    tick=tick_index,
                    dt=0.0,
                )

            actions_end = time.perf_counter()
            _advance(ctx, dt)
            advance_end = time.perf_counter()
            _record(f"t{tick_index}:post_tick", tick=tick_index, dt=dt)
            tick_end = time.perf_counter()
            tick_elapsed_ms = (tick_end - tick_start) * 1000.0
            tick_ms_list.append(_round_ms(tick_elapsed_ms))
            cpu_ms = (time.process_time() - cpu_before) * 1000.0
            new_modules = list(sys.modules)[modules_before:] if len(sys.modules) > modules_before else []
            tick_details.append(
                {
                    "tick": tick_index,
                    "ms": _round_ms(tick_elapsed_ms),
                    "start_ms": _round_ms((tick_start - execution_start) * 1000.0),
                    "cpu_ms": _round_ms(cpu_ms),
                    "phases_ms": {
                        "actions": _round_ms((actions_end - tick_start) * 1000.0),
                        "advance": _round_ms((advance_end - actions_end) * 1000.0),
                        "record": _round_ms((tick_end - advance_end) * 1000.0),
                    },
                    "gc_ms": _round_ms(gc_probe.ms - gc_ms_before),
                    "gc_collections": [a - b for a, b in zip(gc_probe.collections, gc_collections_before)],
                    "modules_imported": len(new_modules),
                    "first_modules": new_modules[:5],
                }
            )
            saves.extend(ctx.slots.take_timings(tick_index))

        _settle(ctx)
        _record("final", tick=len(dt_schedule), dt=0.0)

        final_bundle = _build_final_state_bundle(
            ctx,
            seed=spec.seed,
            scene_rel=spec.scene_rel,
            script_rel=spec.script_rel,
        )
        total_ms = _round_ms(sum(tick_ms_list))
        tick_ms_p50 = _compute_percentile_ms(tick_ms_list, 0.50)
        tick_ms_p95 = _compute_percentile_ms(tick_ms_list, 0.95)
        tick_ms_max = _round_ms(max(tick_ms_list)) if tick_ms_list else 0.0
        return ReplayRunResult(
            ok=True,
            error=None,
            events=list(ctx.tap.events),
            digests=digests,
            snapshots=snapshots,
            final_state_bundle=final_bundle,
            save_actions=save_actions,
            restore_actions=restore_actions,
            tick_ms_list=tick_ms_list,
            total_ms=total_ms,
            tick_ms_p50=tick_ms_p50,
            tick_ms_p95=tick_ms_p95,
            tick_ms_max=tick_ms_max,
            save_restore_diagnostics=save_restore_diags.to_json(),
            tick_details=tick_details,
            saves=saves,
        )
    except Exception as exc:  # noqa: BLE001  # REASON: replay runner should convert unexpected execution failures into a deterministic failed result payload
        return ReplayRunResult(
            ok=False,
            error=f"{type(exc).__name__}: {exc}",
            events=[],
            digests=[],
            snapshots=[],
            final_state_bundle={},
            save_actions=0,
            restore_actions=0,
            tick_ms_list=[],
            total_ms=0.0,
            tick_ms_p50=0.0,
            tick_ms_p95=0.0,
            tick_ms_max=0.0,
            save_restore_diagnostics={"counts": {"total": 0, "errors": 0, "warnings": 0, "infos": 0}, "diagnostics": []},
        )
    finally:
        stack.close()
        gc.callbacks.remove(gc_probe)


def _execute_action(
    *,
    ctx: ReplayContext,
    action: dict[str, Any],
    action_index: int,
    tick: int,
    save_restore_diags: SaveDiagnosticsAggregator,
) -> ReplayContext:
    kind = str(action.get("type", "")).strip()
    if not kind:
        raise ValueError(f"actions[{action_index}] missing type at tick {tick}")

    if kind == "emit":
        event_type = str(action.get("event", action.get("event_type", ""))).strip()
        if not event_type:
            raise ValueError(f"actions[{action_index}] emit requires 'event'")
        payload = action.get("payload", {})
        if payload is None:
            payload = {}
        if not isinstance(payload, dict):
            raise ValueError(f"actions[{action_index}] emit payload must be an object")
        emit_gameplay_event(ctx.window, event_type, payload)
        _settle(ctx)
        return ctx

    if kind == "interact":
        entity_token = str(action.get("entity", "")).strip()
        if not entity_token:
            raise ValueError(f"actions[{action_index}] interact requires 'entity'")
        target = _resolve_entity(ctx, entity_token)
        interactables = _behaviours_of(target, "InteractableBehaviour")
        if not interactables:
            raise ValueError(f"actions[{action_index}] entity '{entity_token}' has no Interactable")
        player = _sprites(ctx).get(ctx.player_entity_id)
        if player is None:
            raise ValueError("player entity is missing from the running room")
        player.center_x = float(getattr(target, "center_x", 0.0))
        player.center_y = float(getattr(target, "center_y", 0.0))
        if not bool(interactables[0].try_interact()):
            raise ValueError(f"actions[{action_index}] interaction failed for '{entity_token}'")
        _settle(ctx)
        return ctx

    if kind == "dialogue_choose":
        if "choice" not in action:
            raise ValueError(f"actions[{action_index}] dialogue_choose requires 'choice'")
        choice_raw = action.get("choice")
        if not isinstance(choice_raw, int):
            raise ValueError(f"actions[{action_index}] dialogue choice must be an integer")
        runner = _select_dialogue_runner(ctx, action)
        if not bool(runner.choose(choice_raw)):
            raise ValueError(f"actions[{action_index}] dialogue choice {choice_raw} was rejected")
        _settle(ctx)
        return ctx

    if kind in {"save", "restore"}:
        slot = str(action.get("slot", "default")).strip() or "default"
        if kind == "save":
            if not ctx.slots.save(slot):
                raise ValueError(f"actions[{action_index}] the game refused to save slot '{slot}'")
        elif not ctx.slots.load(slot):
            raise ValueError(f"actions[{action_index}] restore slot not found or not loadable: '{slot}'")
        save_restore_diags.add(
            (
                _replay_diagnostic(
                    code=f"episode.snapshot.{'saved' if kind == 'save' else 'restored'}",
                    source=f"actions[{action_index}]",
                    pointer=f"/{kind}",
                    message=f"{'Saved' if kind == 'save' else 'Restored'} snapshot slot '{slot}' at tick={tick}.",
                    level=DiagnosticLevel.INFO,
                ),
            )
        )
        if kind == "restore":
            _settle(ctx)
        return ctx

    if kind == "assert_flag":
        flag = str(action.get("flag", "")).strip()
        if not flag:
            raise ValueError(f"actions[{action_index}] assert_flag requires 'flag'")
        expected = bool(action.get("value", True))
        actual = bool(ctx.window.get_flag(flag, False))
        if actual != expected:
            raise ValueError(
                f"actions[{action_index}] assert_flag failed for '{flag}': expected={expected} actual={actual}"
            )
        return ctx

    raise ValueError(f"actions[{action_index}] unsupported action type: '{kind}'")


def _summarize_run(run: ReplayRunResult) -> dict[str, Any]:
    save_restore_counts: dict[str, Any] = {}
    if isinstance(run.save_restore_diagnostics, dict):
        raw_counts = run.save_restore_diagnostics.get("counts", {})
        if isinstance(raw_counts, dict):
            save_restore_counts = dict(raw_counts)
    return {
        "ok": run.ok,
        "error": run.error,
        "event_count": len(run.events),
        "digest_count": len(run.digests),
        "snapshot_count": len(run.snapshots),
        "save_actions": run.save_actions,
        "restore_actions": run.restore_actions,
        "timing": {
            "total_ms": run.total_ms,
            "tick_ms_count": len(run.tick_ms_list),
            "tick_ms_list": list(run.tick_ms_list),
            "tick_ms_p50": run.tick_ms_p50,
            "tick_ms_p95": run.tick_ms_p95,
            "tick_ms_max": run.tick_ms_max,
            **tick_cpu_timing(run.tick_details),
        },
        "save_restore_diagnostics": save_restore_counts,
    }


def _write_replay_artifacts(
    *,
    out_dir: Path,
    report: dict[str, Any],
    run: ReplayRunResult,
    pooled_timing: dict[str, Any] | None = None,
    saves: list[dict[str, Any]],
) -> None:
    write_json_atomic(out_dir / "replay_report.json", report, indent=2, sort_keys=True, trailing_newline=True)
    write_text_atomic(out_dir / "replay_report.txt", _format_replay_report_text(report), encoding="utf-8")

    digests_payload = {
        "schema_version": 1,
        "digests": run.digests,
    }
    write_json_atomic(out_dir / "digests.json", digests_payload, indent=2, sort_keys=True, trailing_newline=True)

    final_state_payload = {
        "schema_version": 1,
        "final_state": run.final_state_bundle,
        "snapshots": run.snapshots,
    }
    write_json_atomic(
        out_dir / "final_state_bundle.json",
        final_state_payload,
        indent=2,
        sort_keys=True,
        trailing_newline=True,
    )

    ndjson_path = out_dir / "events.ndjson"
    lines: list[str] = []
    for event in run.events:
        line = json.dumps(event, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        lines.append(line)
    text = "\n".join(lines)
    if lines:
        text += "\n"
    write_text_atomic(ndjson_path, text, encoding="utf-8")

    timing_payload: dict[str, Any] = {
        "schema_version": 1,
        "timing": {
            "total_ms": run.total_ms,
            "tick_ms_count": len(run.tick_ms_list),
            "tick_ms_list": list(run.tick_ms_list),
            "tick_ms_p50": run.tick_ms_p50,
            "tick_ms_p95": run.tick_ms_p95,
            "tick_ms_max": run.tick_ms_max,
            **tick_cpu_timing(run.tick_details),
            "saves": saves,
        },
    }
    if pooled_timing is not None:
        # The total and both maxima (clock and CPU) stay the canonical (first) execution's; only the p95s (clock and CPU)
        # are taken over the pooled samples.
        timing_payload["timing"]["tick_ms_p95"] = pooled_timing["tick_ms_p95"]
        timing_payload["timing"]["tick_cpu_ms_p95"] = pooled_timing.get("tick_cpu_ms_p95")
        timing_payload["timing"]["pooled"] = pooled_timing
    write_json_atomic(out_dir / "timings.json", timing_payload, indent=2, sort_keys=True, trailing_newline=True)

    diagnostics_payload = run.save_restore_diagnostics
    if not isinstance(diagnostics_payload, dict):
        diagnostics_payload = {"counts": {"total": 0, "errors": 0, "warnings": 0, "infos": 0}, "diagnostics": []}
    write_json_atomic(
        out_dir / "save_restore_diagnostics.json",
        diagnostics_payload,
        indent=2,
        sort_keys=True,
        trailing_newline=True,
    )
    diagnostics_text = SaveDiagnosticsAggregator()
    raw_items = diagnostics_payload.get("diagnostics", [])
    if isinstance(raw_items, list):
        diagnostics_text.add(
            Diagnostic.from_dict(item)
            for item in raw_items
            if isinstance(item, dict)
        )
    write_text_atomic(
        out_dir / "save_restore_diagnostics.txt",
        diagnostics_text.to_text(max_lines=50),
        encoding="utf-8",
    )


def _format_replay_report_text(report: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("Mesh Episode Replay Check")
    lines.append(f"Result: {'OK' if report.get('ok') else 'FAILED'}")
    lines.append(f"Scene: {report.get('scene')}")
    lines.append(f"Script: {report.get('script')}")
    lines.append(f"Seed: {report.get('seed')}")
    episode = report.get("episode", {})
    lines.append(f"Episode Prefix: {episode.get('prefix')}")
    lines.append(f"Quest: {episode.get('quest_id')}")
    lines.append("")
    lines.append("Determinism:")
    determinism = report.get("determinism", {})
    lines.append(f"- Digests Match: {determinism.get('digests_match')}")
    lines.append(f"- Events Match: {determinism.get('events_match')}")
    lines.append(f"- Final State Match: {determinism.get('final_state_match')}")
    lines.append("")
    lines.append("Runs:")
    for name in ("run_1", "run_2"):
        run = report.get(name, {})
        if run.get("ok"):
            timing = run.get("timing", {}) if isinstance(run.get("timing"), dict) else {}
            lines.append(
                f"- {name}: OK (events={run.get('event_count')} digests={run.get('digest_count')} snapshots={run.get('snapshot_count')} total_ms={timing.get('total_ms')} p95_ms={timing.get('tick_ms_p95')} max_ms={timing.get('tick_ms_max')})"
            )
        else:
            lines.append(f"- {name}: FAILED ({run.get('error')})")
    lines.append("")
    lines.append("Artifacts:")
    artifacts = report.get("artifacts", {})
    for key in sorted(artifacts.keys()):
        lines.append(f"- {key}: {artifacts.get(key)}")
    lines.append("")
    return "\n".join(lines)


def _round_ms(value: float, *, decimals: int = 3) -> float:
    return float(f"{float(value):.{decimals}f}")


def saves_per_execution(saves: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Every execution's saves in one list, each naming its execution (1 = canonical). Report only (TD4 Q10)."""
    return [{"execution": execution, **save} for execution, run in enumerate(saves, start=1) for save in run]


def tick_cpu_timing(tick_details: list[dict[str, Any]]) -> dict[str, Any]:
    """One execution's largest per-tick processor time (what ``max_tick_cpu_ms_max`` judges) and its 3 busiest ticks.

    CPU time counts every thread of this process, gc and native code, but not waiting (a sleep, the disk, another process)
    nor child processes (TD4 Q10). The busiest tick by CPU need not be the slowest on the clock (``tick_ms_max``).
    """
    busiest = sorted(tick_details, key=lambda d: (-float(d["cpu_ms"]), int(d["tick"])))[:3]
    return {"tick_cpu_ms_max": busiest[0]["cpu_ms"] if busiest else None, "busiest_ticks": busiest}


def pooled_timing_summary(
    tick_lists: list[list[float]], *, min_samples: int, tick_details: list[list[dict[str, Any]]] | None = None
) -> dict[str, Any]:
    """Pool comparable tick samples from several executions of one replay (timing-only; never replay state).

    ``tick_details`` adds each execution's 3 slowest ticks (#612, report only) and, when they carry CPU times, the pooled
    p95 of those (what ``max_tick_cpu_ms_p95`` judges); it never changes a clock figure.
    """
    pooled = [float(v) for ticks in tick_lists for v in ticks]
    summary: dict[str, Any] = {
        "min_samples": min_samples,
        "executions": len(tick_lists),
        "repeats": max(0, len(tick_lists) - 2),
        "samples_per_execution": [len(ticks) for ticks in tick_lists],
        "total_ms_per_execution": [_round_ms(sum(ticks)) for ticks in tick_lists],
        "pooled_count": len(pooled),
        "min_samples_met": len(pooled) >= min_samples,
        "tick_ms_p50": _compute_percentile_ms(pooled, 0.50),
        "tick_ms_p95": _compute_percentile_ms(pooled, 0.95),
        "tick_ms_max": _round_ms(max(pooled)) if pooled else 0.0,
    }
    if tick_details is not None:
        summary["slowest_ticks_per_execution"] = [
            sorted(details, key=lambda d: (-float(d["ms"]), int(d["tick"])))[:3] for details in tick_details
        ]
        ticks = [d for details in tick_details for d in details]
        if ticks and all("cpu_ms" in d for d in ticks):
            summary["tick_cpu_ms_p95"] = _compute_percentile_ms([float(d["cpu_ms"]) for d in ticks], 0.95)
    return summary


def _compute_percentile_ms(values: list[float], percentile: float) -> float:
    if not values:
        return 0.0
    clamped = min(max(float(percentile), 0.0), 1.0)
    ordered = sorted(float(v) for v in values)
    rank = max(1, int(math.ceil(clamped * len(ordered))))
    index = min(rank - 1, len(ordered) - 1)
    return _round_ms(ordered[index])
