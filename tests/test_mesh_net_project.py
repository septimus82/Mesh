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
    contained,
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
    scene["entities"][-1]["not_an_entity_field"] = True  # (no schema has it: C1 added respawn)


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
                   f"the enemy '{BANDIT}' moves by Patrol", "the player template needs a sized box or circle collider",
                   "entity 'walker' (", "entity 'odd' ("):
        assert reason in refused, reason  # (all of them: not only the first)
    assert "**With `--strip-unsupported` (DEGRADED (diagnostic), never real play) it loads, leaving out:**" in gated_part
    assert "door 'door_e' must be walked into" in gated_part
    left_out = gated_part.split("leaves out")[1].split("**")[1]  # (the engine's loader: GameOwnWalker from its prefab)
    assert "- 'walker' (" in left_out and "GameOwnWalker" in left_out and "- 'odd' (" in left_out
    assert "prefab 'walker' (assets/prefabs.json) has the behaviour GameOwnWalker" in gated_part
    assert "entity 'odd' has the behaviour NoSuchBehaviour" in gated_part
    assert "- Dialogue on 'chatty'" in gated_part
    assert "this engine's scene schema refuses it at '/entities/" in broken_part and "'not_an_entity_field' was unexpected" in broken_part
    assert "more than 32 networked objects" in broken_part
    assert "**With `--strip-unsupported` (DEGRADED (diagnostic)) still refused:**" in broken_part


def test_strip_unsupported_plays_a_fresh_game_of_the_room_and_names_all_it_left_out(
        audited: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(Unsupported) as refused:
        room_of(audited, "gated")
    assert len(refused.value.reasons) == 7  # (walker and odd: the engine's loader leaves them out)
    assert sum("this engine's loader leaves it out" in r for r in refused.value.reasons) == 2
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
    assert all(f"DEGRADED (diagnostic): {line}" in out for line in room.stripped)
    assert "DEGRADED (diagnostic): prefab 'walker' (assets/prefabs.json) has the behaviour GameOwnWalker" in out
    assert "DEGRADED (diagnostic): entity 'odd' has the behaviour NoSuchBehaviour" in out
    strip_lines = [line for line in out.splitlines() if "strip" in line.lower() or "taken off" in line
                   or "as with no flag set" in line or "stand still" in line]
    assert strip_lines and all(line.startswith("DEGRADED (diagnostic): ") or "DEGRADED (diagnostic): a diagnostic"
                               in line for line in strip_lines), strip_lines
    assert "Mesh does NOT run online (drawn in the windows, doing nothing): Dialogue on 'chatty'" in out
    assert room.identity != room_of(audited, "yard").identity


# --- review round 2: nothing unsupported is shown as working; the copy reads nothing outside the project ------------

WALL = "packs/core_regions/scenes/wall.json"
QUEUE = {"depth": None, "hold": None, "drain": None}


def test_an_entity_the_engines_loader_leaves_out_refuses_the_room_unless_degraded(project: Path) -> None:
    """A solid wall with a game's own behaviour: the loader drops it in a window and here; a room without it is not
    the room authored, so it is refused, named. Only the degraded diagnostic may go on without it, saying so."""
    add_scene(project, WALL, lambda s: s["entities"].append(
        {"id": "wall", "x": 300.0, "y": 256.0, "solid": True, "sprite": "assets/sprites/door.png",
         "behaviours": ["GameOwnWall"]}))
    with pytest.raises(Unsupported, match=r"entity 'wall' \(.*GameOwnWall.*\): this engine's loader leaves it out"):
        room_of(project, WALL)
    with disposable_project(project_files(project), scaffold=False) as root:  # (degraded, the behaviour still on)
        room = SceneRoom(root / WALL, root, strip=True)
    assert "wall" not in room.ids
    assert [line for line in room.stripped if line.startswith("entity 'wall' (")] == [
        next(line for line in room.stripped if "GameOwnWall" in line)]


def test_objects_a_window_hides_as_it_builds_them_refuse_the_room_even_degraded(project: Path) -> None:
    """TimeOfDayGate (its visibility) and a solid CoinPickup with a delay hide an object as a window builds it: here
    it would block, invisible. Refused, degraded or not; a TimeOfDayGate that leaves visibility alone isn't."""
    door = {"sprite": "assets/sprites/door.png", "solid": True, "y": 256.0}
    add_scene(project, WALL, lambda s: s["entities"].extend([
        {**door, "id": "night_wall", "x": 300.0, "behaviours": ["TimeOfDayGate"],
         "behaviour_config": {"TimeOfDayGate": {"start_hour": 20.0, "end_hour": 6.0}}},
        {**door, "id": "lamp", "x": 330.0, "behaviours": ["TimeOfDayGate"],
         "behaviour_config": {"TimeOfDayGate": {"affect_visibility": False}}},
        {**door, "id": "coin", "x": 360.0, "behaviours": ["CoinPickup"],
         "behaviour_config": {"CoinPickup": {"delay": 0.5}}}]))
    for strip in (False, True):
        with pytest.raises(Unsupported) as refused:
            room_of(project, WALL, strip=strip)
        reasons = refused.value.reasons
        assert any("'night_wall' is shown or hidden by the time of day (TimeOfDayGate)" in r for r in reasons), strip
        assert any("the solid 'coin' is hidden until its CoinPickup pops out" in r for r in reasons), strip
        assert not any("'lamp'" in r for r in reasons)


def test_what_a_room_shows_but_the_server_runs_nothing_of_is_printed_as_not_running(
        project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def extras(scene: dict) -> None:
        scene["entities"] += [
            {"id": "wanderer", "x": 300.0, "y": 150.0, "sprite": "assets/sprites/starter_sign.png",
             "behaviours": ["Wander", "Dialogue"]},
            {"id": "thorns", "x": 340.0, "y": 150.0, "sprite": "assets/sprites/starter_sign.png",
             "behaviours": ["DamageOnTouch"]}]
    add_scene(project, WALL, extras)
    room = room_of(project, WALL)  # (it loads: none of them blocks or hides anything)
    assert {"Wander on 'wanderer'", "Dialogue on 'wanderer'", "DamageOnTouch on 'thorns'"} <= set(room.ignored)
    with ExitStack() as stack:
        project_room(stack, project, WALL, QUEUE, True, strip=False)
    out = capsys.readouterr().out
    for line in ("Wander on 'wanderer'", "Dialogue on 'wanderer'", "DamageOnTouch on 'thorns'"):
        assert f"Mesh does NOT run online (drawn in the windows, doing nothing): {line}" in out
    assert "DEGRADED" not in out


def test_a_degraded_window_says_so_in_its_title_its_caption_and_its_output(
        audited: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    from types import SimpleNamespace

    from mesh_net import scene_client
    from mesh_net.demo import Arena

    seen: dict = {}
    monkeypatch.setattr(scene_client, "open_arena",
                        lambda files, size, make, rel, title="?": seen.update(title=title, rel=rel))
    scene_client.project_arena(audited, "gated", strip=True)
    assert seen == {"title": "Mesh local room - DEGRADED (diagnostic), not for real play", "rel": GATED}
    out = capsys.readouterr().out
    assert "DEGRADED (diagnostic): prefab 'walker' (assets/prefabs.json) has the behaviour GameOwnWalker" in out
    scene_client.project_arena(audited, "gated")
    assert seen["title"] == "Mesh local room" and "DEGRADED" not in capsys.readouterr().out
    shown = Arena.title_text(SimpleNamespace(marker="DEGRADED (diagnostic) | ", status="P1 | gate locked"))
    assert shown == "DEGRADED (diagnostic) | P1 | gate locked"


def test_the_server_help_calls_strip_a_degraded_diagnostic(monkeypatch: pytest.MonkeyPatch,
                                                           capsys: pytest.CaptureFixture[str]) -> None:
    from mesh_net import server

    monkeypatch.setattr(sys, "argv", ["mesh_net.server", "--help"])
    with pytest.raises(SystemExit):
        server.main()
    text = " ".join(capsys.readouterr().out.split())
    assert "a DEGRADED diagnostic" in text and "never for real play and not a compatibility mode" in text
    assert "anyway" not in text


def test_strip_cleans_every_prefab_source_the_engine_merges(audited: Path) -> None:
    pack = "packs/extra/data/prefabs.json"
    write(audited, {pack: json.dumps([{"id": "packed", "display_name": "Packed", "tags": [],
                                       "entity": {"behaviours": ["GameOwnPacked"]}}]).encode()})
    files = project_files(audited)
    lines = strip_unknown(files, GATED)
    assert ("prefab 'packed' (packs/extra/data/prefabs.json) has the behaviour GameOwnPacked, which this engine "
            "doesn't know (a game's own?)") in lines
    assert "GameOwnPacked" not in files[pack].decode() and "GameOwnWalker" not in files["assets/prefabs.json"].decode()


@pytest.mark.parametrize("kind", ["absolute", "drive", "unc", "parent"])
@pytest.mark.parametrize("where", ["picture", "map", "tileset", "tileset picture"])
def test_a_file_a_room_names_outside_the_project_is_never_read(project: Path, where: str, kind: str) -> None:
    """Pictures, the map, its tilesets and their pictures go through contained(): absolute, drive and network paths
    are refused before anything resolves, and a relative one that leaves the project (to a real file) is refused."""
    starter, map_rel = project / "assets/tilesets/starter.json", "packs/core_regions/maps/start.json"
    ext = ".png" if where in ("picture", "tileset picture") else ".json"
    (project.parent / f"outside{ext}").write_bytes(
        (project / "assets/tilesets/starter.png").read_bytes() if ext == ".png" else starter.read_bytes())
    up = {"picture": "../", "map": "../../../../", "tileset": "../../../../", "tileset picture": "../../../"}[where]
    path = {"absolute": str(project.parent / f"outside{ext}"), "drive": f"C:outside{ext}",
            "unc": f"\\\\server\\share\\outside{ext}", "parent": f"{up}outside{ext}"}[kind]
    if where == "picture":
        add_scene(project, WALL, lambda s: s["entities"].append(
            {"id": "sign", "x": 300.0, "y": 256.0, "solid": True, "sprite": path}))
    elif where == "map":
        add_scene(project, WALL, lambda s: s["tilemap"].update(path=path))
    elif where == "tileset":
        add_scene(project, WALL, lambda s: None)
        data = json.loads((project / map_rel).read_text(encoding="utf-8"))
        data["tilesets"][0]["source"] = path
        write(project, {map_rel: json.dumps(data).encode()})
    else:
        add_scene(project, WALL, lambda s: None)
        data = json.loads(starter.read_text(encoding="utf-8"))
        data["image"] = path
        write(project, {"assets/tilesets/starter.json": json.dumps(data).encode()})
    expected = "lies outside the project" if kind == "parent" else "is an absolute, drive or network path"
    with pytest.raises(Unsupported, match=expected):
        room_of(project, WALL)


def test_a_copy_follows_no_link_junction_or_hard_link_and_names_each(
        project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    outside = tmp_path / "outside_dir"
    outside.mkdir()
    (outside / "secret.json").write_text("{}", encoding="utf-8")
    (tmp_path / "borrowed.json").write_text("{}", encoding="utf-8")
    try:
        if sys.platform == "win32":  # (a junction needs no privilege; a symbolic link may)
            import _winapi

            _winapi.CreateJunction(str(outside), str(project / "assets/junction"))
            _winapi.CreateJunction(str(project), str(project / "assets/loop"))  # (one back into the project)
        else:
            (project / "assets/junction").symlink_to(outside, target_is_directory=True)
            (project / "assets/loop").symlink_to(project, target_is_directory=True)
        os.link(tmp_path / "borrowed.json", project / "assets/borrowed.json")  # (a second name of an outside file)
    except OSError as exc:
        pytest.skip(f"this file system can't make the links: {exc}")
    skipped: list[str] = []
    files = project_files(project, skipped)
    assert not any(rel.startswith(("assets/junction/", "assets/loop/")) or rel == "assets/borrowed.json" for rel in files)
    assert COOP_SCENE in files
    assert skipped == ["'assets/borrowed.json' is a hard link (one of 2 names of a file): not copied",
                       "'assets/junction/' is a link or junction: not copied",
                       "'assets/loop/' is a link or junction: not copied"]
    assert all(line in audit(project) for line in skipped)
    write(project, {".mesh/room.json": (project / COOP_SCENE).read_bytes()})  # (a scene the copy never takes)
    with ExitStack() as stack, pytest.raises(SystemExit) as refused:
        project_room(stack, project, ".mesh/room.json", QUEUE, True, strip=False)
    assert "scene '.mesh/room.json' is not among the files a copy of the project takes" in str(refused.value)
    assert "'assets/junction/' is a link or junction: not copied" in str(refused.value)
    with ExitStack() as stack:
        project_room(stack, project, "yard", QUEUE, True, strip=False)
    assert "Mesh did not copy: 'assets/loop/' is a link or junction: not copied" in capsys.readouterr().out


def test_a_conditional_activator_reads_malformed_flag_lists_as_the_behaviour_does(project: Path) -> None:
    """ConditionalActivator stringifies a list's items and splits a string on "," and ";": else a window hides an
    object (a flag "1" is never set) that the server keeps solid."""
    gated_ = {"behaviours": ["ConditionalActivator"]}
    assert activator_gate({**gated_, "behaviour_config": {"ConditionalActivator": {"require_flags": "raid; night ,"}}}) \
        == {"require_flags": ["raid", "night"], "forbid_flags": []}
    assert activator_gate({**gated_, "flags": [1, " x ", None, ""]}) == {"require_flags": ["1", "x"], "forbid_flags": []}
    add_scene(project, WALL, lambda s: s["entities"].append(
        {**gated_, "id": "odd_sign", "x": 300.0, "y": 256.0, "solid": True, "sprite": "assets/sprites/door.png",
         "behaviour_config": {"ConditionalActivator": {"require_flags": [1]}}}))
    room = room_of(project, WALL, strip=True)
    assert all(b.mesh_entity_data.get("id") != "odd_sign" for b in room.solids_ever())  # (hidden, as in a window)


# --- review round 3 ----------------------------------------------------------------------------------------------


def test_a_world_window_title_shows_its_disconnect_and_refusal_status() -> None:
    """WorldArena's own caption() is the party line its status is made from: the shared loop's title must not call
    that name, or a disconnect or a refusal never shows."""
    import inspect

    from mesh_net.demo import Arena
    from mesh_net.world_client import WorldArena

    arena = WorldArena.__new__(WorldArena)
    arena.marker = ""
    for status in ("Disconnected | R resume / N new", "Refused: this window plays the HD-2D room in 2D | N new"):
        arena.status = status
        assert arena.title_text() == status
    loop = inspect.getsource(Arena.run)
    assert "self.title_text()" in loop and "self.caption()" not in loop


def test_a_door_does_not_run_on_one_rooms_server_and_is_said_to_but_runs_on_the_world_server(
        project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from mesh_net.scene_room import ignored_lines

    add_scene(project, WALL, lambda s: s["entities"].append(
        {"id": "door_e", "x": 100.0, "y": 100.0, "behaviours": ["SceneTransition"],
         "behaviour_config": {"SceneTransition": {"target_scene": "yard"}}}))
    assert "SceneTransition on 'door_e' (a door only for the world server (N7))" in room_of(project, WALL).ignored
    with ExitStack() as stack:
        project_room(stack, project, WALL, QUEUE, True, strip=False)
    assert "doing nothing): SceneTransition on 'door_e' (a door only for the world server (N7))" in capsys.readouterr().out
    scene = json.loads((project / WALL).read_text(encoding="utf-8"))
    assert not any(line.startswith("SceneTransition") for line in ignored_lines(scene, world=True))


def test_only_links_and_junctions_count_as_indirection_not_other_reparse_points(monkeypatch: pytest.MonkeyPatch) -> None:
    """A deduplicated or cloud file is a reparse point too, but its content is its own: copied, not skipped."""
    import stat
    from types import SimpleNamespace

    from mesh_net import scene_room

    for tag, link in ((scene_room.LINK_TAGS[0], True), (scene_room.LINK_TAGS[1], True),
                      (0xA000001D, True), (0xA0000027, True),  # (a WSL symlink, a WCI link: name surrogates)
                      (0x80000013, False), (0x9000001A, False)):  # (the dedup and a cloud-files tag)
        found = SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT,
                                st_reparse_tag=tag)
        monkeypatch.setattr(scene_room.os, "lstat", lambda path, found=found: found)
        assert scene_room.indirect("x") is link, hex(tag)


def test_a_git_or_mesh_file_and_an_unreadable_folder_are_left_out(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write(project, {".git": b"gitdir: ../elsewhere/.git", "assets/.mesh": b"x", "locked/a.json": b"{}"})
    real = os.scandir

    def scandir(path: str = ".") -> object:
        if Path(path).name == "locked":
            raise PermissionError(13, "Access is denied", str(path))
        return real(path)

    monkeypatch.setattr(os, "scandir", scandir)
    skipped: list[str] = []
    files = project_files(project, skipped)
    assert not {".git", "assets/.mesh", "locked/a.json"} & set(files) and COOP_SCENE in files
    assert skipped == ["'locked/' can't be read (Access is denied): not copied"]


# ---- POSIX-shaped files (the Linux portability review): faked here, so Windows and Linux both run them ------------
def test_a_file_or_an_entry_that_cant_be_read_is_named_not_a_crash(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An unreadable file (mode 0600 of another user) and an entry of a folder without search permission."""
    write(project, {"assets/private.json": b"{}", "assets/nosearch/a.json": b"{}", "assets/nosearch/sub/b.json": b"{}"})
    real_read, real_lstat = Path.read_bytes, os.lstat

    def read_bytes(self: Path) -> bytes:
        if self.name == "private.json":
            raise PermissionError(13, "Permission denied", str(self))
        return real_read(self)

    def lstat(path: object, *a: object, **k: object) -> os.stat_result:
        if Path(str(path)).parent.name == "nosearch":
            raise PermissionError(13, "Permission denied", str(path))
        return real_lstat(path, *a, **k)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    monkeypatch.setattr(os, "lstat", lstat)
    skipped: list[str] = []
    files = project_files(project, skipped)
    assert "assets/private.json" not in files and "assets/nosearch/a.json" not in files and COOP_SCENE in files
    assert "'assets/private.json' can't be read (Permission denied): not copied" in skipped
    assert "'assets/nosearch/a.json' can't be read (Permission denied): not copied" in skipped
    assert "'assets/nosearch/sub/' can't be read (Permission denied): not copied" in skipped  # (a folder in it too)
    assert "assets/nosearch/sub/b.json" not in files


def test_a_world_file_that_is_a_pipe_or_link_is_never_read(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A named pipe would block the read for ever; a link could name a file outside the project."""
    import stat

    from mesh_net import world

    real_lstat = os.lstat

    def lstat(path: object, *a: object, **k: object) -> object:
        st = real_lstat(path, *a, **k)  # type: ignore[arg-type]
        if Path(str(path)).name == Path(WORLD_FILE).name:
            return type("Fifo", (), {"st_mode": stat.S_IFIFO | 0o644, "st_nlink": 1, "st_file_attributes": 0})()
        return st

    monkeypatch.setattr(world.os, "lstat", lstat)
    monkeypatch.setattr(Path, "read_text", lambda self, *a, **k: pytest.fail(f"read {self}"))
    with pytest.raises(Unsupported, match="is a link or not a regular file: not read"):
        scene_file(project, "yard")


def test_a_world_file_linked_from_outside_is_never_read(project: Path) -> None:
    outside = project.parent / "outside_world.json"
    outside.write_bytes((project / WORLD_FILE).read_bytes())
    (project / WORLD_FILE).unlink()
    try:
        (project / WORLD_FILE).symlink_to(outside)
    except OSError:
        pytest.skip("this account can't make symbolic links")
    with pytest.raises(Unsupported, match="is a link or not a regular file: not read"):
        scene_file(project, "yard")


def test_a_link_loop_is_refused_not_a_crash(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Python 3.11 and 3.12 raise RuntimeError("Symlink loop") from Path.resolve."""
    from engine.hd2d.settings import Hd2dSettingsError

    real = Path.resolve

    def resolve(self: Path, *a: object, **k: object) -> Path:
        if self.name == "loop.png":
            raise RuntimeError(f"Symlink loop from {self}")
        return real(self, *a, **k)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "resolve", resolve)
    with pytest.raises(Hd2dSettingsError, match="can't be resolved"):
        contained(project)("assets/loop.png")
