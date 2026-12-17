from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import json_io
from .logging_tools import get_logger
from .repo_root import is_project_root
from .user_dir_guard import override, require_override

if TYPE_CHECKING:  # pragma: no cover
    from .game import GameWindow

logger = get_logger("engine.projects")

MAX_RECENTS = 8
_PROJECTS_ENV = "MESH_PROJECTS_PATH"


def user_data_dir() -> Path:
    """Where Mesh keeps per-user data (recent projects, logs): never inside the engine folder.

    ``MESH_USER_DIR`` overrides it (tests use a temporary one).
    """
    if override("MESH_USER_DIR"):
        return Path(override("MESH_USER_DIR"))
    require_override("MESH_USER_DIR", "Mesh's user data folder (recent projects, logs)")
    base = os.environ.get("APPDATA") if sys.platform == "win32" else os.environ.get("XDG_CONFIG_HOME")
    return Path(base) / "Mesh" if base else Path.home() / ".mesh"


def default_projects_dir() -> Path:
    """The folder new games go in unless the user picks another: Documents/Mesh Projects.

    ``MESH_PROJECTS_DIR`` overrides it (tests use a temporary one).
    """
    if override("MESH_PROJECTS_DIR"):
        return Path(override("MESH_PROJECTS_DIR"))
    require_override("MESH_PROJECTS_DIR", "the default projects folder")
    documents = Path.home() / "Documents"
    return (documents if documents.is_dir() else Path.home()) / "Mesh Projects"


def _is_web_runtime() -> bool:
    return sys.platform == "emscripten" or os.environ.get("PYGBAG") == "1"


def _normalize_root(root: str) -> str:
    text = str(root or "").strip()
    if not text:
        return ""
    try:
        path = Path(text).expanduser()
        if path.exists():
            path = path.resolve()
        return str(path)
    except Exception:  # noqa: BLE001  # REASON: invalid project-root path strings should fall back to the original text for later resolution
        return text


def _resolve_projects_path(path: str | Path | None = None) -> Path | None:
    if _is_web_runtime():
        return None
    if path is not None:
        return Path(path)
    env = (os.environ.get(_PROJECTS_ENV) or "").strip()
    if env:
        return Path(env)
    # Per user, not per checkout: the old repo-root projects.json meant the engine folder
    # changed whenever someone opened a project.
    return user_data_dir() / "projects.json"


def _read_payload(path: Path) -> dict[str, Any] | None:
    try:
        raw = json_io.read_json(path)
    except FileNotFoundError:
        return None
    except Exception:  # noqa: BLE001  # REASON: malformed project metadata payloads should fall back to no persisted projects payload
        return None
    if not isinstance(raw, dict):
        return None
    return raw


def _load_payload(path: Path) -> dict[str, Any]:
    payload = _read_payload(path)
    if payload is None:
        return {"version": 1, "recent_roots": [], "last_root": None}
    if not isinstance(payload.get("recent_roots"), list):
        payload["recent_roots"] = []
    return payload


def _write_payload(path: Path, payload: dict[str, Any]) -> None:
    json_io.write_json_atomic(path, payload)


def is_valid_project_root(path: Path) -> bool:
    """Whether ``path`` is a Mesh project's root (``repo_root.is_project_root``: a ``config.json`` or ``packs/``)."""
    return is_project_root(path)


def remove_recent_project(root: str) -> None:
    resolved = _resolve_projects_path()
    if resolved is None:
        return
    normalized = _normalize_root(root)
    if not normalized:
        return
    payload = _load_payload(resolved)
    recent = payload.get("recent_roots", [])
    if not isinstance(recent, list):
        recent = []

    # Filter out matches
    new_recent = [r for r in recent if _normalize_root(r) != normalized]

    # If change occurred, save
    if len(new_recent) != len(recent):
        payload["recent_roots"] = new_recent
        _write_payload(resolved, payload)


def get_recent_projects() -> list[str]:
    resolved = _resolve_projects_path()
    if resolved is None:
        return []
    payload = _load_payload(resolved)
    roots = payload.get("recent_roots", [])
    if not isinstance(roots, list):
        return []
    recent: list[str] = []
    seen: set[str] = set()
    for root in roots:
        normalized = _normalize_root(root)
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        recent.append(normalized)
        if len(recent) >= MAX_RECENTS:
            break
    return recent


def add_recent_project(root: str) -> None:
    resolved = _resolve_projects_path()
    if resolved is None:
        return
    normalized = _normalize_root(root)
    if not normalized:
        return
    payload = _load_payload(resolved)
    recent = payload.get("recent_roots", [])
    if not isinstance(recent, list):
        recent = []
    recent = [normalized] + [item for item in recent if _normalize_root(item) != normalized]
    recent = recent[:MAX_RECENTS]
    payload["recent_roots"] = recent
    payload["last_root"] = normalized
    payload["version"] = 1
    _write_payload(resolved, payload)


def set_last_project(root: str | None) -> None:
    resolved = _resolve_projects_path()
    if resolved is None:
        return
    payload = _load_payload(resolved)
    normalized = _normalize_root(root or "")
    payload["last_root"] = normalized or None
    payload["version"] = 1
    _write_payload(resolved, payload)


# ---------------------------------------------------------------------------------------- the project switch (T2a-2)
# (here, and not a module of its own: whatever imports what the switch needs and is imported by the main menu would
# join the engine's import cycle, which may only shrink.)
# Switch the running game to another project (TD3-T2a-2): what the main menu's project browser asks for, and what
# ``GameWindow.switch_project`` is. The body of ``MainMenuOverlay._apply_project_root``, moved here unchanged in order and
# effect: the overlay only calls it and shows the result.
#
# The steps, in this order (each only after the ones before it did not refuse):
#   1. refuse: the legacy editor is active (D-8), the game was launched for its own project, ``root`` is not a project,
#      or its config.json can't be read; nothing has changed;
#   2. flush the editor's autosave; select the project (``project_context.select``, source ``switch``); reset the path
#      caches; record it among the recent projects;
#   3. the window takes the project's config and world (``reload_config``); a standalone root pins the launch;
#   4. the window's saves, cutscenes and quests follow the project;
#   5. another project than the one open: the session is reset as New Game does it, ``switch_room_pending`` blocks save
#      and load until a room of the project loads, ``on_project_switched`` rebuilds what the window built from the old
#      project, and (the session reset) the project's start room is asked for.


@dataclass(frozen=True)
class SwitchResult:
    """What a switch did, for the caller to show. ``error`` is None when nothing was asked (an empty root), "" on
    success, else why it was refused (nothing changed). ``other_project``: a project other than the open one was
    chosen; ``reset_failed``: its session could not be reset, so its start room was not asked for."""

    ok: bool
    error: str | None = None
    other_project: bool = False
    reset_failed: bool = False


def switch_project(window: GameWindow, root: str, *, reload_config: Callable[[Any], None] | None = None) -> SwitchResult:
    """Switch ``window`` to the project at ``root``; a refusal changes nothing. ``reload_config(new_config)`` takes the
    project's config and reloads its world (default ``reload_project_config``; the main menu passes its own method)."""
    from engine.config import load_config  # noqa: PLC0415
    from engine.paths import reset_path_caches  # noqa: PLC0415
    from engine.project_context import select  # noqa: PLC0415
    from engine.repo_root import (  # noqa: PLC0415
        get_repo_root,
        is_project_root,
        is_standalone_project_root,
        launched_project_root_blocks_switch,
        pin_launched_project_root,
    )
    from engine.schema_validation import SchemaValidationError  # noqa: PLC0415

    root_text = str(root or "").strip()
    if not root_text:
        return SwitchResult(False)
    editor = getattr(window, "editor_controller", None)
    if editor is not None and getattr(editor, "active", False):
        # (#917 T1c-2, owner D-8: the editor holds its project and every legacy form writes the selected one; a switch
        # would write the new project under the old one's hold, or under none. Nothing changes. So the standalone-launch
        # block below never sees an active editor.)
        same = Path(root_text).resolve() == Path(get_repo_root()).resolve()
        return SwitchResult(False, f"{root_text} is the project the editor has open" if same else
                            f"{root_text} can't be opened: close the editor to open another project")
    if launched_project_root_blocks_switch(root_text):
        logger.info("[MainMenu] Ignoring project-root switch to '%s' during standalone launch", root_text)
        return SwitchResult(False, f"{root_text} can't be opened: this game was started for its own project")
    if not is_project_root(Path(root_text)):
        error = f"{root_text} isn't a Mesh project any more (no config.json or packs/)"
        logger.warning("[MainMenu] %s", error)
        return SwitchResult(False, error)
    try:  # (its own config.json, or the engine defaults based there when it has none: read before anything changes)
        new_config = load_config(str(Path(root_text).expanduser().resolve() / "config.json"))
    except (OSError, ValueError, SchemaValidationError) as exc:
        error = f"{root_text} can't be opened: its config.json can't be read ({exc})"
        logger.warning("[MainMenu] %s", error)
        return SwitchResult(False, error)

    # (optional: a minimal or headless window, as tools and tests build them, has no saves, cutscenes or quests to move;
    # a game's window always has all three. Looked up once, here.)
    saves = getattr(window, "save_manager", None)
    cutscenes = getattr(window, "cutscene_controller", None)
    quests = getattr(window, "quest_manager", None)

    flusher = getattr(editor, "_flush_workspace_autosave", None) if editor is not None else None
    if callable(flusher):
        flusher()
    previous_project = Path(get_repo_root()).resolve()  # (what the menu lists as "Use current repo")
    select(root_text, source="switch")
    reset_path_caches()
    add_recent_project(root_text)
    set_last_project(root_text)

    # Reload config and world from the new project root
    (reload_config or (lambda config: reload_project_config(window, config)))(new_config)
    if is_standalone_project_root(Path(root_text)):
        pin_launched_project_root(Path(root_text), config=window.engine_config)
        setattr(window, "standalone_launch", True)
    # The game's saves and cutscenes are the new project's now, not the folder Mesh runs in (#623); the item
    # database follows engine.paths.project_root by itself.
    # (each skipped when it lacks the method, as before)
    for owner, method in ((saves, "relocate"), (cutscenes, "load_project_cutscenes"), (quests, "relocate")):  # (quests: #675)
        action = getattr(owner, method, None)
        if callable(action):
            action()
    # (#675: another project starts as New Game does: none of the previous one's progress, nor its room, goes into
    # this one's saves. Choosing the project already open keeps the game going.)
    other = Path(root_text).expanduser().resolve() != previous_project
    fresh = True
    if other:
        fresh = reset_game_session(window)  # (on_project_switched doesn't reset the session again)
        # (#721: until a room of this project loads, the previous one's room is still built: no save or load)
        setattr(window, "switch_room_pending", True)
        # (#719: the window's effect presets, perks, lighting, day/night and mods are this project's)
        switched = getattr(window, "on_project_switched", None)
        if callable(switched):
            switched()
        if fresh:  # (else the last project's game must not reach this one's room or saves: it waits, reported)
            request_start_scene(window)
        hud = getattr(window, "player_hud", None)
        enqueue = getattr(hud, "enqueue_toast", None)
        if editor is not None and getattr(editor, "active", False) is True and callable(enqueue):
            enqueue(f"Switched to {Path(root_text).name}: its start room loads when the editor closes; "
                    "saving waits until then", seconds=6.0)
    return SwitchResult(True, "", other_project=other, reset_failed=not fresh)


def reload_project_config(window: GameWindow, new_config: Any) -> None:
    """The window takes the chosen project's config (its own ``config.json``, or the engine defaults based in its
    folder when it has none, a ``packs/``-only project; never a project found elsewhere, #910) and reloads its world."""
    from engine.migrations import migrate_payload  # noqa: PLC0415
    from engine.paths import resolve_path  # noqa: PLC0415
    from engine.world_controller import WorldController  # noqa: PLC0415

    window.engine_config = new_config

    world_file = getattr(new_config, "world_file", None)
    if world_file:
        try:
            path = resolve_path(world_file)
            if path.exists():
                raw = json.loads(path.read_text(encoding="utf-8"))
                raw = migrate_payload("world", raw)
                window.world_controller = WorldController(raw)
                logger.info("[MainMenu] Reloaded world '%s' from %s", window.world_controller.id, world_file)
            else:
                window.world_controller = None
                logger.warning("[MainMenu] World file not found: %s", world_file)
        except Exception as exc:
            window.world_controller = None
            logger.error("[MainMenu] Failed to reload world '%s': %s", world_file, exc)
    else:
        window.world_controller = None


def reset_game_session(window: GameWindow) -> bool:
    """What a new game starts with (``game_state_controller.reset_session``): a clean game state (flags, counters,
    values: inventory, room memory, quest progress; quests restart as in a fresh game) and none of the last
    session's hints, toasts, cutscene, fade or held keys. New Game, and a project switch (#675: the previous
    project's progress was saved into the new project's saves). False, logged and reported, when the game state can't
    be replaced: the old game must not go on as a "new" one (MAIN-001)."""
    from engine.game_state_controller import reset_session  # noqa: PLC0415

    try:
        reset_session(window)
    except Exception as exc:  # (any failure refuses the new game: the caller shows it; logged, reported)
        logger.exception("[Mesh][MainMenu] New game refused: the game state could not be reset")
        from engine.diagnostics import error as diag_error  # noqa: PLC0415

        diag_error("main_menu.new_game_refused",
                   f"New Game refused: the last game's state could not be cleared ({type(exc).__name__}: {exc})",
                   "engine.ui_overlays.main_menu_overlay")
        return False
    return True


def request_start_scene(window: GameWindow) -> bool:
    """Ask for the project's start scene on the next frame; False when it has none (or the window can't)."""
    from engine.game_runtime.scene_flow import resolve_game_start_scene  # noqa: PLC0415

    target_scene = resolve_game_start_scene(
        engine_config=getattr(window, "engine_config", None),
        world_controller=getattr(window, "world_controller", None),
    )

    requester = getattr(window, "request_scene_change", None)
    if callable(requester) and target_scene is not None:
        requester(target_scene)
        return True
    return False
