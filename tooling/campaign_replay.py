"""Campaign replay harness: a scripted playthrough in the shipped game.

T3g-2: each scene of a campaign script is loaded into one real (hidden, silent) GameWindow, the script's events are
sent on its ``event_bus``, and its own frames run: the quests are the game's QuestManager, the cutscenes its
CutsceneController, the controllers its ActionListRunners. Digest traces are recorded at each milestone, checkpoint
bundles at each checkpoint, and two runs can be diffed to detect nondeterminism regressions.

A scene change the game queues (a SceneExit) is recorded in the checkpoint and not followed: the script loads the
scenes itself, in its own order.
"""
from __future__ import annotations

import hashlib
import json
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from engine.event_emit import emit_gameplay_event
from engine.player_identity import find_player_sprite
from engine.save_runtime.digest import DigestTracker
from tooling.replay_window import (
    EventTap,
    SaveSlots,
    close_replay_window,
    hold_scene_changes,
    open_replay_window,
)

# ---------------------------------------------------------------------------
# Path defaults
# ---------------------------------------------------------------------------

_DEFAULT_SCRIPT_DIR = Path("tests/fixtures/campaign_scripts")

# Script scene ids -> the shipped room.
_SCENE_PATHS: Dict[str, str] = {
    "town": "scenes/town_schedule_01.json",
    "puzzle": "scenes/puzzle_room_03.json",
    "combat": "scenes/combat_vignette_01.json",
    "ep01": "scenes/episode_01_intro.json",
    "ep02": "scenes/episode_02_ep02.json",
    "ep03": "scenes/episode_03_ep03.json",
    "ep04": "scenes/episode_04_ep04.json",
    "ep05": "scenes/episode_05_ep05.json",
    "ep06": "scenes/episode_06_ep06.json",
}

# Script trigger names -> the prefab the room's trigger entity was made from.
_TRIGGER_PREFABS: Dict[str, str] = {
    "town_entry_trigger": "town_entry_trigger",
    "town_secret_trigger": "town_secret_trigger",
    "puzzle_entry_trigger": "puzzle_room3_entry_trigger",
    "rune_center": "puzzle3_rune_center",
    "cv_entry_trigger": "cv_entry_trigger",
}

_ENEMY_ID = "sentry_archer"  # (the combat vignette's target for ``damage_enemy``)


def _load_json(path: Path) -> Any:
    result: Any = json.loads(path.read_text(encoding="utf-8"))
    return result


# ---------------------------------------------------------------------------
# The running game
# ---------------------------------------------------------------------------

class _Game:
    """One hidden GameWindow for the whole campaign, its event recorder and its save slots."""

    def __init__(self) -> None:
        self.window = open_replay_window()
        self.slots = SaveSlots(self.window)
        self.tap = EventTap(self.window, root=Path.cwd())
        self.scene_changes = hold_scene_changes(self.window)
        self.scene_path = ""
        self._reported = 0

    def close(self) -> None:
        self.slots.close()
        close_replay_window(self.window)

    def load_scene(self, scene_path: str) -> None:
        self.scene_path = scene_path
        self.window.load_scene(scene_path)
        self.settle()

    def settle(self, max_frames: int = 64) -> None:
        """Zero-time frames until the game has said everything it is going to say (the old harness' drain)."""
        for _ in range(max_frames):
            before = len(self.tap.events)
            self.window.on_update(0.0)
            if len(self.tap.events) == before:
                return
        raise ValueError(f"the game kept sending events for {max_frames} zero-time frames")

    def tick(self, dt: float) -> None:
        self.window.on_update(float(dt))
        self.settle()

    def new_event_types(self) -> List[str]:
        """The types of the events sent since the last call."""
        fresh = [str(e["event_type"]) for e in self.tap.events[self._reported:]]
        self._reported = len(self.tap.events)
        return fresh

    def sprite(self, mesh_id: str) -> Any:
        for sprite in self.window.scene_controller.all_sprites:
            if getattr(sprite, "mesh_id", None) == mesh_id:
                return sprite
        raise ValueError(f"no entity '{mesh_id}' in {self.scene_path}")

    def entity_of_prefab(self, prefab_id: str) -> str:
        for entity in _load_json(Path(self.scene_path)).get("entities", []):
            if entity.get("prefab_id") == prefab_id:
                return str(entity["id"])
        raise ValueError(f"no entity made from prefab '{prefab_id}' in {self.scene_path}")

    def flags(self) -> Dict[str, Any]:
        return dict(sorted(self.window.game_state_controller.state.flags.items()))


# ---------------------------------------------------------------------------
# Snapshot helpers
# ---------------------------------------------------------------------------

def _snapshot_state(game: _Game) -> Dict[str, Any]:
    """Flags and how many events the game has sent, as a deterministic dict."""
    return {"flags": game.flags(), "events_sent": len(game.tap.events)}


def _state_digest(state: Dict[str, Any]) -> str:
    blob = json.dumps(state, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


# ---------------------------------------------------------------------------
# Campaign runner
# ---------------------------------------------------------------------------

class CampaignReplayResult:
    """Result of a single campaign replay run."""

    def __init__(self) -> None:
        self.tracker = DigestTracker(seed=0)
        self.checkpoints: Dict[str, Dict[str, Any]] = {}
        self.milestone_log: List[Dict[str, Any]] = []
        self.event_types: List[str] = []
        self.quest_baseline: Dict[str, Any] = {}  # the game's quest state before the script touched it
        self.final_flags: Dict[str, Any] = {}
        self.tick = 0
        self.ticks: List[Dict[str, Any]] = []  # timing only, never in the trace: one per room load and scripted step
        self.saves: List[Dict[str, Any]] = []  # timing only: how long each save held the game

    @contextmanager
    def timed(self, step: str) -> Iterator[None]:
        """Time one room load or scripted step as a replay tick, on the clock and in this process's CPU time."""
        cpu, start = time.process_time(), time.perf_counter()
        yield
        ms = (time.perf_counter() - start) * 1000.0
        cpu_ms = (time.process_time() - cpu) * 1000.0
        self.ticks.append({"tick": len(self.ticks), "step": step, "ms": round(ms, 3), "cpu_ms": round(cpu_ms, 3)})

    def to_trace_dict(self) -> Dict[str, Any]:
        return {
            "seed": self.tracker.seed,
            "digests": {str(k): v for k, v in sorted(self.tracker.digests.items())},
            "milestones": self.milestone_log,
            "event_types": list(self.event_types),
            "final_flags": dict(sorted(self.final_flags.items())),
        }


def run_campaign_replay(script: Dict[str, Any]) -> CampaignReplayResult:
    """Execute one deterministic campaign playthrough from a script definition.

    Args:
        script: Parsed campaign script JSON (from fixture file).

    Returns:
        CampaignReplayResult with digest trace and checkpoint bundles.
    """
    from engine.state_runtime import flags as state_flags

    result = CampaignReplayResult()
    game = _Game()
    try:
        for flag in script.get("initial_flags", []):
            state_flags.set_flag(game.window.game_state_controller.state, flag, True)

        for index, scene_def in enumerate(script.get("scenes", [])):
            scene_id: str = scene_def["scene_id"]
            scene_path = _SCENE_PATHS.get(scene_id)
            if scene_path is None:
                raise ValueError(f"Unknown scene_id '{scene_id}'")
            if "start_hour" in scene_def:
                game.window.day_night.set_hour(float(scene_def["start_hour"]))
            with result.timed(f"load {scene_id}"):
                game.load_scene(scene_path)
                if index == 0:  # (the campaign's quests start with its first room)
                    result.quest_baseline = _quest_state(game)
                    for qid in script.get("quests", []):
                        game.window.quest_manager.start_quest(qid)
                    game.settle()
            result.event_types.extend(game.new_event_types())
            for step in scene_def.get("steps", []):
                with result.timed(str(step["action"])):
                    _execute_step(step, game, result)
                result.saves.extend(game.slots.take_timings(len(result.ticks) - 1))
            result.event_types.extend(game.new_event_types())

        result.final_flags = game.flags()
        return result
    finally:
        game.close()


def _milestone(game: _Game, result: CampaignReplayResult) -> None:
    result.tick += 1
    digest = _state_digest(_snapshot_state(game))
    result.tracker.record(result.tick, digest)
    result.milestone_log.append({
        "tick": result.tick,
        "digest": digest,
        "flags_snapshot": game.flags(),
    })


def _quest_state(game: _Game) -> Dict[str, Any]:
    states = game.window.quest_manager.get_state_snapshot() or {}
    return {"quests": {qid: states[qid] for qid in sorted(states)}}


def _step_on(game: _Game, entity_id: str, x: float, y: float) -> None:
    """Walk the player onto the trigger's entity (it fires), then off it again (it lets go)."""
    player = find_player_sprite(game.window.scene_controller)  # (as the game finds its player)
    target = game.sprite(entity_id)
    if player is None:
        raise ValueError(f"no player in {game.scene_path}")
    player.center_x, player.center_y = float(target.center_x), float(target.center_y)
    game.tick(0.016)
    player.center_x, player.center_y = float(x), float(y)
    game.tick(0.016)


def _execute_step(
    step: Dict[str, Any],
    game: _Game,
    result: CampaignReplayResult,
) -> None:
    """Execute a single step from the campaign script."""
    action = step["action"]

    if action == "set_hour":
        game.window.day_night.set_hour(step["hour"])

    elif action == "update_schedule":
        game.tick(step.get("dt", 0.016))

    elif action == "step_trigger":
        name = step["trigger"]
        prefab_id = _TRIGGER_PREFABS.get(name)
        if prefab_id is None:
            raise ValueError(f"Trigger '{name}' not found in context")
        _step_on(game, game.entity_of_prefab(prefab_id), step.get("player_x", 128.0), step.get("player_y", 256.0))

    elif action in ("drain", "process_quests"):
        game.settle()
        result.event_types.extend(game.new_event_types())
        _milestone(game, result)

    elif action == "emit":
        emit_gameplay_event(game.window, step["event_type"], dict(step.get("payload", {})))
        game.settle()

    elif action == "damage_enemy":
        # The game does the rest: the sentry's death is "died", and the room's own controller turns it into cv_enemy_dead.
        for behaviour in game.sprite(_ENEMY_ID).mesh_behaviours_runtime:
            if type(behaviour).__name__ == "Health":
                behaviour.apply_damage(step["amount"])
        game.settle()

    elif action == "save_restore_boundary":
        saved = game.slots.save("boundary")
        for flag in step.get("clear_flags_after_save", []):  # (a test moves the game away: only a real load brings it back)
            game.window.game_state_controller.state.flags[flag] = False
        if not saved or not game.slots.load("boundary"):
            raise ValueError("the game could not save and load its own save slot")
        game.settle()
        _milestone(game, result)

    elif action == "checkpoint":
        label = step["label"]
        state = _snapshot_state(game)
        result.checkpoints[label] = {
            "label": label,
            "tick": result.tick,
            "digest": _state_digest(state),
            "flags": game.flags(),
            "quest_state": _quest_state(game),
            "scene_changes": [{"scene": str(scene), "spawn": spawn} for scene, spawn in game.scene_changes],
        }

    else:
        raise ValueError(f"Unknown action '{action}'")


# ---------------------------------------------------------------------------
# Diff helpers
# ---------------------------------------------------------------------------

def diff_traces(
    trace_a: Dict[str, Any],
    trace_b: Dict[str, Any],
) -> Dict[str, Any]:
    """Compare two digest trace dicts and return diff summary.

    Returns a dict with:
        - identical: bool
        - first_divergence_tick: int | None
        - mismatches: list of {tick, digest_a, digest_b}
        - summary: str
    """
    digests_a = trace_a.get("digests", {})
    digests_b = trace_b.get("digests", {})
    all_ticks = sorted(set(int(k) for k in digests_a) | set(int(k) for k in digests_b))

    mismatches: List[Dict[str, Any]] = []
    first_divergence: Optional[int] = None

    for tick in all_ticks:
        da = digests_a.get(str(tick), "<missing>")
        db = digests_b.get(str(tick), "<missing>")
        if da != db:
            if first_divergence is None:
                first_divergence = tick
            mismatches.append({
                "tick": tick,
                "digest_a": da,
                "digest_b": db,
            })

    identical = len(mismatches) == 0
    summary_parts: List[str] = []
    if identical:
        summary_parts.append(f"Traces identical ({len(all_ticks)} ticks)")
    else:
        summary_parts.append(f"DIVERGENCE at tick {first_divergence}")
        summary_parts.append(f"{len(mismatches)} / {len(all_ticks)} ticks differ")

    return {
        "identical": identical,
        "first_divergence_tick": first_divergence,
        "mismatches": mismatches,
        "total_ticks": len(all_ticks),
        "summary": "; ".join(summary_parts),
    }


def format_diff_text(diff: Dict[str, Any]) -> str:
    """Format a diff result as human-readable text."""
    lines: List[str] = []
    lines.append("Campaign Replay Diff")
    lines.append("====================")
    lines.append(f"Result: {'IDENTICAL' if diff['identical'] else 'DIVERGENT'}")
    lines.append(f"Total ticks: {diff['total_ticks']}")

    if not diff["identical"]:
        lines.append(f"First divergence: tick {diff['first_divergence_tick']}")
        lines.append(f"Mismatches: {len(diff['mismatches'])}")
        lines.append("")
        for m in diff["mismatches"]:
            lines.append(f"  tick {m['tick']}:")
            lines.append(f"    run_1: {m['digest_a']}")
            lines.append(f"    run_2: {m['digest_b']}")
    else:
        lines.append("No mismatches found.")

    lines.append("")
    return "\n".join(lines)


def load_campaign_script(campaign_id: str) -> Dict[str, Any]:
    """Load a campaign script from the fixtures directory."""
    script_path = _DEFAULT_SCRIPT_DIR / f"{campaign_id}.json"
    return load_campaign_script_from_path(script_path)


def load_campaign_script_from_path(script_path: Path | str) -> Dict[str, Any]:
    path = Path(script_path)
    if not path.exists():
        raise FileNotFoundError(f"Campaign script not found: {path}")
    result = _load_json(path)
    if not isinstance(result, dict):
        raise ValueError(f"Campaign script must be a JSON object: {path}")
    return result
