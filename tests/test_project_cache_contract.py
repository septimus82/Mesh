"""#719 / TD0 B-03, B-12 (TD2-S2): every module-level cache is cleared when the project changes, or is listed here
as project-safe.

A module-level cache is what TD0's ``globalstate.py`` scan counts, in engine/, mesh_cli/ and mesh_net/:
- a module-level container (a dict, list or set literal, comprehension or constructor) that its module changes
  (an item stored or deleted, a changing method called, or the name rebound through ``global``);
- a name rebound through ``global`` (a lazy singleton);
- a function under ``functools.lru_cache`` / ``functools.cache``.

It is registered when a function of the same module decorated with ``engine.paths.on_project_changed`` names it (for
an lru_cache: calls its ``cache_clear``). Every other one is in ``PROJECT_SAFE`` with the reason it can't serve the
last project's data (TD0 B-03 "checked and fine", process-wide registries, diagnostics). The list only shrinks: an
entry whose cache is gone or registered fails, and so does a longer list. A new module-level cache of project data
registers its clear function instead (the switch test: tests/test_project_switch_caches.py).

What the scan does not see (TD2-S2 leaves it as TD0 defined it): a container changed only by augmented assignment
(``_CACHE |= ...``) or through another name bound to it; a cache kept as a class attribute; ``lru_cache(...)(fn)``
written as a call rather than a decorator; an object built at import (``_instance = PrefabManager()``). And
"registered" means only that a function decorated with ``on_project_changed`` names the cache, not that it clears it.
"""

from __future__ import annotations

import ast
import functools
import re
from pathlib import Path

import pytest

pytestmark = [pytest.mark.fast]

REPO = Path(__file__).resolve().parents[1]
PACKAGES = ("engine", "mesh_cli", "mesh_net")
_MUTATORS = {"append", "extend", "update", "add", "setdefault", "pop", "clear", "insert", "remove", "discard",
             "popitem", "appendleft", "__setitem__"}
_CONTAINER_CALLS = {"dict", "list", "set", "defaultdict", "OrderedDict", "Counter", "deque", "WeakValueDictionary",
                    "WeakKeyDictionary", "WeakSet"}
_CACHE_DECORATOR = re.compile(r"(lru_cache|functools\.cache\b|^cache$)")

_REGISTRY = "the project-switch registry itself (engine.paths.on_project_changed)"
_PATHS = "the project root and content roots: reset by engine.paths.reset_path_caches / pin_config"
_REG = "a process-wide registry of engine code (behaviours, actions, migrations, routes): no project data"
_PROC = "process state (logging, DPI, the launch pin, the RNG/service registry): not read from a project"
_CONTENT = "keyed by the file's resolved path (and its change time or content): another project's file is another key"
_ROOM = "the running room's or window's state, rebuilt as a room loads: not kept across a project switch"
_DIAG = "the last attempt's diagnostics, overwritten by the next attempt (TD0 B-12: lifetime, not project data)"
_PURE = "a pure function's memo of its arguments (maths, engine data): the same answer in every project"
_ITEMS = "the item database: cleared by engine.paths._project_changed directly (#623)"
_EDITOR = "the editor's own UI state (thumbnails, recent commands, toasts), not project data"
_FONTS = "fonts given to pyglet this process: they can't be taken back"
_WARN_ONCE_PATH = "warn-once keyed by the missing file's absolute path: another project's file is another key"

# path::name -> why it can't serve the last project's data after a switch. Shrink only.
PROJECT_SAFE: dict[str, str] = {
    "engine/action_runtime/registry.py::_ACTIONS": _REG,
    "engine/action_runtime/registry.py::_REQUIRED": _REG,
    "engine/behaviours/__init__.py::_BUILTINS_LOADED": _REG,
    "engine/behaviours/animator.py::_composites": "bounded LRU keyed by the frame textures composited (objects): TD0 B-03 checked and fine",
    "engine/behaviours/registry.py::BEHAVIOUR_PARAM_DEFS": _REG,
    "engine/behaviours/registry.py::BEHAVIOUR_REGISTRY": _REG,
    "engine/behaviours/registry.py::_BEHAVIOUR_INFO": _REG,
    "engine/behaviours/registry.py::_NAME_ALIASES": _REG,
    "engine/cutscene_runtime/schema.py::_CUTSCENE_MIGRATIONS": _REG,
    "engine/dpi_bootstrap.py::_applied": _PROC,
    "engine/dpi_bootstrap.py::_native": _PROC,
    "engine/editor/command_palette_rank_model.py::_RECENT_COMMAND_IDS": _EDITOR,
    "engine/editor_palette_thumbs.py::_THUMB_META": _EDITOR,
    "engine/editor_palette_thumbs.py::_THUMB_PENDING": _EDITOR,
    "engine/editor_palette_thumbs.py::_THUMB_QUEUE": _EDITOR,
    "engine/editor/editor_draw_controller.py::_ghosting_cache": _ROOM,
    "engine/hd2d/glb.py::_shared": "bounded LRU keyed by the model's path and content hash: TD0 B-03 checked and fine",
    "engine/hd2d/renderer.py::_baked_rooms": "bounded LRU whose keys include the content: TD0 B-03 checked and fine",
    "engine/hd2d/renderer.py::_kept_grounds": "bounded LRU whose keys include the content: TD0 B-03 checked and fine",
    "engine/hd2d/river.py::ribbon": _PURE,
    "engine/hd2d/scatter.py::_lattice": _PURE,
    "engine/i18n.py::_ACTIVE_LOCALE": "the language chosen (set_locale), not read from a project; its tables clear (clear_locale_cache)",
    "engine/input_runtime/bindings.py::_CODE_TO_NAME": "arcade's key table, keyed to the key module it was built from",
    "engine/input_runtime/bindings.py::_KEY_MAPS_SOURCE": "arcade's key table, keyed to the key module it was built from",
    "engine/input_runtime/bindings.py::_KEY_NAME_TO_CODE": "arcade's key table, keyed to the key module it was built from",
    "engine/input_runtime/capture_key_router.py::_ROUTE_TABLE": _REG,
    "engine/input_runtime/capture_mouse_router.py::_MOUSE_ROUTES": _REG,
    "engine/interaction.py::_CYCLE": _ROOM,
    "engine/inventory.py::_ITEM_DB_CACHE": _ITEMS,
    "engine/inventory.py::_WARNED_MISSING": _WARN_ONCE_PATH,
    "engine/lighting/occluders.py::_ENTITY_OCCLUDER_CACHE": "a pure memo keyed by the occluder's points and place; also cleared as a room loads",
    "engine/lighting/occluders.py::_TILESET_SHAPES": _CONTENT,
    "engine/lighting/shadows.py::_LAST_SHADOW_BACKEND_DIAGNOSTICS": _DIAG,
    "engine/log_utils.py::_BOUND_LOGGERS": _PROC,
    "engine/log_utils.py::_CONFIGURED": _PROC,
    "engine/log_utils.py::_DETERMINISTIC": _PROC,
    "engine/log_utils.py::_HANDLER": _PROC,
    "engine/log_utils.py::_JSON_MODE": _PROC,
    "engine/log_utils.py::_LEVEL": _PROC,
    "engine/migrations.py::_MIGRATORS": _REG,
    "engine/paths.py::_CACHED_CONFIG": _PATHS,
    "engine/paths.py::_CONFIG_PINNED": _PATHS,
    "engine/paths.py::_CONTENT_INDEX": _PATHS,
    "engine/paths.py::_CONTENT_INDEX_ROOTS": _PATHS,
    "engine/paths.py::_CONTENT_ROOTS": _PATHS,
    "engine/paths.py::_CONTENT_ROOTS_SIG": _PATHS,
    "engine/paths.py::_PLAIN_ROOTS": _PATHS,
    "engine/paths.py::_PROJECT_CACHE_CLEARS": _REGISTRY,
    "engine/physics_runtime.py::_BROADPHASE_ENABLED": "an engine switch (set_broadphase_enabled), not read from a project",
    "engine/physics_runtime.py::_LAST_SOLID_SPRITES": _DIAG,
    "engine/project_ops_hd2d.py::_DRAWN": "keyed by the model object it holds (so its id is not reused), and bounded at 256",
    "engine/project_ops_hd2d.py::_MODELS_READ": _CONTENT,
    "engine/quest_runtime/validation.py::_QUEST_MIGRATIONS": _REG,
    "engine/project_context.py::_LAUNCHED_PROJECT_ROOT": "the launch pin: set again by a project switch (project_context.select, source launch)",
    "engine/save_runtime/io.py::_LAST_LOAD_ATTEMPT": _DIAG,
    "engine/save_runtime/io.py::_LAST_SAVE_ATTEMPT": _DIAG,
    "engine/save_runtime/schema.py::_MIGRATIONS": _REG,
    "engine/scene_controller_parts/entity_factory.py::_ENTITY_SPRITE_CLASSES": "sprite classes made per engine sprite base class",
    "engine/scene_render_pipeline.py::_FOOT_WIDTHS": "keyed by the picture (its texture atlas name, from the image, or the texture object)",
    "engine/schema_validation.py::_SCHEMA_CACHE": "the engine's own schemas: TD0 B-03 checked and fine",
    "engine/singletons.py::_REGISTRY": _PROC,
    "engine/studio_ui.py::_BRAND_TEXTURES": "Studio's own branding pictures (engine files)",
    "engine/studio_ui.py::_ICON_TEXTURES": "Studio's own icons (engine files)",
    "engine/swallowed_exceptions.py::_LAST_LOG_TS": _PROC,
    "engine/swallowed_exceptions.py::_SITES": _PROC,
    "engine/swallowed_exceptions.py::_SWALLOW_ONCE_TAGS": _PROC,
    "engine/text_draw.py::_text_scale": "the player's text size (runtime settings), not read from a project",
    "engine/ui_overlays/game_theme.py::_current": "keyed by the config object: a project switch loads a new one (TD0 B-03 checked and fine)",
    "engine/ui_overlays/game_theme.py::_registered_fonts": _FONTS,
    "engine/ui_overlays/hud.py::_toast_cache": "keyed by the theme style object, which follows the config object (game_theme._current)",
    "engine/ui_overlays/providers.py::_OVERLAY_PERF": "overlay timing statistics",
    "engine/water.py::_harmonics": _PURE,
    "engine/water.py::_turn": _PURE,
    "mesh_cli/legacy/registry.py::_TOOLING_BINDINGS": "engine functions bound for the CLI",
    "mesh_net/scene_room.py::behaviour_metadata": "the engine's behaviour list (mesh_net/behaviours.json)",
}
PROJECT_SAFE_MAX = 75


def _is_container(value: ast.expr | None) -> bool:
    if isinstance(value, (ast.Dict, ast.List, ast.Set, ast.DictComp, ast.ListComp, ast.SetComp)):
        return True
    if isinstance(value, ast.Call):
        func = value.func
        name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
        return name in _CONTAINER_CALLS
    return False


def _registered_names(tree: ast.Module) -> set[str]:
    """Names a function decorated with ``on_project_changed`` uses: globals it clears or rebinds, and the lru_cache
    functions whose ``cache_clear`` it calls."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
                ast.unparse(d).split(".")[-1] == "on_project_changed" for d in node.decorator_list):
            names.update(n.id for n in ast.walk(node) if isinstance(n, ast.Name))
            names.update(n.names[0] for n in ast.walk(node) if isinstance(n, ast.Global))
    return names


def module_caches(source: str) -> list[tuple[str, bool]]:
    """(name, registered) for each module-level cache in ``source``, sorted by name."""
    tree = ast.parse(source)
    containers: set[str] = set()
    for node in tree.body:
        targets: list[ast.expr] = []
        value: ast.expr | None = None
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        containers.update(t.id for t in targets if isinstance(t, ast.Name) and _is_container(value))
    mutated: set[str] = set()
    rebound: set[str] = set()
    cached: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Global):
            rebound.update(node.names)
        elif (isinstance(node, ast.Subscript) and isinstance(node.ctx, (ast.Store, ast.Del))
              and isinstance(node.value, ast.Name)):
            mutated.add(node.value.id)
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in _MUTATORS
              and isinstance(node.func.value, ast.Name)):
            mutated.add(node.func.value.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
                _CACHE_DECORATOR.search(ast.unparse(d)) for d in node.decorator_list):
            cached.add(node.name)
    found = (containers & (mutated | rebound)) | rebound | cached
    registered = _registered_names(tree)
    return [(name, name in registered) for name in sorted(found)]


@functools.cache
def _scan() -> dict[str, bool]:
    """path::name -> registered, for every module-level cache in the packages."""
    found: dict[str, bool] = {}
    for package in PACKAGES:
        for path in sorted((REPO / package).rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            rel = path.relative_to(REPO).as_posix()
            for name, registered in module_caches(path.read_text(encoding="utf-8-sig")):
                found[f"{rel}::{name}"] = registered
    return found


def test_every_module_level_cache_is_registered_or_listed_project_safe() -> None:
    unregistered = sorted(key for key, registered in _scan().items() if not registered and key not in PROJECT_SAFE)
    assert not unregistered, (
        "Module-level caches with no clear function registered for a project switch. If one holds project data, "
        "clear it in a function decorated with engine.paths.on_project_changed (#719); the list of project-safe "
        "ones only shrinks:\n" + "\n".join(unregistered))


def test_the_project_safe_list_only_shrinks() -> None:
    found = _scan()
    stale = sorted(key for key in PROJECT_SAFE if key not in found or found[key])
    assert not stale, "Gone, or registered now: delete these from PROJECT_SAFE (and lower PROJECT_SAFE_MAX):\n" + \
        "\n".join(stale)
    assert len(PROJECT_SAFE) == PROJECT_SAFE_MAX, "PROJECT_SAFE_MAX is the list's length: lower both together"


def test_the_scan_finds_a_cache_and_its_registration() -> None:
    planted = (
        "import functools\n"
        "from engine.paths import on_project_changed\n"
        "_TABLE: dict[str, str] = {}\n"
        "_SEEN = set()\n"
        "_CONSTANT = {'a': 1}\n"
        "_ONE = None\n"
        "def read(key):\n"
        "    global _ONE\n"
        "    _ONE = key\n"
        "    _TABLE[key] = key\n"
        "    _SEEN.add(key)\n"
        "@functools.lru_cache(maxsize=1)\n"
        "def ids():\n"
        "    return ()\n"
        "@on_project_changed\n"
        "def clear():\n"
        "    _TABLE.clear()\n"
        "    ids.cache_clear()\n"
    )
    assert module_caches(planted) == [("_ONE", False), ("_SEEN", False), ("_TABLE", True), ("ids", True)]
