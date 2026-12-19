"""Gameplay event emission helper with legacy fallback.

This module centralizes gameplay event emission policy:
- Emit on the window's ``event_bus`` (``MeshEventBus``); a bus-like context with its own ``emit`` is the fallback.
- The event_bus record carries ``source_entity``/``source_behaviour`` inside the payload when the caller names them
  (no timestamp or host metadata is injected).
"""

from __future__ import annotations

from typing import Any


def _explicit_attr(ctx: Any, name: str) -> Any:
    """Read only explicitly-defined attributes (avoids MagicMock auto attrs)."""
    try:
        return object.__getattribute__(ctx, name)
    except Exception:
        return None


def emit_gameplay_event(
    ctx: Any,
    event_type: str,
    payload: dict[str, Any] | None = None,
    *,
    source_entity_id: str | None = None,
    source_behaviour: str = "",
) -> Any:
    """Emit a gameplay event on the window's event bus.

    Args:
        ctx: Window/context object, or a bus-like object with ``emit``.
        event_type: Event type to emit.
        payload: Event payload dictionary.
        source_entity_id: Source entity identifier for gameplay bus events.
        source_behaviour: Source behaviour name for gameplay bus events.
    """
    if ctx is None:
        return None

    event_payload = dict(payload or {})
    legacy_bus = _explicit_attr(ctx, "event_bus")
    if legacy_bus is not None and hasattr(legacy_bus, "emit"):
        # The record the game's bus carries has its source inside the payload; an entry the caller already put
        # there wins.
        if source_entity_id:
            event_payload.setdefault("source_entity", str(source_entity_id))
        if source_behaviour:
            event_payload.setdefault("source_behaviour", str(source_behaviour))
        return legacy_bus.emit(event_type, **event_payload)

    if hasattr(ctx, "emit"):
        emit_fn = getattr(ctx, "emit")
        emit_payload = dict(event_payload)
        emit_payload.pop("source_entity", None)
        emit_payload.pop("source_behaviour", None)
        try:
            return emit_fn(
                event_type,
                source_entity=str(source_entity_id or ""),
                source_behaviour=str(source_behaviour or ""),
                **emit_payload,
            )
        except TypeError:
            return emit_fn(event_type, **event_payload)

    return None
