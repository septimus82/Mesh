from __future__ import annotations

import functools
from collections.abc import Callable
from typing import Any, TypeVar, cast

from ..events import MeshEvent
from .gating import can_activate_quest

_F = TypeVar("_F", bound=Callable[..., None])


def _emit(manager: Any, name: str, **payload: Any) -> None:
    """Tell the game about quest progress: now, or once the quest has finished changing (``_finished_first``)."""
    held = manager.__dict__.get("_held_emits")
    if held is None:
        manager.window.emit_signal(name, **payload)
    else:
        held.append((name, payload))


def _finished_first(fn: _F) -> _F:
    """Run a progress step to the end (stage state, the next stage, rewards, the quest's status) and only then emit its
    events, in the order they happened. Listeners on the bus run inside ``emit_signal``: emitting as we went showed them
    a quest halfway through completing (rewards unpaid, its completion not yet said), where the retired QuestRunner's consumers saw
    the finished one. Steps that call each other share the outermost step's list."""

    @functools.wraps(fn)
    def run(manager: Any, *args: Any, **kwargs: Any) -> None:
        if manager.__dict__.get("_held_emits") is not None:
            fn(manager, *args, **kwargs)
            return
        manager._held_emits = []
        try:
            fn(manager, *args, **kwargs)
        finally:
            held, manager._held_emits = manager._held_emits, None
            for name, payload in held:
                manager.window.emit_signal(name, **payload)

    return cast(_F, run)


def _lookup_stage(quest: dict[str, Any], stage_id: object) -> dict[str, Any] | None:
    if not isinstance(stage_id, str) or not stage_id:
        return None
    stage_lookup = quest.get("stage_lookup")
    if not isinstance(stage_lookup, dict):
        return None
    stage = stage_lookup.get(stage_id)
    return cast(dict[str, Any] | None, stage if isinstance(stage, dict) else None)


def handle_event(manager: Any, event: MeshEvent) -> None:
    if not getattr(manager, "_definitions", None):
        return
    # Two passes ensure quests that depend on flags/counters set by other quests completing
    # on the same event get a chance to start deterministically, regardless of definition order.
    # One event completes at most one stage of a quest: the second pass must not complete the stage the first pass
    # just moved on to (#640: two stages on the same entered_zone both completed on one entry).
    progressed: set[str] = set()
    for _ in range(2):
        for quest in manager._definitions.values():
            state = manager._ensure_state(quest["id"])
            if state.get("status") == "completed":
                continue
            check_start_triggers(manager, quest, state, event)
            if quest["id"] in progressed:
                continue
            before = state.get("current_stage")
            check_completion_triggers(manager, quest, state, event)
            if state.get("current_stage") != before:
                progressed.add(quest["id"])

    # Also check requirements since state might have changed
    manager.check_requirements()


def check_start_triggers(manager: Any, quest: dict[str, Any], state: dict[str, Any], event: MeshEvent) -> None:
    pending_id = state.get("awaiting_stage")
    if not pending_id:
        return
    stage = quest["stage_lookup"].get(pending_id)
    if stage is None:
        state["awaiting_stage"] = None
        return
    if not event_matches(stage.get("start_event"), event):
        return
    start_stage(manager, quest, stage, state, source=f"event:{event.type}")


def check_completion_triggers(manager: Any, quest: dict[str, Any], state: dict[str, Any], event: MeshEvent) -> None:
    current_id = state.get("current_stage")
    if not current_id:
        return
    stage = quest["stage_lookup"].get(current_id)
    if stage is None:
        state["current_stage"] = None
        return
    if not event_matches(stage.get("complete_event"), event):
        return
    complete_stage(manager, quest, stage, state, source=f"event:{event.type}")


def event_matches(spec: dict[str, Any] | None, event: MeshEvent) -> bool:
    if not spec:
        return False
    if event.type != spec.get("type"):
        return False
    payload = event.payload or {}
    payload_field = spec.get("payload_field")
    if payload_field:
        if payload_field not in payload:
            return False
        if "payload_value" in spec and payload.get(payload_field) != spec.get("payload_value"):
            return False
    expected_payload = spec.get("payload")
    if isinstance(expected_payload, dict):
        for key, value in expected_payload.items():
            if payload.get(key) != value:
                return False
    return True


def request_stage_start(manager: Any, quest: dict[str, Any], state: dict[str, Any], stage_id: str | None) -> bool:
    if stage_id:
        stage = quest["stage_lookup"].get(stage_id)
    else:
        stage = current_or_pending_stage(quest, state)
    if stage is None:
        return False
    if state.get("current_stage") == stage["id"]:
        return True
    if not stage_is_next(quest, state, stage["id"]):
        return False
    start_stage(manager, quest, stage, state, source="behaviour")
    return True


def request_stage_completion(manager: Any, quest: dict[str, Any], state: dict[str, Any], stage_id: str | None) -> bool:
    current_id = state.get("current_stage")
    target_id = stage_id or current_id
    if not target_id or current_id != target_id:
        return False
    stage = quest["stage_lookup"].get(target_id)
    if stage is None:
        return False
    complete_stage(manager, quest, stage, state, source="behaviour")
    return True


def force_stage(manager: Any, quest: dict[str, Any], state: dict[str, Any], stage_id: str | None) -> bool:
    if not stage_id:
        return False
    stage = _lookup_stage(quest, stage_id)
    if stage is None:
        return False
    completed = state.get("completed_stages", [])
    completed_set = set(completed)
    for candidate in quest["stages"]:
        if candidate["id"] == stage_id:
            break
        completed_set.add(candidate["id"])
    state["completed_stages"] = [sid for sid in completed_set if sid in quest["stage_lookup"]]
    state["awaiting_stage"] = stage_id
    state["current_stage"] = None
    start_stage(manager, quest, stage, state, source="behaviour:set")
    return True


def stage_is_next(quest: dict[str, Any], state: dict[str, Any], stage_id: str) -> bool:
    completed = set(state.get("completed_stages", []))
    for stage in quest["stages"]:
        candidate_id = stage.get("id") if isinstance(stage, dict) else None
        if not isinstance(candidate_id, str):
            continue
        if candidate_id in completed:
            continue
        return candidate_id == stage_id
    return False


def _resolve_flag_getter(window: Any):  # (Any: the quest manager's window, which headless windows such as ReplayWindow feed)
    getter = getattr(window, "get_flag", None)
    if not callable(getter):
        getter = getattr(getattr(window, "game_state_controller", None), "get_flag", None)
    return getter if callable(getter) else None


def stamp_of(state: Any) -> int:
    """A quest state's ``touched`` stamp: a positive whole number, or 0 (none, or not a number)."""
    value = state.get("touched") if isinstance(state, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def touch(manager: Any, state: dict[str, Any]) -> None:
    """Mark this quest the one progressed last (``touched``: one more than any quest's), so the HUD pins it (#799)."""
    state["touched"] = max((stamp_of(v) for v in manager._state_root().values()), default=0) + 1


@_finished_first
def start_stage(
    manager: Any,
    quest: dict[str, Any],
    stage: dict[str, Any],
    state: dict[str, Any],
    *,
    source: str,
) -> None:
    if state.get("current_stage") == stage["id"]:
        return
    if state.get("status") == "inactive":
        getter = _resolve_flag_getter(manager.window)
        if callable(getter):
            if not can_activate_quest(getter, quest):
                return
    first_start = state.get("status") == "inactive"
    state["status"] = "active"
    state["current_stage"] = stage["id"]
    state["awaiting_stage"] = None
    if first_start:  # (``start_flags``: set as the quest starts, the way ``reward.set_flags`` is as it ends)
        for flag, value in (quest.get("start_flags") or {}).items():
            manager.window.set_flag(flag, bool(value))
    if source != "auto":  # (a quest starting on its own at load isn't progress; one moving on was stamped as it did)
        touch(manager, state)
    _emit(
        manager, "quest_stage_started",
        quest_id=quest["id"],
        stage_id=stage["id"],
        quest_title=quest["title"],
        stage_title=stage["title"],
        text=stage["text"],
        source=source,
    )


@_finished_first
def complete_stage(
    manager: Any,
    quest: dict[str, Any],
    stage: dict[str, Any],
    state: dict[str, Any],
    *,
    source: str,
) -> None:
    if state.get("current_stage") != stage["id"]:
        return
    completed = state.get("completed_stages", [])
    if not isinstance(completed, list):
        completed = []
    if stage["id"] not in completed:
        completed.append(stage["id"])
    state["current_stage"] = None
    touch(manager, state)
    _emit(
        manager, "quest_stage_completed",
        quest_id=quest["id"],
        stage_id=stage["id"],
        quest_title=quest["title"],
        stage_title=stage["title"],
        text=stage["text"],
        source=source,
    )
    emit_stage_events(manager, stage)  # (as the retired QuestRunner did: after the stage-completed event, before the next stage)
    next_stage = find_next_stage(quest, completed)
    if next_stage is None:
        complete_quest(manager, quest, state, source=source)
        return
    state["awaiting_stage"] = next_stage["id"]
    maybe_start_pending(manager, quest, state)


def emit_stage_events(manager: Any, stage: dict[str, Any]) -> None:
    """A completed stage's ``emit_events_on_complete``: an event name, or ``{"type", "payload"}``. The same entries
    the retired QuestRunner emitted; the manager had ignored them, so no quest-completion chain ran in the game."""
    for entry in stage.get("emit_events_on_complete") or []:
        if isinstance(entry, str) and entry:
            _emit(manager, entry)
        elif isinstance(entry, dict) and entry.get("type"):
            payload = entry.get("payload")
            _emit(manager, str(entry["type"]), **(payload if isinstance(payload, dict) else {}))


@_finished_first
def complete_quest(manager: Any, quest: dict[str, Any], state: dict[str, Any], *, source: str) -> None:
    if state.get("status") == "completed":
        return
    state["status"] = "completed"
    state["current_stage"] = None
    state["awaiting_stage"] = None
    reward = quest.get("reward", {})
    for flag, value in reward.get("set_flags", {}).items():
        manager.window.set_flag(flag, bool(value))
    for counter, amount in reward.get("inc_counters", {}).items():
        manager.window.inc_counter(counter, float(amount))

    # Gold goes to the counter vendors spend; add_counter applies the gold perk bonus (once). (#755: it went to
    # values["gold"], which nothing reads.) XP goes through the progression's add_xp, which applies the XP perk bonus.
    gold = reward.get("gold", 0)
    if gold > 0:
        manager.window.inc_counter("gold", float(gold))
        print(f"[Mesh][Quests] Rewarded {gold} gold")

    xp = reward.get("xp", 0)
    if xp > 0:
        manager.window.game_state_controller.add_xp(xp)
        print(f"[Mesh][Quests] Rewarded {xp} XP")

    _emit(
        manager, "quest_completed",
        quest_id=quest["id"],
        quest_title=quest["title"],
        source=source,
    )


def find_next_stage(quest: dict[str, Any], completed: Any) -> dict[str, Any] | None:
    completed_set = set(completed or [])
    for stage in quest.get("stages", []):
        if not isinstance(stage, dict):
            continue
        stage_id = stage.get("id")
        if isinstance(stage_id, str) and stage_id in completed_set:
            continue
        return cast(dict[str, Any], stage)
    return None


def maybe_start_pending(manager: Any, quest: dict[str, Any], state: dict[str, Any]) -> None:
    pending_id = state.get("awaiting_stage")
    if not pending_id:
        return
    pending_stage = _lookup_stage(quest, pending_id)
    if pending_stage is None:
        state["awaiting_stage"] = None
        return
    if pending_stage.get("start_event"):
        return
    # Explicit auto_start false: the first stage waits for its trigger or an explicit start (docs/quests.md).
    if quest.get("auto_start") is False and state.get("status") == "inactive":
        return
    start_stage(manager, quest, pending_stage, state, source="auto")


def current_or_pending_stage(quest: dict[str, Any], state: dict[str, Any]) -> dict[str, Any] | None:
    current_id = state.get("current_stage")
    if current_id:
        return _lookup_stage(quest, current_id)
    pending_id = state.get("awaiting_stage")
    if pending_id:
        return _lookup_stage(quest, pending_id)
    return None


def sync_pending_stage(manager: Any, quest: dict[str, Any], state: dict[str, Any]) -> None:
    if state.get("status") == "completed":
        return
    stages = quest.get("stages", [])
    if not stages:
        state["status"] = "completed"
        return
    completed = state.get("completed_stages", [])
    completed = [stage_id for stage_id in completed if stage_id in quest["stage_lookup"]]
    state["completed_stages"] = completed
    current = state.get("current_stage")
    if current not in quest["stage_lookup"]:
        current = None
        state["current_stage"] = None
    awaiting = state.get("awaiting_stage")
    if awaiting not in quest["stage_lookup"]:
        awaiting = None
    if current is None and awaiting is None:
        next_stage = find_next_stage(quest, completed)
        awaiting = next_stage["id"] if next_stage else None
    state["awaiting_stage"] = awaiting
    if quest.get("auto_start") and state.get("status") == "inactive":
        first_stage = quest["stages"][0]
        start_stage(manager, quest, first_stage, state, source="auto")
        return
    maybe_start_pending(manager, quest, state)


def check_requirements(manager: Any) -> None:
    for quest_id, quest in manager._definitions.items():
        state = manager._ensure_state(quest_id)
        if state.get("status") != "active":
            continue

        current_id = state.get("current_stage")
        if not current_id:
            continue

        stage = quest["stage_lookup"].get(current_id)
        if not stage:
            continue

        reqs = stage.get("requirements", {})
        if not reqs:
            continue

        met = True
        # Check flags
        for flag, expected in reqs.get("flags", {}).items():
            if manager.window.get_flag(flag) != expected:
                met = False
                break
        if not met:
            continue

        # Check counters
        for counter, target in reqs.get("counters", {}).items():
            # Check scoped counter first, then global
            # We assume requirements counters are scoped to the quest if they exist there?
            # Or should we check both?
            # The user requirement implies scoped counters are preferred for quests.
            # Let's check scoped first.
            val = manager.window.game_state_controller.get_quest_counter(quest_id, counter)
            if val == 0.0: # If 0, maybe it's global? Or maybe it's just 0.
                # If we want to support global counters in quests too, we should check global if scoped is 0?
                # But what if scoped is legitimately 0?
                # Let's check if the key exists in counters dict?
                # GameStateController.get_quest_counter returns 0.0 default.
                # Let's check global as fallback if we assume implicit fallback.
                # But explicit is better.
                # For now, let's check global as well to support legacy quests using global counters.
                global_val = manager.window.get_counter(counter)
                val = max(val, global_val)

            if val < target:
                met = False
                break

        if met:
            complete_stage(manager, quest, stage, state, source="requirements")

