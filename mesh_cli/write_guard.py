"""One guard for the CLI commands that write a project's files in place (#462 A-04).

Studio, ``author apply``, ``apply-plan`` and the AI/MCP paths own a project while they write it
(``engine.project_ownership``). The older commands listed here did not, so they could write behind an open Mesh
Studio. ``dispatch`` asks ``own_for_write`` once, before any handler runs: the command either owns the project of
every file it writes for its whole run or is refused (non-zero, nothing written). ``apply-plan`` / ``undo-last-plan``
and ``saves import`` take ownership themselves.

The set is a table, and so is where each one writes (``DESTINATIONS``, #887): a new in-place writer must be added to
both (``tests/test_cli_write_guard.py`` holds the cases).
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

# commands (``args.command``) that write project files, whatever their options
WRITE_COMMANDS = frozenset({"new-npc", "place-npc", "new-quest", "new-behaviour", "add-puzzle", "new-prefab",
                            "place-prefab", "polish", "lock-packs",
                            "init-content-pack", "build-demo", "dist", "index"})
# (command, subcommand) pairs, the subcommand read from ``<command>_command``
WRITE_SUBCOMMANDS = frozenset({("world", "add-scene"), ("world", "link-scenes"), ("room", "scaffold"),
                                 ("sprite", "import-sheet"), ("sprite", "import-aseprite"),
                                 ("assets", "fix-missing"), ("demo", "scaffold-objective")})
# scene-family handlers (``args.func.__name__``) that write the scene file
WRITE_SCENE_HANDLERS = frozenset({
    "_handle_new_scene", "_handle_edit_scene", "_handle_tidy_scene", "_handle_scene_create",
    "_handle_scene_tilemap_add_layer", "_handle_scene_tilemap_remove_layer", "_handle_scene_tilemap_init",
    "_handle_scene_tilemap_resize", "_handle_scene_tilemap_flood_fill", "_handle_scene_tilemap_fill_rect",
    "_handle_scene_tilemap_clear_rect", "_handle_scene_tilemap_paint", "_handle_scene_tilemap_brush",
    "_handle_scene_backgrounds_add_layer", "_handle_scene_backgrounds_remove_layer", "_handle_scene_add_placeholder",
    "_handle_scene_add_entity", "_handle_scene_add_triggerzone_objective", "_handle_scene_add_dialogue_choice_flag",
    "_handle_scene_stamp", "_handle_scene_macro_apply", "_handle_scene_prefab_reset"})


def writes_project(args: argparse.Namespace) -> bool:
    command = getattr(args, "command", None)
    if command in WRITE_COMMANDS:
        return True
    if (command, getattr(args, f"{command}_command", None)) in WRITE_SUBCOMMANDS:
        return True
    if (command, getattr(args, "assets_command", None)) == ("assets", "import-sprites"):
        return not getattr(args, "dry_run", False)
    if command == "golden-slice":
        return getattr(args, "golden_slice_command", None) == "scaffold" and not getattr(args, "dry_run", False)
    if command == "content":
        return getattr(args, "content_episode_command", None) == "new" and not getattr(args, "dry_run", False)
    if command == "doctor-assets":
        return bool(getattr(args, "fix", False))
    if command == "schema-fix-ids":
        return not getattr(args, "dry_run", False)
    if command == "migrate":
        return bool(getattr(args, "write", False))
    if command == "auto-wire-transitions":
        return bool(getattr(args, "apply", False))
    return getattr(getattr(args, "func", None), "__name__", "") in WRITE_SCENE_HANDLERS


# ------------------------------------------------------------- what each writer writes (#887)
# The guard owns the project of every file a command writes, found the way the command itself finds it: a path it
# opens as given (relative to the current folder), or one it looks up in the content roots (``resolve_path``), which
# follow the project of the current folder, ``MESH_REPO_ROOT`` or the project's ``content_roots``. Not the first path
# argument: ``world add-scene <B>/world.json --path scenes/x.json`` from inside A used to own A and write B.
HERE = Path(".")  # files a command writes in the current folder: its .mesh plan backups and history, mesh_index.json,
#                   default outputs (assets/prefabs.json, content.lock.json, ...)


def _given(value: object) -> list[Path]:
    """A path the command opens as given: relative to the current folder."""
    return [Path(value).expanduser()] if isinstance(value, str) and value.strip() else []


def _found(value: object) -> list[Path]:
    """A path the command looks up in the content roots (``engine.paths.resolve_path``)."""
    if not (isinstance(value, str) and value.strip()):
        return []
    from engine.paths import resolve_path  # noqa: PLC0415

    return [resolve_path(value.strip())]


def _in_world(world_file: Path, refs: list[object] | None = None, *, missing_ok: bool = False) -> list[Path]:
    """Scenes of a world, found as the world commands find them (``engine.tooling.world_scenes``, S9b): ``refs``
    (``missing_ok``: ones the command may create), or every scene it lists. If the command will refuse them (a world
    in no project or unreadable, a scene not in the world's project), the world's own path: it writes nothing then."""
    from engine.tooling import world_scenes  # noqa: PLC0415

    try:
        if refs is None:
            return list(world_scenes.world_scene_files(world_file).values())
        resolve = world_scenes.world_scene_resolver(world_file, missing_ok=missing_ok)
        return [resolve(ref.strip()) for ref in refs if isinstance(ref, str) and ref.strip()]
    except (OSError, ValueError):  # (WorldSceneError is a ValueError, and so is unreadable JSON)
        return [world_file]


def _polish(a: argparse.Namespace) -> list[Path]:
    # a scene: itself; a world (scenes + links): its scenes with --compact-scenes, found in the world's project;
    # --update-lock-audit: content.lock.json here; --export-graph PATH: that file (with no PATH it is only printed)
    scenes: list[Path] = []
    if a.compact_scenes:
        try:
            data = json.loads(Path(a.path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
        if isinstance(data, dict) and "scenes" in data and "links" in data:
            scenes = _in_world(Path(a.path))
    graph = [] if a.export_graph in (None, "-") else _given(a.export_graph)
    return [*_given(a.path), *scenes, *graph, *([HERE] if a.update_lock_audit else [])]


def _build_demo(_a: argparse.Namespace) -> list[Path]:
    # the scenes of worlds/main_world.json it compacts (polish --compact-scenes on that world, found in the world's
    # project, as _polish finds them) and dist/ here
    return [*_in_world(Path("worlds/main_world.json")), HERE]


def _doctor_assets(_a: argparse.Namespace) -> list[Path]:
    # --fix rewrites the scenes it finds under the repo root, found as the command finds it (strict: a folder in no
    # project is refused by the command, which then writes nothing, so it is owned where it runs)
    from engine.repo_root import get_repo_root  # noqa: PLC0415

    try:
        return [get_repo_root(start=Path.cwd(), strict=True)]
    except (OSError, ValueError):  # (the command reports the same failure and writes nothing)
        return [HERE]


def _scaffold_objective(a: argparse.Namespace) -> list[Path]:
    # the three scenes it edits, looked up in the content roots like every scene handler does
    return [path for name in ("start_scene", "interior_scene", "cellar_scene") for path in _found(getattr(a, name, None))]


def _auto_wire(a: argparse.Namespace) -> list[Path]:
    # the scenes the world lists, found in the world's project (the world itself isn't written)
    world = _found(a.world_path)
    return _in_world(world[0]) if world else []


def _link_scenes(a: argparse.Namespace) -> list[Path]:
    world = _found(a.world_path)
    return _in_world(world[0], [a.from_scene, a.to_scene]) if world else []


def _room_scaffold(a: argparse.Namespace) -> list[Path]:
    # the world, its from-scene and the new room, found in the world's project as room scaffold finds them (S9c)
    world = _found(a.world)
    return [*world, *_in_world(world[0], [a.from_scene, a.to_scene], missing_ok=True)] if world else []


def _schema_fix_ids(a: argparse.Namespace) -> list[Path]:
    from engine.tooling.schema_fix_ids import DEFAULT_PATTERNS, _iter_scene_paths  # noqa: PLC0415

    return _iter_scene_paths(Path(".").resolve(), a.paths or DEFAULT_PATTERNS)


def _fix_missing(a: argparse.Namespace) -> list[Path]:
    # the report (--out, relative to --repo-root) and the stubs or rewrites in the repo root (default: here)
    root = Path(str(a.repo_root or ".").strip() or ".")  # (an absolute --out is itself: ``root / out``)
    return [root / (str(a.out or "").strip() or "artifacts/asset_audit_fix.json"), root]


def _scene_file(a: argparse.Namespace) -> list[Path]:
    return _found(a.scene_path)


def _new_pack(a: argparse.Namespace) -> list[Path]:
    # the pack folder in the first content root, as pack_commands makes it: ``roots[0] / pack_id`` (so an absolute id,
    # or one with "..", is wherever it names)
    from engine.paths import get_content_roots  # noqa: PLC0415

    return [root / str(a.pack_id) for root in get_content_roots()[:1]]


# The PlanExecutor writers (place-npc, add-puzzle, edit-scene) also write the plan's backup and history in HERE/.mesh.
# HERE comes last: the projects are owned in this order, so a command refused for its target never touches the
# current folder's project.
DESTINATIONS: dict[str, Callable[[argparse.Namespace], list[Path]]] = {
    "new-npc": lambda a: _given(a.into),
    "place-npc": lambda a: [*_given(a.into), HERE],
    "new-quest": lambda a: _given(a.target or "assets/data/quests.json"),
    "new-behaviour": lambda a: [HERE],
    "add-puzzle": lambda a: [*_given(a.scene_path), HERE],
    "new-prefab": lambda a: [*(_given(a.from_scene) if a.remove_source else []), HERE],
    "place-prefab": lambda a: _given(a.into),
    "polish": _polish,
    "build-demo": _build_demo,
    "dist": _build_demo,  # (it runs build-demo's compaction and puts the result in dist/)
    "index": lambda a: [HERE],  # mesh_index.json, which new-scene and new-behaviour also write
    "doctor-assets": _doctor_assets,
    "demo scaffold-objective": _scaffold_objective,
    "lock-packs": lambda a: _given(a.out or "content.lock.json"),
    "init-content-pack": _new_pack,
    "world add-scene": lambda a: _found(a.world_path),
    "world link-scenes": _link_scenes,
    "room scaffold": _room_scaffold,
    "sprite import-sheet": lambda a: _given(a.out),
    "sprite import-aseprite": lambda a: _given(a.out),
    "assets fix-missing": _fix_missing,
    "assets import-sprites": lambda a: _found(a.out or "assets/prefabs.json"),
    "golden-slice": lambda a: [HERE],
    "content": lambda a: _given(a.out_dir),
    "schema-fix-ids": _schema_fix_ids,
    "migrate": lambda a: _given(a.path),
    "auto-wire-transitions": _auto_wire,
    "_handle_new_scene": lambda a: [*_given(a.name), HERE],
    "_handle_edit_scene": lambda a: [*_given(a.path), HERE],
    "_handle_tidy_scene": lambda a: _given(a.scene_path),
    "_handle_scene_prefab_reset": lambda a: _found(a.scene),
}  # every other scene handler: its scene_path, looked up in the content roots


def destination_rule(args: argparse.Namespace) -> Callable[[argparse.Namespace], list[Path]]:
    """The ``DESTINATIONS`` rule of a writing command. A writer with none raises ``KeyError`` here, before anything is
    written (``tests/test_cli_write_guard.py`` checks every writer the parser has)."""
    command, func = args.command, getattr(getattr(args, "func", None), "__name__", "")
    find = (DESTINATIONS.get(func) or DESTINATIONS.get(f"{command} {getattr(args, f'{command}_command', None)}")
            or DESTINATIONS.get(command))
    if find is None:
        if func not in WRITE_SCENE_HANDLERS:
            raise KeyError(f"mesh_cli.write_guard: no DESTINATIONS rule for the writer {command!r} ({func or '-'})")
        find = _scene_file
    return find


def destinations(args: argparse.Namespace) -> list[Path]:
    """The files (or folders) a writing command writes, found as the command finds them; the current folder if it
    names none (so a command that is refused for lack of its target is still refused where it runs)."""
    return destination_rule(args)(args) or [HERE]


def own_for_write(args: argparse.Namespace) -> tuple[bool, list[Any]]:
    """``(proceed, held)``: ``(True, [])`` for a command that writes nothing in place or only outside every Mesh
    project (no editor can own it), ``(True, held)`` once it owns the project of every file it writes (release each
    after), ``(False, [])`` once refused: one of them has another owner, and none is kept."""
    if not writes_project(args):
        return True, []
    from engine import project_ownership as po  # noqa: PLC0415  # (lazy: only when writing)
    from engine.repo_root import project_of  # noqa: PLC0415

    # the lock of whoever owns each file's project (#910: a packs/-only one too; inside a config.json one, that one's)
    roots = dict.fromkeys(po.ownership_root(project) for path in destinations(args)
                          if (project := project_of(path)) is not None)
    held: list[Any] = []
    try:
        for root in roots:  # (in DESTINATIONS order: the current folder's project last)
            held.append(po.acquire(root, po.AUTHORING, wait=0.5))
    except (po.OwnedElsewhere, po.OwnershipUnavailable) as exc:
        print("[Mesh][CLI] " + po.refused_write(str(args.command), exc))
    finally:
        if len(held) < len(roots):  # (refused, or interrupted while taking them: none is kept)
            for owner in held:
                owner.release()
    return (True, held) if len(held) == len(roots) else (False, [])
