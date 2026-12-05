"""Which rooms of a Mesh project the local server can host, and every reason it can't: a dry load of each room.

    python -m mesh_net.audit --project DIR [--world FILE]

Each room of the project's world file (else each ``packs/*/scenes/*.json`` and ``scenes/*.json``) is loaded as
``python -m mesh_net.server --project DIR --scene ROOM`` loads it: by mesh_net.scene_room.SceneRoom itself, whose
refusal checks name every reason they find (and, here, this engine's schema errors too), from a disposable copy of
the project (nothing of the project is written, no server starts). Then again as ``--strip-unsupported`` loads it
(a DEGRADED diagnostic, never real play): what that would leave out, or what still refuses it. Its doors are checked as the world server (mesh_net.world, N7)
checks them, and the world against that server's limits. Last, what the room has that runs nowhere online though it
may load: entities the engine's loader leaves out, behaviours this engine doesn't know (a game's own) and behaviours
the server ignores (drawn in the windows, doing nothing online: the server and each window print them too). Files
the project copy leaves out (links, junctions, hard links: scene_room.project_files) come first. The report is
Markdown, on stdout.
"""

from __future__ import annotations

import argparse
import sys
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any

from .scene_room import (
    DEGRADED,
    SceneRoom,
    Unsupported,
    config,
    disposable_project,
    ignored_lines,
    load_scene,
    project_files,
    strip_unknown,
)
from .world import KEY, MAX_INSTANCES, WORLD_FILE, _door, scene_file, world_rooms


def rooms_of(root: Path, world_file: str) -> dict[str, str]:
    """{room key: scene path} of the world file, else of every scene file in the project's scene folders."""
    listed = world_rooms(root, world_file)
    if listed:
        return {str(k): str(e.get("path")) if isinstance(e, dict) else "" for k, e in sorted(listed.items())}
    paths = sorted({*root.glob("packs/*/scenes/*.json"), *root.glob("scenes/*.json")})
    return {p.relative_to(root).as_posix(): p.relative_to(root).as_posix() for p in paths}


def refusals(path: Path, root: Path, strip: bool = False) -> tuple[list[str], list[str]]:
    """SceneRoom's own verdict on the room: (every refusal, what ``strip`` left out); no refusal: it loads."""
    try:
        room = SceneRoom(path, root, strip=strip, audit=True)
    except Unsupported as exc:
        return exc.reasons, []
    return [], room.stripped


def stripped(copy: Path, files: dict[str, bytes], rel: str) -> tuple[list[str], list[str]]:
    """The verdict as --strip-unsupported plays the room: its copy's files as the server's would be (strip_unknown),
    for this one load, then put back. (still refused, left out: what strip_unknown took off and SceneRoom's own)."""
    from engine.prefabs import get_prefab_manager  # noqa: PLC0415

    degraded = dict(files)
    unknown = strip_unknown(degraded, rel)
    changed = [k for k, v in degraded.items() if v is not files.get(k)]
    try:
        for k in changed:
            (copy / k).write_bytes(degraded[k])
        get_prefab_manager().load(force=True)  # (its prefabs as they now are)
        remaining, left = refusals(copy / rel, copy, strip=True)
    finally:
        for k in changed:
            (copy / k).write_bytes(files[k])
        get_prefab_manager().load(force=True)
    return remaining, [f"{u}: taken off" for u in unknown] + left


def doors(scene: dict[str, Any], rooms: dict[str, str]) -> list[str]:
    """Why the world server (N7) would refuse the room's doors (mesh_net.world's own door rule, each door)."""
    found = []
    for e in scene["entities"]:
        cfg = config(e, "SceneTransition")
        if cfg is None:
            continue
        try:
            door = _door(e, {**{k: e[k] for k in e if k in ("target_scene", "spawn_id")}, **cfg})
        except Unsupported as exc:
            found += exc.reasons
            continue
        if door.target not in rooms:
            found.append(f"door '{door.id}' leads to '{door.target}', which is not a room of this world")
    return found


def section(title: str, lines: list[str]) -> list[str]:
    return ["", f"**{title}**", *[f"- {line}" for line in lines]] if lines else []


def audit(project: Path, world_file: str = WORLD_FILE) -> str:
    """The report (Markdown) for every room of ``project``."""
    root = project.resolve()
    rooms = rooms_of(root, world_file)
    out = [f"# Online audit: {root.name}", "",
           f"What `python -m mesh_net.server --project {root.name} --scene ROOM` can host, room by room (mesh_net.audit).",
           ""]
    world = []
    if world_rooms(root, world_file):
        out.append(f"World file `{world_file}`: {len(rooms)} rooms.")
        if len(rooms) > MAX_INSTANCES:
            world.append(f"the world has {len(rooms)} rooms; the world server runs 1 to {MAX_INSTANCES}")
        world += [f"room key '{k}' is not a short lower-case key" for k in rooms if not KEY.fullmatch(k)]
    else:
        out.append(f"No world file (`{world_file}`): every scene file in the project's scene folders, {len(rooms)}.")
    out += ["", "World server (`--expedition`-style, N7): " + ("refused: " + "; ".join(world) if world else
                                                              "no world-level refusal") + ".", ""]
    rows, sections = [], []
    skipped: list[str] = []
    files = project_files(root, skipped)
    if skipped:
        out += ["Files a copy of the project leaves out (no server or window reads them; a room that needs one is "
                "refused or misses it):", *[f"- {line}" for line in skipped], ""]
    with disposable_project(files, scaffold=False) as copy:
        for key, rel in rooms.items():
            dropped: list[str] = []
            try:
                rel = scene_file(copy, rel)  # (inside the project, as the server's --scene)
                refused, _ = refusals(copy / rel, copy)
                _, scene = load_scene(copy / rel, [], dropped)
            except Unsupported as exc:
                rows.append(f"| {key} | refused (reasons: {len(exc.reasons)}) | refused | - | - |")
                sections += [f"## {key}", "", f"`{rel}`", *section("Refused by the server:", exc.reasons), ""]
                continue
            remaining, left = stripped(copy, files, rel) if refused else ([], [])
            unknown = strip_unknown(dict(files), rel)
            verdict = "**loads**" if not refused else f"refused (reasons: {len(refused)})"
            degraded = "-" if not refused else (f"loads (left out: {len(left)})" if not remaining
                                                else f"refused (reasons: {len(remaining)})")
            rows.append(f"| {key} | {verdict} | {degraded} | {len(dropped)} | {len(unknown)} |")
            part = [f"## {key}", "", f"`{rel}`: {len(scene['entities'])} entities the server keeps, "
                    f"{'HD-2D' if (scene.get('settings') or {}).get('hd2d') is not None else '2D'}.", ""]
            part += ["**The server loads it.**"] if not refused else section("Refused by the server:", refused)[1:]
            part += section(f"With `--strip-unsupported` ({DEGRADED}, never real play) it loads, leaving out:",
                            left if refused and not remaining else [])
            part += section(f"With `--strip-unsupported` ({DEGRADED}) still refused:", remaining)
            part += section("Doors the world server (N7) would refuse:", doors(scene, rooms))
            part += section("Entities this engine's loader leaves out (neither the server nor a window has them):",
                            dropped)
            part += section("Behaviours this engine doesn't know (a game's own; `--strip-unsupported` takes them off):",
                            unknown)
            part += section("Behaviours that do NOT run online (drawn in the windows, doing nothing):",
                            ignored_lines(scene))
            sections += [*part, ""]
    accepted = sum(1 for r in rows if "**loads**" in r)
    out += [f"{accepted} of {len(rooms)} rooms load as they are.", "",
            "| Room | Server | With --strip-unsupported (degraded diagnostic) | Entities left out | Unknown behaviours |",
            "|---|---|---|---|---|", *rows, "", *sections]
    return "\n".join(out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--project", type=Path, required=True, help="the Mesh project folder")
    parser.add_argument("--world", default=WORLD_FILE, help=f"its world file (default {WORLD_FILE})")
    args = parser.parse_args()
    if not args.project.is_dir():
        parser.error(f"{args.project} is not a folder")
    try:
        with redirect_stdout(sys.stderr):  # (the engine's own messages, as it loads each room)
            report = audit(args.project, args.world)
    except Unsupported as exc:  # (the world file itself: a link, a pipe, unreadable)
        parser.error(str(exc))
    print(report)


if __name__ == "__main__":
    main()
