"""Project scaffolding utilities for Mesh Engine."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from . import json_io
from .logging_tools import get_logger
from .repo_root import bundled_file
from .save_runtime.storage import new_game_id

_LOG = get_logger("engine.project_scaffold")

_MAIN_PY = '''\
"""{name}: run the game with `python main.py` (or press Play in Mesh Studio)."""


def main() -> None:
    # The game runs from its own folder, wherever it was started from: its config, rooms
    # and saves are found from there (started elsewhere, it looked for config.json from
    # that folder upward and found none, or another's).
    import os

    os.chdir(os.path.dirname(os.path.abspath(__file__)))

    # The engine is imported here, after the DPI mode is set: pyglet fixes it when it
    # loads. Windows rescales the game on a scaled display unless config.json has
    # "native_pixels": true (or MESH_NATIVE_PIXELS=1): then it draws in the screen's own pixels.
    from engine.dpi_bootstrap import set_game_dpi_mode

    set_game_dpi_mode()

    from engine.config import load_config
    from engine.game import GameWindow
    from engine.game_runtime.scene_flow import start_game

    config = load_config()
    window = GameWindow(
        width=config.width,
        height=config.height,
        title=config.title,
        fullscreen=config.fullscreen,
        vsync=config.vsync,
        config=config,
        config_path="config.json",
        player_window=True,  # the player's window settings (windowed, fullscreen, size)
    )
    start_game(window, config)  # the main menu, else the world's start room and spawn
    window.run()


if __name__ == "__main__":
    main()
'''

# Every new project gets these: the starter art (tooling/make_starter_art.py), the older
# placeholder sheet earlier projects use (only a project that names it), and the door the editor
# uses when it links two rooms (engine.project_ops.DOOR_SPRITE).
_STARTER_FILES = (
    "assets/sprites/starter_hero.png",
    "assets/sprites/starter_villager.png",
    "assets/sprites/starter_sign.png",
    "assets/sprites/animated_player.png",
    "assets/sprites/door.png",
    "assets/tilesets/starter.png",  # project_ops.TILESET_SOURCE and its image
    "assets/tilesets/starter.json",
)

# The menus' and dialogue's sounds, which every game plays (pause menu, dialogue box): only the HD-2D starter had them,
# so a 2D game's menus were silent and logged "Failed to load sound" at every step (#422 H9.1). New projects get them;
# existing ones are left as they are (ensure_starter_files doesn't add them).
_UI_SOUNDS = tuple(f"assets/sounds/ui_{name}.wav" for name in ("open", "close", "click", "hover"))


# The placeholder sheet of projects made before Milestone 11 (provenance unverified): only those projects need it,
# so a project that never names it (an HD-2D starter) never gets it.
_LEGACY_PLACEHOLDER = "assets/sprites/animated_player.png"


def _names_legacy_placeholder(root: Path) -> bool:
    return any(_LEGACY_PLACEHOLDER.rsplit("/", 1)[1] in path.read_text(encoding="utf-8", errors="replace")
               for folder in ("packs", "assets") for path in (Path(root) / folder).rglob("*.json"))


def ensure_starter_files(root: Path) -> None:
    """Copy any missing starter file into an existing project (e.g. one made before maps)."""
    for rel_path in _STARTER_FILES:
        if not (Path(root) / rel_path).is_file():
            if rel_path == _LEGACY_PLACEHOLDER and not _names_legacy_placeholder(Path(root)):
                continue
            _copy_engine_asset(rel_path, Path(root))

# The monster template's files, as data: the scaffold doesn't import the monster game (TD4-G1). The audio is
# engine.monster.battle_audio.default_battle_audio_asset_paths(); tests/test_project_scaffold_contract.py fails if a
# path it lists isn't copied.
_MONSTER_STARTER_FILES = (
    "assets/data/monster_species.json",
    "assets/data/monster_moves.json",
    "assets/data/monster_type_chart.json",
    "assets/sprites/sproutling.png",
    "assets/sprites/shelltide.png",
    "assets/sprites/animated_player.png",
    "assets/music/dungeon_theme.wav",
    "assets/sounds/attack.wav",
    "assets/sounds/die.wav",
    "assets/sounds/hit.wav",
    "assets/sounds/ui_click.wav",
    "assets/sounds/ui_close.wav",
    "assets/sounds/ui_hover.wav",
    "assets/sounds/ui_open.wav",
)


# The item database every new project starts with (#652, owner decision D7), in engine.inventory's format: without
# one, pickups, shops and drops had no items to give. Edit assets/data/items.json to add more.
ITEMS_FILE = "assets/data/items.json"
STARTER_ITEMS: list[dict[str, Any]] = [
    {"id": "healing_potion", "name": "Healing Potion", "description": "Restores a small amount of health.",
     "icon": None, "stackable": True, "max_stack": 10, "tags": ["consumable"], "effects": {"heal": 2.0}},
    {"id": "rusty_sword", "name": "Rusty Sword", "description": "A dull blade, better than nothing.",
     "icon": None, "stackable": False, "max_stack": 1, "tags": ["equipment", "weapon"],
     "effects": {"tier": 1, "damage": 5}},
    {"id": "old_key", "name": "Old Key", "description": "It must open something.",
     "icon": None, "stackable": False, "max_stack": 1, "tags": ["quest"], "effects": {}},
]


def validate_new_project_target(root: Path) -> tuple[bool, str]:
    """Check if the target directory is valid for a new project.

    Returns:
        (valid, error_message)
    """
    if not root.exists():
        return True, ""

    if not root.is_dir():
        return False, f"Target path exists and is not a directory: {root}"

    ignored = {".git", ".gitignore", ".vscode", ".idea", ".DS_Store"}
    items = [item for item in root.iterdir() if item.name not in ignored]
    if items:
        return False, f"Target directory is not empty: {root}"

    return True, ""


def _copy_engine_asset(rel_path: str, dest_root: Path) -> None:
    src = bundled_file(rel_path)  # the source tree, or a pip install's share/mesh-engine
    dest = dest_root / rel_path
    if src is None:
        _LOG.warning("Engine starter asset missing: %s (not bundled with this install)", rel_path)
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)


def _engine_input_bindings() -> dict[str, Any]:
    config = bundled_file("config.json")
    try:
        if config is None:
            raise OSError("config.json is not bundled with this install")
        data = json.loads(config.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        _LOG.warning("Engine config.json unreadable; new project gets no input_bindings")
        return {}
    bindings = data.get("input_bindings") if isinstance(data, dict) else None
    return dict(bindings) if isinstance(bindings, dict) else {}


def create_project(root: Path, name: str, template_id: str = "blank") -> None:
    """Create a new Mesh project structure at the given root."""
    from .project_templates import apply_template

    _LOG.info("Creating new project '%s' at %s (template=%s)", name, root, template_id)

    root = root.resolve()
    root.mkdir(parents=True, exist_ok=True)

    dirs = [
        "packs/core_regions/scenes",
        "packs/core_regions/worlds",
        "assets/images",
        "assets/sprites",
        "assets/sounds",
        "assets/music",
        "assets/data",
        "artifacts",
    ]

    for directory in dirs:
        (root / directory).mkdir(parents=True, exist_ok=True)

    config: dict[str, Any] = {
        "content_roots": ["."],
        "width": 1280,
        "height": 720,
        "title": str(name),
        # Its exported game keeps its players' saves under this (engine.save_runtime.storage): made once, here.
        "game_id": new_game_id(str(name)),
        "start_scene": "packs/core_regions/scenes/start.json",
        "main_menu_scene": None,
        "world_file": "packs/core_regions/worlds/main.json",
        # Off by default: with no lights in the scene the screen renders near-black.
        # lighting_playground turns it back on alongside its lights.
        "lighting_enabled": False,
    }
    # Explicit bindings: the runtime would fall back to defaults for {}, but
    # `mesh check`'s wiring gate reads config.json and needs every required action.
    engine_bindings = _engine_input_bindings()
    if engine_bindings:
        config["input_bindings"] = engine_bindings

    json_io.write_json_atomic(root / "config.json", config)
    safe_name = " ".join(str(name).replace("\\", "/").replace('"', "'").split())  # it goes into a docstring
    (root / "main.py").write_text(_MAIN_PY.replace("{name}", safe_name), encoding="utf-8")

    world = {
        "id": "main",
        "name": "Main World",
        "start_scene": "start",
        "scenes": {
            "start": {
                "label": "Start",
                "path": "packs/core_regions/scenes/start.json",
                "tags": ["start"],
            },
        },
    }
    json_io.write_json_atomic(root / "packs/core_regions/worlds/main.json", world)
    # Empty catalogs validate-all requires; without them every new project fails it.
    json_io.write_json_atomic(root / "assets/prefabs.json", [])
    json_io.write_json_atomic(root / "assets/data/events.json", {"events": []})

    apply_template(root, template_id)
    if not (root / ITEMS_FILE).exists():  # (a template's own list is kept)
        json_io.write_json_atomic(root / ITEMS_FILE, {"items": STARTER_ITEMS})
    for rel_path in _STARTER_FILES:
        if rel_path == _LEGACY_PLACEHOLDER and not _names_legacy_placeholder(root):
            continue  # no template uses it: new projects get only Mesh's own art (and pip installs don't ship it)
        _copy_engine_asset(rel_path, root)
    for rel_path in _UI_SOUNDS:
        _copy_engine_asset(rel_path, root)
    # The monster game was a test project; only its own template ships its data.
    if template_id == "monster":
        for rel_path in _MONSTER_STARTER_FILES:
            _copy_engine_asset(rel_path, root)

    _LOG.info("Project created successfully.")
