"""Validation of the event names an authored behaviour config emits or listens for.

``EventConfigError`` names what is wrong and where; ``validate_event_type`` checks one event type string (present,
a string, not empty, letters, digits and underscores only). (This was the end of ``engine/gameplay_event_bus.py``,
which also held the retired ``GameplayEventBus``: T3g-2C.)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


# Validation errors for event configs
@dataclass(frozen=True, slots=True)
class EventConfigError:
    """Validation error for event configuration.

    Attributes:
        entity_id: ID of the entity with the error.
        behaviour_name: Name of the behaviour with the error.
        config_path: JSON path to the invalid config field.
        message: Human-readable error message.
        hint: Actionable fix suggestion.
    """

    entity_id: str
    behaviour_name: str
    config_path: str
    message: str
    hint: str = ""

    def __str__(self) -> str:
        base = f"[{self.entity_id}:{self.behaviour_name}] {self.config_path}: {self.message}"
        if self.hint:
            return f"{base} (hint: {self.hint})"
        return base


def validate_event_type(
    event_type: Any,
    *,
    entity_id: str = "",
    behaviour_name: str = "",
    config_path: str = "event_type",
) -> list[EventConfigError]:
    """Validate an event type string.

    Args:
        event_type: The event type to validate.
        entity_id: ID of the entity for error reporting.
        behaviour_name: Name of the behaviour for error reporting.
        config_path: JSON path for error reporting.

    Returns:
        List of validation errors (empty if valid).
    """
    errors: list[EventConfigError] = []

    if event_type is None:
        errors.append(EventConfigError(
            entity_id=entity_id,
            behaviour_name=behaviour_name,
            config_path=config_path,
            message="event_type is required",
        ))
        return errors

    if not isinstance(event_type, str):
        errors.append(EventConfigError(
            entity_id=entity_id,
            behaviour_name=behaviour_name,
            config_path=config_path,
            message=f"event_type must be a string, got {type(event_type).__name__}",
        ))
        return errors

    event_type = event_type.strip()
    if not event_type:
        errors.append(EventConfigError(
            entity_id=entity_id,
            behaviour_name=behaviour_name,
            config_path=config_path,
            message="event_type cannot be empty",
        ))
        return errors

    # Check for valid characters (alphanumeric, underscores)
    if not all(c.isalnum() or c == "_" for c in event_type):
        errors.append(EventConfigError(
            entity_id=entity_id,
            behaviour_name=behaviour_name,
            config_path=config_path,
            message="event_type must contain only alphanumeric characters and underscores",
        ))

    return errors
