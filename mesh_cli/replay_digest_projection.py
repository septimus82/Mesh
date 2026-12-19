"""Deterministic projection of replay artifacts into digest inputs.

The replay suite writes rich artifacts (timings, provenance, host metadata),
but golden digests should depend only on gameplay-relevant data. This module
provides pure projections used before hashing.
"""

from __future__ import annotations

from typing import Any

# Stable, reviewable projection policy used before hashing replay digest inputs.
# Keep this literal deterministically ordered; update ratchet tests when changed.
DIGEST_PROJECTION_POLICY: dict[str, tuple[str, ...]] = {
    "report_only_keys": (
        "env",
        "environment",
        "generated_at",
        "host",
        "platform",
        "provenance",
        "python_version",
        "report_meta_probe",
        "seed_ignored",
        "timing",
        "tool_version",
    ),
    "report_only_key_prefixes": ("timing",),
}


# Convenience constants for callers/tests.
REPORT_ONLY_KEYS: tuple[str, ...] = DIGEST_PROJECTION_POLICY["report_only_keys"]
REPORT_ONLY_KEY_PREFIXES: tuple[str, ...] = DIGEST_PROJECTION_POLICY["report_only_key_prefixes"]
_REPORT_ONLY_KEY_SET: frozenset[str] = frozenset(REPORT_ONLY_KEYS)


def _strip_report_only_keys(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _strip_report_only_keys(val)
            for key, val in sorted(value.items(), key=lambda item: str(item[0]))
            if str(key) not in _REPORT_ONLY_KEY_SET
            and not any(str(key).startswith(prefix) for prefix in REPORT_ONLY_KEY_PREFIXES)
        }
    if isinstance(value, list):
        return [_strip_report_only_keys(item) for item in value]
    return value


def project_event_for_digest(obj: Any) -> Any:
    """Project a single event-like object into digest-relevant content."""
    return _strip_report_only_keys(obj)


def project_events_for_digest(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return gameplay-relevant projection of events payload."""
    return [project_event_for_digest(event) for event in events]


def project_world_digests_for_digest(obj: Any) -> Any:
    """Project world-digest payload into digest-relevant content."""
    if isinstance(obj, list):
        return [_strip_report_only_keys(entry) for entry in obj]
    return _strip_report_only_keys(obj)


def project_final_state_for_digest(obj: Any) -> Any:
    """Project final-state payload into digest-relevant content."""
    projected = _strip_report_only_keys(obj)
    if isinstance(obj, dict) and not isinstance(projected, dict):
        return {}
    return projected


def _is_pristine_quest(quest: Any) -> bool:
    """Inactive with no progress: only empty/None values besides id and state."""
    if not isinstance(quest, dict) or quest.get("state") != "inactive":
        return False
    return not any(v for k, v in quest.items() if k not in ("quest_id", "state"))


def scope_quest_state(
    state: dict[str, Any],
    declared: tuple[str, ...] | list[str] = (),
    baseline: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Keep only the quests a replay is about (R-1).

    A quest is relevant when the replay declares it (starts it / is its episode quest) or when the replay changed it.
    "Changed" is against ``baseline``, the quest state the game had when the replay began (the game itself starts some
    quests, so inactive-with-no-progress says nothing); with no baseline, it is anything but status ``inactive`` with
    no progress. An untouched, undeclared catalogue quest is dropped, so adding unrelated quests does not move
    digests. A quest the replay should have advanced but did not is still caught: it differs from the golden
    (declared: wrong state; undeclared: missing from the snapshot where the golden has it).
    """
    quests = state.get("quests")
    if not isinstance(quests, dict):
        return state
    keep = set(declared)
    if baseline is None:
        scoped = {qid: q for qid, q in quests.items() if qid in keep or not _is_pristine_quest(q)}
    else:
        before = baseline.get("quests", {}) if isinstance(baseline.get("quests"), dict) else {}
        scoped = {qid: q for qid, q in quests.items() if qid in keep or before.get(qid) != q}
    return {**state, "quests": scoped}
