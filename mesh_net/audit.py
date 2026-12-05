"""Which rooms of a Mesh project the local server can host, and every reason it can't: a dry load of each room.

    python -m mesh_net.audit --project DIR [--world FILE]

Each room of the project's world file (else each ``packs/*/scenes/*.json`` and ``scenes/*.json``) is loaded as
``python -m mesh_net.server --project DIR --scene ROOM`` loads it: by mesh_net.scene_room.SceneRoom itself, whose
refusal checks name every reason they find (and, here, this engine's schema errors too), from a disposable copy of
the project (nothing of the project is written, no server starts). Then again as ``--strip-unsupported`` loads it:
what that would leave out, or what still refuses it. Its doors are checked as the world server (mesh_net.world, N7)
checks them, and the world against that server's limits. Last, what the room has that runs nowhere online though it
may load: entities the engine's loader leaves out, behaviours this engine doesn't know (a game's own) and behaviours
the server ignores (scenery there). The report is Markdown, on stdout.
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any

from .scene_room import (
    COMBAT,
    SceneRoom,
    Unsupported,
    behaviour_types,
    config,
    disposable_project,
    load_scene,
    project_files,
    strip_unknown,
)
from .world import KEY, MAX_INSTANCES, WORLD_FILE, _door, scene_file, world_rooms

# What the server runs of a room (SceneRoom, mesh_net.world), by the role an entity has there; every other behaviour
# an entity carries is scenery to it (ignored). The client window keeps Animator and the template's CameraFollow.
RUN_BY_ALL = ("Animator", "DoorLock", "SwitchInteract")
RUN_BY_TEMPLATE = ("CameraFollow", "Combat", "PlayerController")
RUN_BY_ENEMY = ("DropTable", "FloorRoute", "Health")  # (FloorRoute in an HD-2D room only)
RUN_BY_WORLD = ("SceneTransition",)  # doors: the world server (N7) only; one room's server ignores them
NOTES = {"SceneTransition": "a door only for the world server (N7)"}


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


def ignored(scene: dict[str, Any]) -> dict[str, list[str]]:
    """{behaviour: entity ids} of what the server runs nothing of in a loaded scene (RUN_BY_*)."""
    templates = [e for e in scene["entities"] if e.get("tag") == "player"]
    target = str({**COMBAT, **(config(templates[0], "Combat") or {})}["target_tag"]) if templates else COMBAT["target_tag"]
    hd2d = (scene.get("settings") or {}).get("hd2d") is not None
    found: dict[str, list[str]] = defaultdict(list)
    for e in scene["entities"]:
        names = behaviour_types(e)
        runs = {*RUN_BY_ALL, *RUN_BY_WORLD}
        if e.get("tag") == "player":
            runs.update(RUN_BY_TEMPLATE)
        if e.get("tag") == target and "Health" in names:
            runs.update(n for n in RUN_BY_ENEMY if n != "FloorRoute" or hd2d)
        for name in names:
            if name not in runs:
                found[name].append(str(e.get("id")))
    return dict(found)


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
    files = project_files(root)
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
            part += section("With `--strip-unsupported` it loads, leaving out:", left if refused and not remaining else [])
            part += section("With `--strip-unsupported` still refused:", remaining)
            part += section("Doors the world server (N7) would refuse:", doors(scene, rooms))
            part += section("Entities this engine's loader leaves out (neither the server nor a window has them):",
                            dropped)
            part += section("Behaviours this engine doesn't know (a game's own; `--strip-unsupported` takes them off):",
                            unknown)
            part += section("Behaviours the server ignores (scenery there):",
                            [f"{n}{' (' + NOTES[n] + ')' if n in NOTES else ''}: {', '.join(ids)}"
                             for n, ids in sorted(ignored(scene).items())])
            sections += [*part, ""]
    accepted = sum(1 for r in rows if "**loads**" in r)
    out += [f"{accepted} of {len(rooms)} rooms load as they are.", "",
            "| Room | Server | With --strip-unsupported | Entities left out | Unknown behaviours |",
            "|---|---|---|---|---|", *rows, "", *sections]
    return "\n".join(out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--project", type=Path, required=True, help="the Mesh project folder")
    parser.add_argument("--world", default=WORLD_FILE, help=f"its world file (default {WORLD_FILE})")
    args = parser.parse_args()
    if not args.project.is_dir():
        parser.error(f"{args.project} is not a folder")
    with redirect_stdout(sys.stderr):  # (the engine's own messages, as it loads each room)
        report = audit(args.project, args.world)
    print(report)


if __name__ == "__main__":
    main()
