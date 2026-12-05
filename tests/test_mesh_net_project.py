"""Online step 1: the local server hosts a room of any Mesh project (``--project DIR --scene ROOM``), the audit says which
rooms it can and why not (mesh_net.audit), and ``--strip-unsupported`` plays a refused room without what it names.

The project here is a small generic one built in tmp_path from the packaged co-op room (a wall of painted tiles, a
lever, a gate, a bandit) plus a world file; the scenes the audit reads add one unsupported feature of each kind."""

import asyncio
import copy
import json
import os
import subprocess
import sys
from contextlib import AsyncExitStack, ExitStack
from pathlib import Path

import pytest

from mesh_net import protocol as wire
from mesh_net.audit import audit
from mesh_net.client import connect
from mesh_net.playback import Playback
from mesh_net.scene_room import (
    COOP_SCENE,
    ROUNDING,
    Prediction,
    SceneRoom,
    Unsupported,
    activator_gate,
    check_state,
    coop_files,
    disposable_project,
    flag_gates,
    parse_input,
    project_files,
    strip_unknown,
)
from mesh_net.server import Server, project_room
from mesh_net.world import WORLD_FILE, scene_file
from tests.net_tmp import private_temp

pytestmark = [pytest.mark.integration]

REPO = Path(__file__).resolve().parents[1]
WALL_X = 416  # the co-op room's wall of painted tiles (and its gate): no player's feet pass it
BANDIT = "start_bandit_608_256_0_0"
GATED, BROKEN = "packs/core_regions/scenes/gated.json", "packs/core_regions/scenes/broken.json"


def write(root: Path, files: dict[str, bytes]) -> None:
    for rel, data in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(data)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A game project: the co-op room as its one world room, ``yard``."""
    root = tmp_path / "game"
    write(root, coop_files())
    world = {"id": "main", "scenes": {"yard": {"label": "Yard", "path": COOP_SCENE, "tags": []}}, "start_scene": "yard"}
    write(root, {WORLD_FILE: json.dumps(world).encode()})
    return root


def room_of(root: Path, scene: str = "yard", strip: bool = False, **kw) -> SceneRoom:
    """The room as the server's --project builds it: from a disposable copy of the project (``strip``: with what
    --strip-unsupported takes off its files)."""
    files, rel = project_files(root), scene_file(root, scene)
    if strip:
        strip_unknown(files, rel)
    with disposable_project(files, scaffold=False) as copy_root:
        return SceneRoom(copy_root / rel, copy_root, strip=strip, **kw)


def add_scene(root: Path, rel: str, edit) -> None:
    scene = json.loads((root / COOP_SCENE).read_text(encoding="utf-8"))
    edit(scene)
    write(root, {rel: json.dumps(scene).encode()})


def gated(scene: dict) -> None:
    """One of each thing --strip-unsupported may leave out, and things the server ignores or never sees."""
    scene["entities"][0] = {"id": "hero", "tag": "player", "x": 128.0, "y": 256.0, "behaviours": ["PlayerController"],
                            "sprite": "assets/sprites/starter_sign.png"}  # (no collider: Arcade's picture hit box)
    bandit = next(e for e in scene["entities"] if e["id"] == BANDIT)
    bandit["behaviours"] = [*bandit.get("behaviours", []), "Patrol"]
    sign = {"sprite": "assets/sprites/starter_sign.png", "solid": True, "y": 400.0}
    scene["entities"] += [
        {**sign, "id": "sign_raid", "x": 200.0, "require_flags": ["raid"]},
        {**sign, "id": "sign_calm", "x": 260.0, "forbid_flags": ["raid"]},
        {**sign, "id": "sign_after", "x": 320.0, "behaviours": ["ConditionalActivator"],
         "behaviour_config": {"ConditionalActivator": {"require_flags": ["raid"]}}},
        {"id": "walker", "prefab_id": "walker", "x": 300.0, "y": 150.0},  # (a game's own behaviour, from its prefab)
        {"id": "chatty", "prefab_id": "person", "x": 200.0, "y": 150.0},
        {"id": "odd", "x": 50.0, "y": 50.0, "behaviours": ["NoSuchBehaviour"]},  # (the engine's loader leaves it out)
        {"id": "door_e", "x": 100.0, "y": 100.0, "behaviours": ["SceneTransition"],
         "behaviour_config": {"SceneTransition": {"target_scene": "yard", "trigger_on_touch": False,
                                                  "allow_interact": True}}},
    ]


def broken(scene: dict) -> None:
    """A field this engine's schema doesn't have, and more networked objects than a snapshot carries."""
    lever = next(e for e in scene["entities"] if "SwitchInteract" in e.get("behaviours", []))
    scene["entities"] += [{**copy.deepcopy(lever), "id": f"lever_{i}", "y": 40.0 + i} for i in range(33)]
    scene["entities"][-1]["respawn"] = True


@pytest.fixture
def audited(project: Path) -> Path:
    """The project with the gated and broken rooms, a prefab carrying a game's own behaviour, and 9 world rooms."""
    prefabs = json.loads((project / "assets/prefabs.json").read_text(encoding="utf-8"))
    prefabs.append({"id": "walker", "display_name": "Walker", "tags": [],
                    "entity": {"behaviours": ["GameOwnWalker"], "solid": True, "sprite": "assets/sprites/door.png"}})
    write(project, {"assets/prefabs.json": json.dumps(prefabs).encode()})
    add_scene(project, GATED, gated)
    add_scene(project, BROKEN, broken)
    world = json.loads((project / WORLD_FILE).read_text(encoding="utf-8"))
    world["scenes"].update({"gated": {"path": GATED}, "broken": {"path": BROKEN}})
    world["scenes"].update({f"yard_{i}": {"path": COOP_SCENE} for i in range(6)})
    write(project, {WORLD_FILE: json.dumps(world).encode()})
    return project


def listing(root: Path) -> dict[str, tuple[int, int]]:
    return {p.relative_to(root).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns) for p in root.rglob("*")}


# --- project loading and containment --------------------------------------------------------------------------------


def test_a_room_is_found_by_world_key_or_path_and_only_inside_the_project(project: Path) -> None:
    assert scene_file(project, "yard") == COOP_SCENE
    assert scene_file(project, COOP_SCENE) == COOP_SCENE
    outside = project.parent / "outside.json"
    outside.write_bytes((project / COOP_SCENE).read_bytes())
    world = json.loads((project / WORLD_FILE).read_text(encoding="utf-8"))
    world["scenes"]["escape"] = {"path": "../outside.json"}
    write(project, {WORLD_FILE: json.dumps(world).encode()})
    for scene in ("../outside.json", str(outside), "packs/../../outside.json", "escape"):
        with pytest.raises(Unsupported, match="outside the project"):
            scene_file(project, scene)
    with pytest.raises(Unsupported, match="not a file"):
        scene_file(project, "packs/core_regions/scenes/missing.json")
    write(project, {".mesh/cache.bin": b"x", ".git/HEAD": b"x"})
    files = project_files(project)
    assert COOP_SCENE in files and WORLD_FILE in files
    assert not any(rel.startswith((".mesh/", ".git/")) for rel in files)


def test_a_file_linked_from_outside_the_project_is_neither_copied_nor_hosted(project: Path) -> None:
    outside = project.parent / "outside.json"
    outside.write_bytes((project / COOP_SCENE).read_bytes())
    link = project / "packs/core_regions/scenes/linked.json"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("this account can't make symbolic links")
    assert "packs/core_regions/scenes/linked.json" not in project_files(project)
    with pytest.raises(Unsupported, match="outside the project"):
        scene_file(project, "packs/core_regions/scenes/linked.json")


def test_the_server_hosts_a_project_room_on_loopback_without_writing_the_project(project: Path) -> None:
    room = room_of(project)
    before = listing(project)

    async def run(env: dict[str, str]) -> None:
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "mesh_net.server", "--project", str(project), "--scene", "yard", "--port", "0",
            cwd=REPO, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
        lines = []
        try:
            async with asyncio.timeout(60):
                while not (line := (await proc.stdout.readline()).decode()).startswith("Mesh room listening on"):
                    assert line, f"the server stopped: {lines}"
                    lines.append(line.strip())
            host, port = line.split()[-1].rsplit(":", 1)
            assert host == "127.0.0.1"
            assert f"Mesh scene {room.identity[:12]} ({COOP_SCENE})" in lines
            async with connect(int(port), check=lambda m: check_state(m, room.identity), check_input=parse_input) as a:
                row = next(r for r in a.state["players"] if r[0] == a.entity)
                assert (row[1], row[2]) == room.spawn
        finally:
            proc.kill()
            await proc.wait()

    with private_temp() as (env, _):  # (a killed server can't remove its copy of the project: its temp folder goes)
        asyncio.run(run(env))
    assert listing(project) == before


def test_a_conditional_activator_gate_counts_in_the_keys_the_behaviour_reads() -> None:
    """``flags``/``forbidden_flags`` and the entity's own data, as ConditionalActivator merges them: else a window
    hides the entity while the server keeps it solid."""
    gated = {"behaviours": ["ConditionalActivator"]}
    scene = {"settings": {}, "entities": [
        {**gated, "id": "a", "behaviour_config": {"ConditionalActivator": {"flags": ["raid"]}}},
        {**gated, "id": "b", "behaviour_config": {"ConditionalActivator": {"forbidden_flags": ["raid"]}}},
        {**gated, "id": "c", "flags": ["raid"]},
        {**gated, "id": "d"}]}
    assert flag_gates(scene)[2] == ["a", "b", "c"]
    assert activator_gate(scene["entities"][0]) == {"require_flags": ["raid"], "forbid_flags": []}
    assert activator_gate(scene["entities"][1]) == {"require_flags": [], "forbid_flags": ["raid"]}
    assert activator_gate({"id": "e"}) is None


def test_the_command_line_has_no_host_and_checks_its_options(monkeypatch: pytest.MonkeyPatch,
                                                             capsys: pytest.CaptureFixture[str]) -> None:
    from mesh_net import server

    for argv, says in ((["--host", "0.0.0.0"], "unrecognized arguments: --host"),
                       (["--project", "x"], "--project and --scene go together"),
                       (["--scene", "yard"], "--project and --scene go together"),
                       (["--strip-unsupported"], "--strip-unsupported needs --project"),
                       (["--coop", "--project", "x", "--scene", "yard"], "not with --coop")):
        monkeypatch.setattr(sys, "argv", ["mesh_net.server", *argv])
        with pytest.raises(SystemExit) as stop:
            server.main()
        assert stop.value.code == 2 and says in capsys.readouterr().err, argv


def test_the_listener_binds_the_loopback_address_only(project: Path) -> None:
    async def run() -> None:
        server = Server(room_of(project))
        await server.start(0)
        try:
            assert server.listener is not None
            assert [s.getsockname()[0] for s in server.listener.sockets] == ["127.0.0.1"]
        finally:
            await server.close()

    asyncio.run(run())


# --- authority over sockets -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("forged", [{"x": 900.0, "y": 900.0}, {"dx": 5}, {"entity": 99}])
def test_a_client_cannot_place_itself_the_server_position_wins(project: Path, forged: dict) -> None:
    room = room_of(project)

    async def run() -> None:
        server = Server(room)
        port = await server.start(0)
        checks = {"check": lambda m: check_state(m, room.identity), "check_input": parse_input}
        try:
            async with connect(port, **checks) as a:
                # A client that puts its own avatar somewhere: the next snapshot puts it back where the server has it.
                prediction = Prediction()
                prediction.start(room, a.state, a.entity)
                assert prediction.body is not None
                prediction.body.center_x += 300.0
                state = await a.receive()
                moved, _, _ = prediction.reconcile(state, a.entity)
                row = next(r for r in state["players"] if r[0] == a.entity)
                assert moved >= 299.0 and (prediction.body.center_x, prediction.body.center_y) == (row[1], row[2])
                # A frame that says where it is, steps further than a step or speaks for another: the server hangs up.
                frame = {**wire.input_frame(a.entity, 1, 1, 0, a.state["tick"] + 1), **forged}
                a.writer.write(wire.encode(frame))
                await a.writer.drain()
                with pytest.raises((EOFError, OSError, wire.Invalid)):
                    async with asyncio.timeout(5):
                        while True:
                            await a.receive()
            assert room.players == {}
            (_, kept), = server.offline.values()
            assert (kept.body.center_x, kept.body.center_y) == room.spawn  # never where the frame said
        finally:
            await server.close()

    asyncio.run(run())


def test_walking_into_the_project_rooms_wall_stops_at_it(project: Path) -> None:
    from engine.physics_model import footprint

    room = room_of(project)

    async def run() -> list[float]:
        server = Server(room)
        port = await server.start(0)
        xs = []
        try:
            async with connect(port, check=lambda m: check_state(m, room.identity), check_input=parse_input) as a:
                for _ in range(70):  # (one input a snapshot: the pace a client keeps)
                    await a.input(1, 0)
                    state = await a.receive()
                    xs.append(next(r[1] for r in state["players"] if r[0] == a.entity))
        finally:
            await server.close()
        return xs

    xs = asyncio.run(run())
    half = footprint(room.size[0], room.size[1])["w"] / 2
    assert xs[-1] > room.spawn[0] + 200  # it walked
    assert max(xs) + half <= WALL_X and len(set(xs[-10:])) == 1  # and the wall held it, there


def test_two_clients_each_converge_on_the_others_server_position(project: Path) -> None:
    room = room_of(project)

    async def run() -> None:
        server = Server(room)
        port = await server.start(0)
        loop = asyncio.get_running_loop()
        checks = {"check": lambda m: check_state(m, room.identity), "check_input": parse_input}
        try:
            async with AsyncExitStack() as stack:
                a = await stack.enter_async_context(connect(port, **checks))
                b = await stack.enter_async_context(connect(port, **checks))
                views = {a.entity: Playback(checks["check"]), b.entity: Playback(checks["check"])}
                for ticks, (da, db) in ((15, ((1, 0), (0, -1))), (25, ((0, 0), (0, 0)))):
                    for _ in range(ticks):
                        await a.input(*da)
                        await b.input(*db)
                        for c in (a, b):
                            views[c.entity].push(await c.receive(), loop.time())
                truth = {eid: (p.body.center_x, p.body.center_y) for eid, p in room.players.items()}
                assert truth[a.entity][0] > room.spawn[0] + 50 and truth[b.entity][1] < room.spawn[1] - 50
                for me, other in ((a, b), (b, a)):
                    row = next(r for r in me.state["players"] if r[0] == other.entity)
                    shown = views[me.entity].positions(loop.time())[other.entity]
                    for got in ((row[1], row[2]), (shown[0], shown[1])):
                        assert abs(got[0] - truth[other.entity][0]) <= 2 * ROUNDING + 0.01
                        assert abs(got[1] - truth[other.entity][1]) <= 2 * ROUNDING + 0.01
        finally:
            await server.close()

    asyncio.run(run())


# --- the audit and --strip-unsupported ------------------------------------------------------------------------------


def test_the_audit_names_every_unsupported_feature_of_every_room(audited: Path) -> None:
    report = audit(audited)
    assert "the world has 9 rooms; the world server runs 1 to 8" in report
    assert "7 of 9 rooms load as they are." in report
    yard, gated_part, broken_part = (report.split(f"## {k}\n")[1].split("\n## ")[0] for k in ("yard", "gated", "broken"))
    assert "**The server loads it.**" in yard
    refused = gated_part.split("**With")[0]
    for reason in ("entity 'sign_raid' depends on game flags", "entity 'sign_calm' depends on game flags",
                   "entity 'sign_after' depends on game flags (ConditionalActivator)",
                   f"the enemy '{BANDIT}' moves by Patrol", "the player template needs a sized box or circle collider"):
        assert reason in refused, reason  # (all of them: not only the first)
    assert "**With `--strip-unsupported` it loads, leaving out:**" in gated_part
    assert "door 'door_e' must be walked into" in gated_part
    left_out = gated_part.split("leaves out")[1].split("**")[1]  # (the engine's loader: GameOwnWalker from its prefab)
    assert "- walker: " in left_out and "GameOwnWalker" in left_out and "- odd: " in left_out
    assert "prefab 'walker' has the behaviour GameOwnWalker" in gated_part
    assert "entity 'odd' has the behaviour NoSuchBehaviour" in gated_part
    assert "- Dialogue: chatty" in gated_part
    assert "this engine's scene schema refuses it at '/entities/" in broken_part and "'respawn' was unexpected" in broken_part
    assert "more than 32 networked objects" in broken_part
    assert "**With `--strip-unsupported` still refused:**" in broken_part


def test_strip_unsupported_plays_a_fresh_game_of_the_room_and_names_all_it_left_out(
        audited: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(Unsupported) as refused:
        room_of(audited, "gated")
    assert len(refused.value.reasons) == 5
    room = room_of(audited, "gated", strip=True)
    assert "sign_raid" not in room.ids and "sign_calm" in room.ids  # (as with no flag set)
    assert BANDIT in room.enemies and {"walker", "odd"} <= set(room.ids)  # (their unknown behaviours taken off)
    assert "sign_after" in room.ids and all(b.mesh_entity_data.get("id") != "sign_after" for b in room.solids_ever())
    assert room.stripped == [
        "entity 'sign_raid' depends on game flags: left out, as with no flag set",
        "entity 'sign_calm' depends on game flags: shown, as with no flag set",
        "entity 'sign_after' depends on game flags (ConditionalActivator): hidden, so neither solid nor run, as with "
        "no flag set",
        "the player template 'hero' has no sized collider: it walks with its whole picture (32 x 32 px) as its box",
        f"the enemy '{BANDIT}' moves by Patrol, which this server does not run (online, only FloorRoute moves an enemy, "
        "in an HD-2D room): it would stand still here"]
    queue = {"depth": room.depth, "hold": room.hold, "drain": room.drain}
    cwd = os.getcwd()
    with ExitStack() as stack:
        hosted = project_room(stack, audited, "gated", queue, True, strip=True)
        assert hosted.identity == room.identity
        with pytest.raises(SystemExit, match=r"sign_raid(.|\n)*Patrol"):
            project_room(stack, audited, "gated", queue, True, strip=False)
    assert os.getcwd() == cwd
    out = capsys.readouterr().out
    assert all(f"Mesh stripped: {line}" in out for line in room.stripped)
    assert "Mesh stripped: prefab 'walker' has the behaviour GameOwnWalker" in out
    assert "Mesh stripped: entity 'odd' has the behaviour NoSuchBehaviour" in out
    assert room.identity != room_of(audited, "yard").identity
