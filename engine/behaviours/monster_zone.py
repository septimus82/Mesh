"""What the monster game's zones share (MonsterEncounterZone, BreedingShrineZone): a circle around the object that one named
sprite, usually the player, can walk into."""

from __future__ import annotations

import math
import random
from typing import Any

from engine.monster.data_load import MonsterCatalog, load_monster_catalog
from engine.paths import resolve_monster_data_dir

from .base import Behaviour


class MonsterZone(Behaviour):
    """A zone sets these from its own settings."""

    radius: float
    enabled: bool
    enabled_flag: str
    last_error: str = ""

    def _eligible(self) -> bool:
        """On, with no battle running and its flag (if it asks for one) set."""
        if not self.enabled:
            return False
        if getattr(getattr(self.window, "monster_battle_mode", None), "active", False):
            return False
        if not self.enabled_flag:
            return True
        getter = self.window.get_flag
        if not callable(getter):
            getter = getattr(self.window.game_state_controller, "get_flag", None)
        return bool(getter(self.enabled_flag, False)) if callable(getter) else False

    def _contains(self, target: Any) -> bool:
        dx = float(getattr(target, "center_x", 0.0)) - float(getattr(self.entity, "center_x", 0.0))
        dy = float(getattr(target, "center_y", 0.0)) - float(getattr(self.entity, "center_y", 0.0))
        return math.hypot(dx, dy) <= self.radius

    def _catalog(self) -> MonsterCatalog | None:
        """The window's monster catalog, read the first time. None: it can't be read (``last_error`` says why)."""
        catalog = getattr(self.window, "monster_catalog", None)
        if isinstance(catalog, MonsterCatalog):
            return catalog
        loaded, validation = load_monster_catalog(self.config.get("catalog_data_dir") or resolve_monster_data_dir())
        if not validation.ok or loaded is None:
            self.last_error = "; ".join(validation.errors)
            return None
        setattr(self.window, "monster_catalog", loaded)  # (state the monster game adds to the window)
        return loaded

    def _state_values(self) -> dict[str, Any]:
        values = getattr(getattr(self.window.game_state_controller, "state", None), "values", None)
        return values if isinstance(values, dict) else {}


def zone_rng(config: dict[str, Any], older_key: str) -> Any:
    """A zone's dice: the ``rng`` it was given, else seeded by ``seed`` (or its older name), else unseeded."""
    injected = config.get("rng")
    if hasattr(injected, "random"):
        return injected
    seed = config.get("seed", config.get(older_key))
    return random.Random() if seed is None or seed == "" else random.Random(int(seed))
