"""CLI command: ``mesh new_project <name> <dest>``

Creates a schema-valid blank Mesh project (``engine.project_scaffold`` + blank template).

Example::

    mesh new_project my_game C:/Games
    cd C:/Games/my_game && mesh play
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any


def _engine_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _inside_engine(path: Path) -> bool:
    root = _engine_root().resolve()
    return path == root or root in path.parents


def default_dest(dest: str | Path) -> Path:
    """Where to create a project when the user gave ``dest`` (``"."`` unless they chose one).

    New games stay out of the engine folder: run from inside it without a destination,
    they go to Documents/Mesh Projects instead.
    """
    chosen = Path(dest).resolve()
    if str(dest) == "." and _inside_engine(chosen):
        from engine.projects import default_projects_dir  # noqa: PLC0415

        projects = default_projects_dir()
        print(f"This is Mesh's own folder, and games are kept outside it: yours goes in {projects} (--dest picks another).")
        return projects
    return chosen


def _is_link(path: Path) -> bool:
    """A symlink, or a Windows junction (any reparse point); ``lstat`` never follows it."""
    try:
        st = path.lstat()
    except OSError:
        return False
    return path.is_symlink() or bool(getattr(st, "st_file_attributes", 0) & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT


def _bad_name(name: str) -> str | None:
    """Why ``name`` is not a single plain folder name, or None. Runs before anything is deleted."""
    if not name or name in {".", ".."}:
        return "it must be a folder name, not '.' or '..'"
    if "/" in name or "\\" in name or "\0" in name:
        return "it must not contain path separators"
    if os.name == "nt" and (":" in name or name != name.rstrip(" .")):
        return "it must not contain ':' or end in a dot or space on Windows"
    return None


def _nested_project(root: Path) -> Path | None:
    """The first independent Mesh project below ``root`` (a folder with a config.json), or None; links are not followed."""
    from engine.project_ownership import PROJECT_MARKER  # noqa: PLC0415

    pending = [root]
    while pending:
        for child in sorted(pending.pop().iterdir()):
            if child.is_dir() and not _is_link(child):
                if (child / PROJECT_MARKER).is_file():
                    return child
                pending.append(child)
    return None


def _empty_owned(project_dir: Path) -> Any:
    """Empty an existing project while owning it, and keep owning it: the ``Ownership`` (the caller releases it once the
    new project is made), or None (nothing deleted) if another process owns it (#462 RV-3, #917 T1c D-9).

    The lock file lives in ``.mesh/``, which is kept (a held lock file can't be deleted on Windows, and deleting a lock
    file is a race anyway) with the lock held; the folder itself is not removed. The new project is made in it under
    the same hold, so no other writer can own it between the delete and the new files. A writer starting from a folder
    deleted here has nothing left to write; one acquiring ``project_dir`` itself is the same lock and is refused.

    While it is emptied it has no ``config.json`` any more, so a writer in it would lock the project that encloses it
    (``ownership_root`` of the folder above). That project is held too, for the same time: ``mesh new X --dest P --force``
    over ``P/X`` is refused while Studio has ``P`` open. (Plain ``new`` empties nothing, so it takes no such hold.)
    """
    import shutil  # noqa: PLC0415
    from contextlib import ExitStack  # noqa: PLC0415

    from engine import project_ownership as po  # noqa: PLC0415

    held = ExitStack()
    try:
        starts = [project_dir.parent] if po.owner_of(project_dir.parent) is not None else []
        for start in [*starts, project_dir]:  # (the enclosing project first)
            held.callback(po.acquire(po.ownership_root(start), po.AUTHORING, wait=0.5).release)
    except (po.OwnedElsewhere, po.OwnershipUnavailable) as exc:
        held.close()
        print("[mesh] Error: " + po.refused_write("new --force", exc), file=sys.stderr)
        return None
    lock = po.lock_path(project_dir)

    def _remove(child: Path) -> None:
        if child.is_dir() and not _is_link(child):
            shutil.rmtree(child)
        else:
            child.unlink()

    emptied = False
    try:
        for child in project_dir.iterdir():
            if child.name != ".mesh":
                _remove(child)
        for child in lock.parent.iterdir():
            if child != lock:
                _remove(child)
        emptied = True
    finally:
        if not emptied:  # (failed part way: the project is let go as it is, as before)
            held.close()
    return held


def create_blank_project(name: str, dest: Path, *, template_id: str = "blank", force: bool = False) -> int:
    problem = _bad_name(name)
    if problem:
        print(f"[mesh] Error: invalid project name {name!r}: {problem}.", file=sys.stderr)
        return 1
    from engine.project_templates import list_templates

    known = [t.id for t in list_templates()]
    if template_id not in known:  # (demo_slice was retired in #656)
        print(f"[mesh] Error: no template {template_id!r}; templates: {', '.join(known)}.", file=sys.stderr)
        return 1
    # Exactly DEST/NAME: only DEST is resolved, so a link at NAME is seen, never followed.
    resolved_dest = dest.resolve()
    project_dir = resolved_dest / name
    if project_dir.parent != resolved_dest:
        print(f"[mesh] Error: '{project_dir}' is not directly inside '{resolved_dest}'.", file=sys.stderr)
        return 1
    if _is_link(project_dir):
        print(f"[mesh] Error: '{project_dir}' is a symlink or junction; refusing to use or replace it.", file=sys.stderr)
        return 1
    if _inside_engine(project_dir):
        print(f"[mesh] Error: '{project_dir}' is inside the Mesh engine folder. Keep games separate: "
              "pass --dest with a folder outside it (or run without --dest to use Documents/Mesh Projects).",
              file=sys.stderr)
        return 1

    held = None  # (the hold on an existing project being replaced: kept until the new one is made)
    if project_dir.exists():
        if not project_dir.is_dir():
            print(f"[mesh] Error: '{project_dir}' exists and is not a folder.", file=sys.stderr)
            return 1
        if any(project_dir.iterdir()):
            if not force:
                print(
                    f"[mesh] Error: '{project_dir}' already exists and is not empty. "
                    "Pass --force to overwrite.",
                    file=sys.stderr,
                )
                return 1
            if not (project_dir / "config.json").is_file():
                print(
                    f"[mesh] Error: '{project_dir}' is not a Mesh project (no config.json), "
                    "so --force will not delete it. Remove it yourself or pick another name.",
                    file=sys.stderr,
                )
                return 1
            nested = _nested_project(project_dir)
            if nested is not None:
                print(
                    f"[mesh] Error: '{project_dir}' contains another Mesh project at '{nested}'; "
                    "--force will not delete it. Move that project out first. Nothing was changed.",
                    file=sys.stderr,
                )
                return 1
            held = _empty_owned(project_dir)
            if held is None:
                return 1

    from engine.project_scaffold import create_project, validate_new_project_target

    try:
        if held is None:  # (an emptied one is valid by construction: only its lock file is left)
            valid, message = validate_new_project_target(project_dir)
            if not valid:
                print(f"[mesh] Error: {message}", file=sys.stderr)
                return 1

        create_project(project_dir, name, template_id=template_id)
    finally:
        if held is not None:
            held.close()
    try:
        shown = project_dir.relative_to(Path.cwd().resolve())
    except ValueError:
        shown = project_dir
    print(f"Created {project_dir}")
    print("Next:")
    print(f'  cd "{shown}"' if " " in str(shown) else f"  cd {shown}")  # (as in "Mesh Projects")
    print("  mesh play     walk around (WASD, E to talk)")
    print("  mesh edit     open it in Mesh Studio (F4 plays the room you are editing)")
    return 0


def register(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    parser = subparsers.add_parser(
        "new_project",
        help="Create a blank Mesh project from engine templates",
        description=(
            "Scaffold a schema-valid blank project using engine.project_scaffold.\n"
            "Example: python -m mesh_cli new_project my_game C:/Games"
        ),
    )
    parser.add_argument("name", help="Project name (also used as the window title)")
    parser.add_argument(
        "dest",
        nargs="?",
        default=".",
        help="Parent directory for the new project folder (default: current directory)",
    )
    parser.add_argument(
        "--template",
        default="blank",
        help="Template id from engine.project_templates (default: blank)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Remove an existing project directory before scaffolding",
    )


def handle(args: argparse.Namespace) -> int:
    dest = default_dest(getattr(args, "dest", "."))
    return create_blank_project(
        str(args.name),
        dest,
        template_id=str(getattr(args, "template", "blank")),
        force=bool(getattr(args, "force", False)),
    )
