"""``mesh saves import <folder> [--project Q]``: copy saves that landed in another folder into a project's saves (#910).

Before #910 a project chosen in the project browser without a ``config.json`` (or a ``config.json`` the resolver
missed) saved into the launch folder's project or ``./saves``. Those saves are never moved: this copies them, a file
at a time, into the save folder the game itself uses for the project (``engine.save_runtime.storage.resolve``:
``MESH_SAVE_DIR`` first, an exported game's per-player folder, else ``<project>/saves``). Copy only: the originals
are never changed, and nothing in the project is overwritten (a name already taken gets the next free one,
``<name>_2``...); a file the save folder already holds, byte for byte, is skipped as already imported (a second run
copies nothing). Each file is checked as the game reads it (a save slot by its restore policy; an older ``save_1`` /
``quick`` save by its own loader); one that doesn't read is skipped, named. The project is owned while it copies
(``engine.project_ownership``: refused while Mesh Studio or a tool has it).
"""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
from typing import Any


def register(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "saves",
        help="Save tools: import saves from another folder",
        description="Save tools for a project.",
    )
    sub = parser.add_subparsers(dest="saves_command", help="Saves subcommand")
    imp = sub.add_parser(
        "import",
        help="Copy the saves in a folder into a project's saves (never overwrites; the originals are kept)",
        description=(
            "Copy every save in FOLDER that loads into the project's save folder, one line per file. Copy only: "
            "FOLDER is left as it is, and a name the project already has gets the next free one (<name>_2...). "
            "Files that are not saves, don't load, or are already in the project (the same bytes) are skipped and "
            "named."
        ),
    )
    imp.add_argument("folder", help="The folder holding the saves (e.g. another project's saves folder)")
    imp.add_argument("--project", default=None,
                     help="The project to import into (default: the project of the current folder)")


def _project(raw: str | None) -> Path:
    from engine.repo_root import get_repo_root, is_project_root  # noqa: PLC0415

    root = Path(raw).expanduser().resolve() if raw else get_repo_root(start=Path.cwd(), strict=True)
    if not is_project_root(root):
        raise ValueError(f"{root} is not a Mesh project (no config.json or packs/)")
    return root


def _save_dir(project: Path) -> Path:
    from engine.config import load_config  # noqa: PLC0415
    from engine.save_runtime import storage  # noqa: PLC0415

    config = load_config(str(project / "config.json"))
    values = {key: getattr(config, key, None) for key in ("game_id", "title", "start_scene", "world_file")}
    return Path(storage.resolve(project, values).save_dir)


def _reads(path: Path) -> tuple[str | None, str]:
    """``(kind, why)``: ``"slot"`` or the older save's name (``OLDER_SAVES``) when ``path`` loads, else None and why."""
    from engine.save_manager import _OLDER_STEMS, _older_reads, _slot_file  # noqa: PLC0415
    from engine.save_runtime import io as save_io  # noqa: PLC0415
    from engine.save_runtime.restore_policy import SLOT_POLICY  # noqa: PLC0415

    if "." in path.stem:  # (a sidecar, backup or temp file: get_save_path's names never hold a ".")
        return None, "not a save (a save's name has no '.')"
    if path.stem.lower() in _OLDER_STEMS and not _slot_file(path):
        name = f"older:{path.stem.lower()}"
        return (name, "") if _older_reads(name, path) else (None, "an older save that doesn't load")
    if save_io.is_valid_payload_file(path, policy=SLOT_POLICY):
        return "slot", ""
    return None, "not a save slot that loads"


def _free_name(stem: str, taken: set[str], *, keep: bool) -> str | None:
    """``stem``, else ``stem_2``, ``stem_3``... (case-insensitively free: Windows). ``keep``: only ``stem`` (an older
    save is found by its own name) or None."""
    from engine.save_manager import _OLDER_STEMS  # noqa: PLC0415

    clean = "".join(c for c in stem if c.isalnum() or c in "_-") or "imported"
    if keep:
        return clean if f"{clean}.json".lower() not in taken else None
    candidates = ([clean] if clean.lower() not in _OLDER_STEMS else []) + [f"{clean}_{n}" for n in range(2, 10_000)]
    return next((name for name in candidates if f"{name}.json".lower() not in taken), None)


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def import_saves(folder: Path, project: Path) -> int:
    from engine import project_ownership as po  # noqa: PLC0415
    from engine.schema_validation import SchemaValidationError  # noqa: PLC0415

    source = folder.expanduser().resolve()
    if not source.is_dir():
        print(f"[Mesh][Saves] Nothing imported: {source} is not a folder")
        return 1
    try:
        target = _save_dir(project).resolve()
    except (OSError, ValueError, SchemaValidationError) as exc:  # (its config.json says where an export's saves go)
        print(f"[Mesh][Saves] Nothing imported: {project}'s config.json can't be read ({exc})")
        return 1
    if source == target:
        print(f"[Mesh][Saves] Nothing imported: {source} is the project's own save folder")
        return 1
    try:
        held = po.acquire(po.ownership_root(project), po.AUTHORING, wait=0.5)
    except (po.OwnedElsewhere, po.OwnershipUnavailable) as exc:
        print("[Mesh][Saves] " + po.refused_write("saves import", exc))
        return 1
    failed = 0
    with held:
        try:
            target.mkdir(parents=True, exist_ok=True)
            taken = {p.name.lower() for p in target.iterdir()}
            have = {_digest(p): p.name for p in target.glob("*.json") if p.is_file()}  # (what is in it already)
        except OSError as exc:
            print(f"[Mesh][Saves] Nothing imported: the save folder {target} can't be used ({exc})")
            return 1
        for path in sorted(source.glob("*.json")):
            if not path.is_file():
                continue
            kind, why = _reads(path)
            if kind is None:
                print(f"skipped {path.name}: {why}")
                continue
            try:
                digest = _digest(path)
            except OSError as exc:
                failed += 1
                print(f"failed {path.name}: {exc}")
                continue
            if digest in have:  # (a second run, or a copy made before: never a pile of duplicates)
                print(f"skipped {path.name}: already imported (the project's {have[digest]} is the same file)")
                continue
            name = _free_name(path.stem, taken, keep=kind != "slot")
            if name is None:
                print(f"skipped {path.name}: the project already has its own {path.name} (an older save keeps its name)")
                continue
            dest, created = target / f"{name}.json", False
            try:
                data, stat = path.read_bytes(), path.stat()
                with dest.open("xb") as out:  # (exclusive: never over a file, even one made since)
                    created = True
                    out.write(data)
                os.utime(dest, ns=(stat.st_atime_ns, stat.st_mtime_ns))  # (Continue orders by it, after the save's time)
            except OSError as exc:
                failed += 1
                print(f"failed {path.name}: {exc}")
                if created:  # (only the copy this run made, never a file that was there)
                    try:
                        dest.unlink()
                    except OSError as gone:
                        print(f"failed {path.name}: its partial copy {dest} couldn't be removed ({gone})")
                continue
            taken.add(dest.name.lower())
            have[digest] = dest.name
            print(f"imported {path.name} -> {dest}")
    return 1 if failed else 0


def handle(args: argparse.Namespace) -> int:
    if getattr(args, "saves_command", None) != "import":
        print("usage: mesh saves import <folder> [--project PROJECT]")
        return 2
    try:
        project = _project(getattr(args, "project", None))
    except ValueError as exc:
        print(f"[Mesh][Saves] Nothing imported: {exc}")
        return 1
    return import_saves(Path(str(args.folder)), project)
