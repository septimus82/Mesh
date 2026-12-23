"""The monster game's hook into a GameWindow (TD4, owner decision D5, plan Q7a).

``GameWindow.__init__`` makes one call, :func:`install_monster_extension`. It gives the window the monster game's
battle mode, its battle and party-view methods and the debug-battle starters (TD4-G2), registers the game's egg
incubation as a walk listener on the window's ``game_state_controller`` (TD4-G1) and lists the debug-battle keys in the
console's hotkey help. So the core window, state, console and scaffold modules import nothing from ``engine.monster``.
No plugin framework: what else the monster game hooks into the window goes into this function.
"""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Any, Callable, Protocol, cast

from engine.paths import resolve_monster_data_dir

from .battle_mode import MonsterBattleMode
from .battle_model import MonsterInstance
from .collection import (
    add_caught_monster,
    ensure_monster_collection,
    load_battle_party_from_values,
    load_companion_mind_for_instance,
)
from .companion_mind import bonded_starter_companion_mind
from .data_load import MonsterCatalog, load_battle_terms, load_monster_catalog
from .egg_lifecycle import MONSTER_EGGS_KEY, tick_monster_eggs
from .overworld_egg_steps import record_overworld_walk_distance
from .party_menu import open_monster_party_view

if TYPE_CHECKING:
    from engine.game import GameWindow

# The debug-battle keys' lines in the console's hotkey help: (the line they follow, key, what it does). The keys
# themselves stay in engine.game_runtime.input_dispatch (owner decision 2026-12-22, "keep keys, park the move").
HOTKEY_HELP: tuple[tuple[str, str, str], ...] = (
    ("F2", "F7", "Start debug trainer monster battle (debug)"),
    ("F7", "F8", "Start debug companion monster battle (debug)"),
    ("F11", "F12", "Start debug wild monster battle (debug)"),
)


class MonsterWindow(Protocol):
    """What the monster extension uses of a GameWindow: only this, not the whole window (TD3 rule)."""

    game_state_controller: Any
    console_controller: Any
    scene_controller: Any
    engine_config: Any
    editor_controller: Any  # (with engine_config: what dev_tools_allowed reads)
    console_log: Callable[[str], None]
    # State and methods the monster game adds to the window (absent before the install or first use: read with getattr).
    monster_catalog: Any
    battle_terms: Any
    monster_battle_mode: Any
    monster_battle_mode_active: bool
    start_monster_battle: Callable[..., Any]
    end_monster_battle: Callable[..., Any]
    open_monster_party_view: Callable[[], Any]
    start_debug_monster_battle: Callable[[], Any]
    start_debug_trainer_monster_battle: Callable[[], Any]
    start_debug_companion_monster_battle: Callable[[], Any]


def install_monster_extension(window: MonsterWindow) -> None:
    """Install the monster game on ``window``: its battle mode and methods, the debug-battle starters, egg incubation
    steps from overworld walking and the debug keys' help lines. (A stand-in state controller or console without the
    lists, as some tests build a window with, gets no egg steps or help lines.)"""
    window.monster_battle_mode = MonsterBattleMode(cast("GameWindow", window))  # (the battle mode still takes a GameWindow)
    window.monster_battle_mode_active = False
    window.start_monster_battle = partial(start_monster_battle, window)
    window.end_monster_battle = partial(end_monster_battle, window)
    window.open_monster_party_view = partial(open_monster_party_view, window)
    window.start_debug_monster_battle = partial(start_debug_monster_battle, window)
    window.start_debug_trainer_monster_battle = partial(start_debug_trainer_monster_battle, window)
    window.start_debug_companion_monster_battle = partial(start_debug_companion_monster_battle, window)
    for hook, listener in (("walk_listeners", partial(record_walk, window)),
                           ("session_reset_listeners", window.monster_battle_mode.abandon)):
        listeners = getattr(window.game_state_controller, hook, None)
        if isinstance(listeners, list):
            listeners.append(listener)
    try:
        console = window.console_controller
    except AttributeError:  # (a stand-in window without a console, as some tests build: no help lines)
        return
    hotkey_help = getattr(console, "extension_hotkeys", None)
    if isinstance(hotkey_help, list):
        hotkey_help.extend(HOTKEY_HELP)


def start_monster_battle(window: MonsterWindow, **kwargs: Any) -> Any:
    """Start the runtime monster battle mode."""

    return window.monster_battle_mode.start_battle(**kwargs)


def end_monster_battle(window: MonsterWindow, result: Any | None = None) -> Any:
    """End the runtime monster battle mode."""

    return window.monster_battle_mode.end_battle(result)


def _debug_cheats_allowed(window: MonsterWindow) -> bool:
    """Debug battles and breeding change the game state: a developer launch only (S1 D4). Every route to them, F3's
    keys or any other, comes through here; a game as players run it (``main.py``, an export) is refused."""
    from engine.action_runtime.registry import dev_tools_allowed  # noqa: PLC0415  # registry imports UI modules

    if dev_tools_allowed(window):
        return True
    window.console_log("[Debug] Debug battles and breeding need a developer launch (mesh play)")
    return False


def start_debug_monster_battle(window: MonsterWindow) -> Any:
    """Start a fixture monster battle for MON-0f dogfooding."""

    if not _debug_cheats_allowed(window):
        return None

    mode = window.monster_battle_mode
    if mode is not None and getattr(mode, "active", False):
        return getattr(mode, "controller", None)

    catalog, validation = load_monster_catalog(resolve_monster_data_dir())
    if not validation.ok or catalog is None:
        window.console_log(f"[MonsterBattle] Catalog load failed: {'; '.join(validation.errors)}")
        return None
    try:
        player_species = catalog.species["sproutling"]
        opponent_species = catalog.species["shelltide"]
    except KeyError as exc:
        window.console_log(f"[MonsterBattle] Missing debug species: {exc}")
        return None
    fallback = MonsterInstance(player_species, level=8, known_moves=player_species.learnset)
    values: dict[str, Any] = {}
    controller = window.game_state_controller
    state = getattr(controller, "state", None)
    state_values = getattr(state, "values", None)
    if isinstance(state_values, dict):
        values = state_values
    party, party_instance_ids = load_battle_party_from_values(values, catalog.species, fallback=fallback)
    active = party[0]
    window.console_log("[MonsterBattle] Starting debug battle: Sproutling vs Shelltide")
    return window.start_monster_battle(
        player_monster=active,
        player_party=party,
        player_party_instance_ids=party_instance_ids,
        opponent_monster=MonsterInstance(opponent_species, level=6, known_moves=opponent_species.learnset),
        moves=catalog.moves,
        type_chart=catalog.type_chart,
        return_context={"source": "debug_key", "scene_path": getattr(window.scene_controller, "current_scene_path", "")},
    )


def start_debug_trainer_monster_battle(window: MonsterWindow) -> Any:
    """Start a fixture trainer battle with a multi-monster opponent team."""

    if not _debug_cheats_allowed(window):
        return None

    mode = window.monster_battle_mode
    if mode is not None and getattr(mode, "active", False):
        return getattr(mode, "controller", None)

    catalog, validation = load_monster_catalog(resolve_monster_data_dir())
    if not validation.ok or catalog is None:
        window.console_log(f"[MonsterBattle] Catalog load failed: {'; '.join(validation.errors)}")
        return None
    try:
        player_species = catalog.species["sproutling"]
        lead_species = catalog.species["shelltide"]
        bench_species = catalog.species["sproutling"]
    except KeyError as exc:
        window.console_log(f"[MonsterBattle] Missing debug species: {exc}")
        return None
    fallback = MonsterInstance(player_species, level=8, known_moves=player_species.learnset)
    values: dict[str, Any] = {}
    controller = window.game_state_controller
    state = getattr(controller, "state", None)
    state_values = getattr(state, "values", None)
    if isinstance(state_values, dict):
        values = state_values
    party, party_instance_ids = load_battle_party_from_values(values, catalog.species, fallback=fallback)
    opponent_party = [
        MonsterInstance(lead_species, level=7, current_hp=28, known_moves=lead_species.learnset),
        MonsterInstance(bench_species, level=5, current_hp=22, known_moves=bench_species.learnset),
    ]
    active = party[0]
    window.console_log("[MonsterBattle] Starting debug trainer battle: 2-monster opponent team")
    return window.start_monster_battle(
        player_monster=active,
        player_party=party,
        player_party_instance_ids=party_instance_ids,
        opponent_monster=opponent_party[0],
        opponent_party=opponent_party,
        moves=catalog.moves,
        type_chart=catalog.type_chart,
        return_context={"source": "trainer_debug_key",
                        "scene_path": getattr(window.scene_controller, "current_scene_path", "")},
    )


def start_debug_companion_monster_battle(window: MonsterWindow) -> Any:
    """Start a companion battle where the monster acts autonomously."""

    if not _debug_cheats_allowed(window):
        return None

    mode = window.monster_battle_mode
    if mode is not None and getattr(mode, "active", False):
        return getattr(mode, "controller", None)

    catalog, validation = load_monster_catalog(resolve_monster_data_dir())
    if not validation.ok or catalog is None:
        window.console_log(f"[MonsterBattle] Catalog load failed: {'; '.join(validation.errors)}")
        return None
    try:
        player_species = catalog.species["sproutling"]
        opponent_species = catalog.species["shelltide"]
    except KeyError as exc:
        window.console_log(f"[MonsterBattle] Missing debug species: {exc}")
        return None
    fallback = MonsterInstance(player_species, level=8, known_moves=player_species.learnset)
    values: dict[str, Any] = {}
    controller = window.game_state_controller
    state = getattr(controller, "state", None)
    state_values = getattr(state, "values", None)
    if isinstance(state_values, dict):
        values = state_values
    ensure_monster_collection(values)
    party, party_instance_ids = load_battle_party_from_values(values, catalog.species, fallback=fallback)
    if not party_instance_ids or party_instance_ids[0] is None:
        debug_monster = MonsterInstance(player_species, level=8, known_moves=player_species.learnset)
        stored = add_caught_monster(values, debug_monster)
        party = [debug_monster]
        party_instance_ids = [stored.instance_id]
    active = party[0]
    instance_id = str(party_instance_ids[0])
    mind = load_companion_mind_for_instance(values, instance_id)
    if mind is None:
        mind = bonded_starter_companion_mind()
    window.console_log("[MonsterBattle] Starting debug companion battle")
    return window.start_monster_battle(
        player_monster=active,
        player_party=party,
        player_party_instance_ids=party_instance_ids,
        opponent_monster=MonsterInstance(opponent_species, level=6, current_hp=40, known_moves=opponent_species.learnset),
        moves=catalog.moves,
        type_chart=catalog.type_chart,
        companion_mode=True,
        companion_mind=mind,
        return_context={
            "source": "companion_debug_key",
            "scene_path": getattr(window.scene_controller, "current_scene_path", ""),
            "player_instance_id": instance_id,
        },
    )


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
