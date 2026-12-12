"""Where a world's scene references point, for the commands that write those scenes (S9b, owner decision 2026-12-09).

``polish --compact-scenes``, ``auto-wire-transitions --apply`` and ``world link-scenes`` are given a world file and
write the scenes it lists; ``room scaffold`` (S9c) also finds its new room, stamp and door macro there (the stamp
and macro are only read: they may be outside the project, an absolute path or another content root's, #900 F1). A relative
reference resolves in the world's own project: the project that owns the world file
(``project_ownership.project_root``, the lookup the write guard uses), through that project's content roots
(``engine.paths.project_content_roots``), as the engine resolves it when that project is open. Never through the
current folder, ``MESH_REPO_ROOT`` or the content roots of the project the command runs in.

What can't be placed safely is refused (``WorldSceneError``, naming the reference) before anything is written: a world
in no project, a reference with no file in its project, or one that resolves outside it.

The commands and the write guard (``mesh_cli.write_guard``) both call this module, so the files the guard owns are
the files the command writes.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from engine.paths import project_content_roots, resolve_path


class WorldSceneError(ValueError):
    """A world's scene reference that can't be resolved in the world's project. Nothing is written."""


def world_project_roots(world_file: str | Path) -> tuple[Path, list[Path]]:
    """The project that owns ``world_file`` and its content roots; ``WorldSceneError`` if it is in no project."""
    from engine.editor.project_ownership import project_root  # noqa: PLC0415  # (heavy package: only when used)

    world = Path(world_file).resolve()
    project = project_root(world)
    if project is None:
        raise WorldSceneError(f"the world {world} isn't inside a Mesh project (no config.json above it), so its "
                              "scene references can't be resolved; nothing was changed")
    return project, project_content_roots(project)


def world_scene_resolver(world_file: str | Path, *, missing_ok: bool = False,
                         read_only: bool = False) -> Callable[[str], Path]:
    """A function resolving one scene reference of ``world_file`` in the world's project (or raising). ``missing_ok``:
    a reference with no file yet (a scene to create) resolves where it would be made, still inside the project.
    ``read_only``: a file the command only reads, found through the project's content roots but allowed outside it
    (an absolute path, a shared root such as ``../shared``); still never through the current folder."""
    from engine.editor.project_ownership import project_root  # noqa: PLC0415

    world = Path(world_file).resolve()
    project, roots = world_project_roots(world)

    def resolve(ref: str) -> Path:
        path = resolve_path(ref, roots=roots)
        if not (path.is_file() or (missing_ok and not path.exists())):
            raise WorldSceneError(f"the world {world} refers to {ref!r}, which isn't in its project {project} "
                                  f"(no file at {path}); nothing was changed")
        if not read_only and project_root(path) != project:
            raise WorldSceneError(f"the world {world} refers to {ref!r}, which resolves outside its project "
                                  f"{project} (to {path}); nothing was changed")
        return path

    return resolve


def world_scene_files(world_file: str | Path, data: dict[str, Any] | None = None) -> dict[str, Path]:
    """Every scene ``world_file`` lists (``scenes.<key>.path``; an entry with no path is skipped), resolved in the
    world's project. ``data``: the world's JSON if already read. Raises before returning if any can't be resolved."""
    if data is None:
        data = json.loads(Path(world_file).read_text(encoding="utf-8"))
    scenes = data.get("scenes") if isinstance(data, dict) else None
    entries = scenes.items() if isinstance(scenes, dict) else ()
    refs = {key: e["path"] for key, e in entries if isinstance(e, dict) and isinstance(e.get("path"), str) and e["path"]}
    if not refs:
        return {}
    resolve = world_scene_resolver(world_file)
    return {key: resolve(ref) for key, ref in refs.items()}
