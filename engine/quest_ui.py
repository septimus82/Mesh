"""Quests as the UI shows them: the quest list, and the toasts that tell the player a quest or the demo's objective
moved. Draws nothing: the HUD does (``engine.ui_overlays.hud`` still names the toast rules)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from engine.swallowed_exceptions import _log_swallow


@dataclass(frozen=True, slots=True)
class QuestSummary:
    quest_id: str
    title: str
    current_objective: str
    is_complete: bool


def _resolve_manager(window: Any) -> Any | None:
    manager = getattr(window, "quest_manager", None)
    if manager is not None and callable(getattr(manager, "list_active_quests", None)):
        return manager
    controller = getattr(window, "game_state_controller", None)
    manager = getattr(controller, "quests", None) if controller is not None else None
    if manager is not None and callable(getattr(manager, "list_active_quests", None)):
        return manager
    return None


def _iter_entries(manager: Any) -> Iterable[dict[str, Any]]:
    try:
        entries = manager.list_active_quests()
    except Exception:  # noqa: BLE001  # REASON: quest-manager list failures should fall back to no active quest entries for the UI
        return []
    return entries if isinstance(entries, list) else []


def get_active_quests(window: Any) -> list[QuestSummary]:
    manager = _resolve_manager(window)
    if manager is None:
        return []

    summaries: list[QuestSummary] = []
    for entry in _iter_entries(manager):
        if not isinstance(entry, dict):
            continue
        quest_id = str(entry.get("id") or "").strip()
        if not quest_id:
            continue
        status = str(entry.get("status") or entry.get("state") or "inactive").strip().lower()
        if status == "inactive":
            continue
        title = str(entry.get("title") or quest_id).strip()
        objective = (
            str(entry.get("stage_text") or entry.get("stage_title") or entry.get("description") or "")
        ).strip()
        completed = bool(entry.get("completed")) or status == "completed"
        summaries.append(
            QuestSummary(
                quest_id=quest_id,
                title=title,
                current_objective=objective,
                is_complete=completed,
            )
        )
    return summaries


def _read_active_quest_entries(
    quest_manager: Any,
    *,
    once_key: str,
    context: str,
) -> list[Any] | None:
    try:
        entries = quest_manager.list_active_quests()
    except (AttributeError, KeyError, TypeError, ValueError):  # REASON: quest overlay fallbacks only expect quest state shape/coercion failures
        _log_swallow(once_key, context)
        return None
    return entries if isinstance(entries, list) else None


def maybe_enqueue_quest_progress_toast(
    window: Any,
    quest_manager: Any = None,
    *,
    seconds: float = 4.0,
) -> bool:
    hud = getattr(window, "player_hud", None)
    enqueue = getattr(hud, "enqueue_toast", None) if hud is not None else None
    if not callable(enqueue):
        return False

    qm = quest_manager or getattr(window, "quest_manager", None)
    if qm is None:
        gs = getattr(window, "game_state_controller", None)
        qm = getattr(gs, "quest_manager", None) if gs is not None else None

    if qm is None:
        return False

    entries = _read_active_quest_entries(
        qm,
        once_key="ui_quest_progress_toast",
        context="Error reading active quests for progress toast",
    )
    if entries is None:
        return False

    key = "hud_last_quest_progress"
    get_var = getattr(window, "get_var", None)
    set_var = getattr(window, "set_var", None)
    if not callable(get_var) or not callable(set_var):
        gs = getattr(window, "game_state_controller", None)
        get_var = getattr(gs, "get_var", None) if gs is not None else None
        set_var = getattr(gs, "set_var", None) if gs is not None else None

    last_map = get_var(key, {}) if callable(get_var) else {}
    if not isinstance(last_map, dict):
        last_map = {}
    new_map = dict(last_map)

    active_statuses = {"active", "in_progress", "started"}
    interesting_statuses = set(active_statuses) | {"completed"}
    did_toast = False
    # Deterministic toast ordering: emit completion toasts before new objective/start toasts
    # so chained quests (complete -> next quest starts on same event) read naturally regardless
    # of quest definition ordering.
    ordered_entries = sorted(
        entries,
        key=lambda e: 0 if isinstance(e, dict) and (e.get("completed") or str(e.get("status") or "").lower() == "completed") else 1,
    )

    for entry in ordered_entries:
        if not isinstance(entry, dict):
            continue
        quest_id = str(entry.get("id") or "").strip()
        if not quest_id:
            continue
        status = str(entry.get("status") or "").strip().lower()
        if status not in interesting_statuses:
            continue

        stage_id_raw = entry.get("stage_id") or entry.get("current_stage") or entry.get("awaiting_stage")
        stage_id = str(stage_id_raw).strip() if stage_id_raw is not None else None
        completed = bool(entry.get("completed")) or status == "completed"

        previous = last_map.get(quest_id)
        prev_completed = bool(previous.get("completed")) if isinstance(previous, dict) else False
        prev_stage_id = (
            str(previous.get("stage_id")).strip()
            if isinstance(previous, dict) and previous.get("stage_id") is not None
            else None
        )

        quest_title = str(entry.get("title") or quest_id).strip() or quest_id
        stage_title = str(entry.get("stage_title") or "").strip()
        complete_toast = entry.get("complete_toast")

        if completed:
            if previous is not None and not prev_completed:
                if isinstance(complete_toast, str) and complete_toast.strip():
                    enqueue(complete_toast.strip(), seconds=float(seconds))
                else:
                    enqueue(f"Quest complete: {quest_title}", seconds=float(seconds))
                did_toast = True
        elif status in active_statuses:
            if stage_title and (previous is None or stage_id != prev_stage_id):
                start_toast = entry.get("start_toast")
                if previous is None and isinstance(start_toast, str) and start_toast.strip():
                    enqueue(start_toast.strip(), seconds=float(seconds))
                else:
                    enqueue(f"Objective updated: {stage_title}", seconds=float(seconds))
                did_toast = True

        new_map[quest_id] = {"stage_id": stage_id, "completed": completed}

    if new_map != last_map and callable(set_var):
        set_var(key, new_map)
    return did_toast


DEMO_INTERIOR_HINT_SECONDS = 45.0
DEMO_INTERIOR_HINT_TOAST = "Hint: Head inside the building."


def maybe_enqueue_demo_interior_hint(
    window: Any,
    *,
    dt: float,
    seconds: float = DEMO_INTERIOR_HINT_SECONDS,
    toast: str = DEMO_INTERIOR_HINT_TOAST,
) -> bool:
    """Enqueue a one-time hint toast if the player starts the demo objective but doesn't reach the interior."""

    getter = window.get_flag
    setter = window.set_flag
    if not callable(getter):
        return False

    started = bool(getter("demo.objective_started", False))
    reached_interior = bool(getter("demo.reached_interior", False))
    already_shown = bool(getter("demo.interior_hint_shown", False)) or bool(
        getattr(window, "_mesh_demo_interior_hint_shown", False)
    )

    if already_shown:
        return False

    if not started or reached_interior:
        setattr(window, "_mesh_demo_interior_hint_remaining", None)
        setattr(window, "_mesh_demo_interior_hint_started", False)
        return False

    if not bool(getattr(window, "_mesh_demo_interior_hint_started", False)):
        setattr(window, "_mesh_demo_interior_hint_started", True)
        setattr(window, "_mesh_demo_interior_hint_remaining", float(seconds))

    remaining = getattr(window, "_mesh_demo_interior_hint_remaining", None)
    if not isinstance(remaining, (int, float)) or isinstance(remaining, bool):
        remaining = float(seconds)
    remaining = float(remaining) - float(dt)
    setattr(window, "_mesh_demo_interior_hint_remaining", remaining)

    if remaining > 0.0:
        return False

    hud = window.player_hud
    enqueue = getattr(hud, "enqueue_toast", None) if hud is not None else None
    if not callable(enqueue):
        return False

    enqueue(str(toast), seconds=4.0)
    setattr(window, "_mesh_demo_interior_hint_shown", True)
    if callable(setter):
        setter("demo.interior_hint_shown", True)
    return True
