"""The monster game's hook into a GameWindow (TD4, owner decision D5, plan Q7a).

``GameWindow.__init__`` makes one call, :func:`install_monster_extension`. It registers the game's egg incubation as a
walk listener on the window's ``game_state_controller``, so the core state and scaffold modules import nothing from
``engine.monster``. No plugin framework: what else the monster game hooks into the window goes into this function.
"""

from __future__ import annotations

from functools import partial
from typing import Any, Protocol

from engine.paths import resolve_monster_data_dir

from .data_load import MonsterCatalog, load_battle_terms, load_monster_catalog
from .egg_lifecycle import MONSTER_EGGS_KEY, tick_monster_eggs
from .overworld_egg_steps import record_overworld_walk_distance


class MonsterWindow(Protocol):
    """What the monster extension uses of a GameWindow: only this, not the whole window (TD3 rule)."""

    game_state_controller: Any
    # State the monster game adds to the window on first use (absent before: read with getattr).
    monster_catalog: Any
    battle_terms: Any


def install_monster_extension(window: MonsterWindow) -> None:
    """Install the monster game on ``window``: egg incubation steps from overworld walking. (A stand-in state controller
    without walk listeners, as some tests build a window with, gets no egg steps.)"""
    listeners = getattr(window.game_state_controller, "walk_listeners", None)
    if isinstance(listeners, list):
        listeners.append(partial(record_walk, window))


def record_walk(window: MonsterWindow, values: dict[str, Any], distance_px: float) -> None:
    """Quantize walked overworld distance into egg incubation steps; hatch the eggs whose steps run out."""
    steps = record_overworld_walk_distance(values, distance_px)
    if steps > 0:
        _tick_eggs(window, values, steps=steps)


def _battle_terms(window: MonsterWindow) -> Any:
    cached = getattr(window, "battle_terms", None)
    if cached is not None:
        return cached
    terms, result = load_battle_terms(resolve_monster_data_dir())
    resolved = terms if result.ok else terms
    window.battle_terms = resolved
    return resolved


def _tick_eggs(window: MonsterWindow, values: dict[str, Any], *, steps: int) -> None:
    eggs = values.get(MONSTER_EGGS_KEY)
    if not isinstance(eggs, list) or not eggs:
        return

    catalog = getattr(window, "monster_catalog", None)
    if not isinstance(catalog, MonsterCatalog):
        loaded, validation = load_monster_catalog(resolve_monster_data_dir())
        if not validation.ok or loaded is None:
            return
        catalog = loaded
        window.monster_catalog = catalog

    events = tick_monster_eggs(values, species_by_id=catalog.species, steps=max(1, int(steps)))
    console_log = getattr(window, "console_log", None)
    if not callable(console_log):
        return
    terms = _battle_terms(window)
    for event in events:
        display_name = str(event.species_id).replace("_", " ").replace("-", " ").title()
        console_log(terms.format_egg_hatched(name=display_name))
