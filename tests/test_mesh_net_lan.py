"""Online Step 2: the opt-in LAN test mode (mesh_net.lan). Every socket here is loopback: LAN mode is tested by
injecting the bound address, peer networks and join secret (LanMode), never by binding a real interface."""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from contextlib import ExitStack
from ipaddress import IPv4Address, IPv4Interface, IPv4Network

import pytest

from mesh_net import characters
from mesh_net import protocol as wire
from mesh_net.characters import CharacterStore
from mesh_net.client import connect
from mesh_net.lan import (
    LanMode,
    Metrics,
    bindable,
    lan_interface,
    peer_allowed,
    read_secret,
    secret_matches,
    server_address,
)
from mesh_net.server import Server, WorldServer, open_store, serve, start_lan

LOCAL = {IPv4Address(a) for a in ("192.168.1.20", "10.1.2.3", "172.20.0.5", "169.254.7.7")}
SECRET = "0123456789abcdef" * 2
LOOPBACK_NET = IPv4Network("127.0.0.0/8")
OTHER_NET = IPv4Network("192.168.1.0/24")


@pytest.mark.fast
def test_lan_address_accepts_only_this_machines_private_ipv4():
    assert lan_interface("192.168.1.20", LOCAL).network == IPv4Network("192.168.1.0/24")
    assert lan_interface(" 10.1.2.3/16 ", LOCAL).network == IPv4Network("10.1.0.0/16")
    assert str(lan_interface("172.20.0.5", LOCAL).ip) == "172.20.0.5"
    assert str(lan_interface("169.254.7.7", LOCAL).ip) == "169.254.7.7"
    refused = {"0.0.0.0": "wildcard", "::": "wildcard", "127.0.0.1": "loopback", "8.8.8.8": "not private",
               "100.64.0.1": "not private", "fe80::1": "IPv6", "::1": "IPv6", "fd00::5": "IPv6",
               "localhost": "hostname", "pc-a.local": "hostname", "": "wildcard", "192.168.001.020": "hostname",
               "192.168.1.21": "not an address of this machine", "192.168.1.20/7": "prefix",
               "192.168.1.20/31": "prefix", "192.168.1.20/x": "prefix", "10.1.2.3/-8": "prefix",
               "172.20.0.5/8": "outside the private block"}
    for text, why in refused.items():
        with pytest.raises(ValueError, match=re.escape(why)):
            lan_interface(text, LOCAL)


@pytest.mark.fast
def test_client_server_address_is_loopback_or_private():
    assert server_address("127.0.0.1") == "127.0.0.1"
    assert server_address("192.168.1.99") == "192.168.1.99"  # (another machine's: never checked against this one)
    for text in ("localhost", "0.0.0.0", "8.8.8.8", "::1", "127.0.0.2", "192.168.1.5/24", "pc-a"):
        with pytest.raises(ValueError):
            server_address(text)


@pytest.mark.fast
def test_peer_filter_accepts_only_its_networks():
    assert peer_allowed(("192.168.1.30", 5000), [OTHER_NET])
    assert not peer_allowed(("192.168.2.30", 5000), [OTHER_NET])
    assert not peer_allowed(("127.0.0.1", 5000), [OTHER_NET])  # (a LAN server binds its LAN address only)
    assert not peer_allowed(("8.8.8.8", 5000), [OTHER_NET])
    for odd in (None, (), ("::1", 5000, 0, 0), ("not an address", 1), (7, 1)):
        assert not peer_allowed(odd, [OTHER_NET, LOOPBACK_NET])


@pytest.mark.fast
def test_secret_comparison():
    assert secret_matches(SECRET, SECRET)
    for given in (SECRET.upper(), SECRET[:-1], "", None, 123, ["x"], "\ud800" * 32):
        assert not secret_matches(given, SECRET)


def lan(*networks):
    return LanMode("127.0.0.1", networks, SECRET)


async def started(server, mode):
    server.lan = mode
    return await server.start(0)


@pytest.mark.integration
def test_peer_filter_aborts_connections_from_outside_its_subnet():
    async def run():
        server = Server()
        port = await started(server, lan(OTHER_NET))  # (loopback is "outside" here)
        try:
            with pytest.raises((EOFError, OSError, wire.Invalid)):
                async with connect(port, secret=SECRET):
                    pytest.fail("joined from outside the subnet")
            assert not server.peers
        finally:
            await server.close()
        server = Server()
        port = await started(server, lan(LOOPBACK_NET))
        try:
            async with connect(port, secret=SECRET) as client:
                assert client.entity in server.peers
        finally:
            await server.close()
    asyncio.run(run())


@pytest.mark.integration
def test_a_lan_server_takes_only_joins_with_its_secret_and_loopback_needs_none():
    async def run():
        server = Server()
        port = await started(server, lan(LOOPBACK_NET))
        try:
            for given in (None, "f" * 32):
                with pytest.raises(wire.Invalid, match=r"refused \(join_secret\)"):
                    async with connect(port, secret=given):
                        pytest.fail("joined without the secret")
            assert not server.peers
            async with connect(port, secret=SECRET) as client:
                assert len(client.state["players"]) == 1
        finally:
            await server.close()
        server = Server()  # loopback: the join frame as before, no secret
        port = await server.start(0)
        try:
            async with connect(port) as client:
                assert client.entity in server.peers
            with pytest.raises((EOFError, OSError, wire.Invalid)):
                async with connect(port, secret=SECRET):  # (a secret on loopback is a malformed join)
                    pytest.fail("loopback took a join with a secret")
        finally:
            await server.close()
    asyncio.run(run())


@pytest.mark.integration
def test_a_lan_world_server_takes_only_joins_with_its_secret():
    from mesh_net.scene_room import disposable_project
    from mesh_net.world import World, check_welcome, expedition_files

    with disposable_project(expedition_files(), scaffold=False) as root:
        world = World(root)

    async def join(port, **extra):
        reader, writer = await asyncio.open_connection("127.0.0.1", port, limit=wire.MAX_BYTES)
        try:
            writer.write(wire.encode({"v": wire.VERSION, "type": "join", "resume": None, **extra}))
            return await wire.read(reader)
        finally:
            writer.close()

    async def run():
        server = WorldServer(world)
        port = await started(server, lan(LOOPBACK_NET))
        try:
            for extra in ({}, {"secret": "0" * 32}):
                assert await join(port, **extra) == {"v": wire.VERSION, "type": "refused", "code": "join_secret"}
            check_welcome(await join(port, secret=SECRET), world.identity)
        finally:
            await server.close()
    asyncio.run(run())


@pytest.mark.integration
def test_localhost_stays_the_default_bind_and_a_wildcard_is_never_bound():
    async def run():
        server = Server()
        await server.start(0)
        try:
            assert server.listener.sockets[0].getsockname()[0] == "127.0.0.1"
        finally:
            await server.close()
        for wildcard in ("0.0.0.0", "::", "", "localhost"):
            server = Server()
            server.lan = LanMode(wildcard, (LOOPBACK_NET,), SECRET)
            with pytest.raises(ValueError):
                await server.start(0)
            assert server.listener is None
    asyncio.run(run())


def secret_of(out):
    """The secret file start_lan named (its printed path), read as a client would."""
    path = re.search(r"Mesh join secret written to (.+?) \(each client", out).group(1)
    return path, read_secret(path)


@pytest.mark.integration
def test_each_run_has_its_own_secret_and_a_previous_ones_is_refused(capsys):
    interface = IPv4Interface("127.0.0.1/8")  # (injected: a real --lan never takes loopback)

    async def run():
        with ExitStack() as stack:
            first = start_lan(interface, stack)
            path, old = secret_of(capsys.readouterr().out)
            assert old == first.secret
            server = Server()
            port = await started(server, first)
            try:
                async with connect(port, secret=old):
                    pass
            finally:
                await server.close()
        assert not os.path.exists(path)  # (the run's file goes with it)
        with ExitStack() as stack:
            second = start_lan(interface, stack)
            _, new = secret_of(capsys.readouterr().out)
            assert new != old
            server = Server()
            port = await started(server, second)
            try:
                with pytest.raises(wire.Invalid, match=r"refused \(join_secret\)"):
                    async with connect(port, secret=old):
                        pytest.fail("a previous run's secret joined")
                async with connect(port, secret=new):
                    pass
            finally:
                await server.close()
    asyncio.run(run())


@pytest.mark.integration
def test_the_join_secret_never_reaches_output_logs_or_metrics(tmp_path, capsys, caplog):
    caplog.set_level("DEBUG")
    path = tmp_path / "metrics.jsonl"
    wrong = "e" * 32

    async def run():
        with ExitStack() as stack:
            mode = start_lan(IPv4Interface("127.0.0.1/8"), stack)
            out = capsys.readouterr().out
            print(out, end="")  # (kept for the check below)
            server = Server()
            server.metrics = Metrics(path, interval=0.1)
            port = await started(server, mode)
            try:
                for given in (None, wrong):
                    with pytest.raises(wire.Invalid):
                        async with connect(port, secret=given):
                            pass
                async with connect(port, secret=mode.secret) as client:
                    for _ in range(4):
                        await client.input(1, 0)
                        await client.receive()
            finally:
                await server.close()
                server.metrics.close(server.stalled)
            return mode.secret

    secret = asyncio.run(run())
    captured = capsys.readouterr()
    seen = captured.out + captured.err + caplog.text + path.read_text(encoding="utf-8")
    assert "Mesh join secret written to" in seen and "missing join secret" in seen and "wrong join secret" in seen
    assert secret not in seen and wrong not in seen
    assert "admission gate, not secure authentication" in seen and "UNENCRYPTED" in seen


@pytest.mark.integration
def test_lan_serves_only_a_disposable_store(tmp_path):
    kept = tmp_path / "kept.db"
    CharacterStore(kept, create=True).close()
    with pytest.raises(SystemExit, match="disposable"):
        open_store(kept, lan=True)
    store = open_store(kept, lan=False)  # (without --lan, as before)
    assert not store.disposable
    store.close()
    test = tmp_path / "test.db"
    assert characters.main(["new-store", str(test), "--disposable"]) == 0
    store = open_store(test, lan=True)
    try:  # a disposable store is an ordinary store otherwise
        assert store.disposable
        cid, key = store.create("Ada")
        assert store.authenticate(cid, key).name == "Ada"
    finally:
        store.close()
    reopened = CharacterStore(test)
    assert reopened.disposable and [c.name for c in reopened.characters()] == ["Ada"]
    reopened.close()


@pytest.mark.integration
def test_lan_flag_refuses_a_bad_address_before_anything_starts(monkeypatch, capsys):
    from mesh_net import server

    for text, why in (("127.0.0.1", "loopback"), ("0.0.0.0", "wildcard"), ("8.8.8.8", "not private")):
        monkeypatch.setattr(sys, "argv", ["mesh_net.server", "--lan", text, "--port", "0"])
        with pytest.raises(SystemExit) as exit_:
            server.main()
        assert exit_.value.code == 2 and why in capsys.readouterr().err


@pytest.mark.integration
def test_join_secret_file(tmp_path):
    good, bad = tmp_path / "secret.txt", tmp_path / "bad.txt"
    good.write_text(SECRET + "\n", encoding="ascii")
    bad.write_text("hunter2", encoding="ascii")
    assert read_secret(good) == SECRET
    with pytest.raises(ValueError):
        read_secret(bad)


@pytest.mark.integration
def test_metrics_lines_events_and_summary_on_a_loopback_run(tmp_path, capsys):
    path = tmp_path / "metrics.jsonl"

    async def run():
        metrics = Metrics(path, interval=0.25)
        task = asyncio.create_task(serve(0, metrics=metrics))
        async with asyncio.timeout(5):
            while not (out := capsys.readouterr().out):
                await asyncio.sleep(0.02)
        assert re.fullmatch(r"Mesh room listening on 127\.0\.0\.1:\d+\n", out)  # (the banner as before)
        port = int(out.rsplit(":", 1)[1])
        async with connect(port) as client:
            for _ in range(20):
                await client.input(1, 0)
                await client.receive()
            entity = client.entity
        await asyncio.sleep(0.6)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return entity

    entity = asyncio.run(run())
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    lines = [r for r in records if "tick_ms" in r and "summary" not in r]
    assert len(lines) >= 3
    assert [line.get("partial", False) for line in lines] == [False] * (len(lines) - 1) + [True]  # (only the last)
    for line in lines:
        spread = line["tick_ms"]
        assert 0 <= spread["p50"] <= spread["p95"] <= spread["max"] < 1000
        if line.get("partial"):  # (the time since the line before: it may hold no tick, nor a measurable CPU %)
            assert line["ticks"] >= 0 and (line["cpu_percent"] is None or line["cpu_percent"] >= 0)
        else:
            assert line["ticks"] >= 1 and line["cpu_percent"] >= 0
        assert line["stalled"] >= 0
        assert 0 <= line["overruns"] <= line["ticks"] and line["wall"] > 0
        assert line["memory_peak_bytes"] >= line["memory_bytes"] > 0
        assert line["player_count"] <= 1 and len(line["players"]) <= 1 and 0 <= line["player_seconds"] <= line["seconds"]
    played = [line["players"][str(entity)] for line in lines if line["players"]]
    assert played and sum(b_in for b_in, _ in played) > 0 and sum(b_out for _, b_out in played) > 0
    assert sum(line["bytes_out"] for line in lines) >= sum(b_out for _, b_out in played)
    events = [(r["event"], r.get("player")) for r in records if "event" in r]
    assert events == [("join", entity), ("leave", entity)]
    summary = records[-1]
    assert summary["summary"] is True and summary["ticks"] >= sum(line["ticks"] for line in lines)
    assert summary["most_players"] == 1 and summary["bytes_in"] > 0 and summary["bytes_out"] > 0
    assert 0 <= summary["tick_ms"]["p50"] <= summary["tick_ms"]["p95"] <= summary["tick_ms"]["max"]
    assert summary["memory_peak_bytes"] > 0 and summary["player_seconds"] > 0
    # Exact: the last, partial interval has its own line, and a player's last part (its leave) is in a line too.
    assert summary["ticks"] == sum(line["ticks"] for line in lines)
    assert summary["overruns"] == sum(line["overruns"] for line in lines)
    assert summary["bytes_in"] == sum(b_in for b_in, _ in played) == sum(line["bytes_in"] for line in lines)
    assert summary["bytes_out"] == sum(b_out for _, b_out in played) == sum(line["bytes_out"] for line in lines)
    assert abs(summary["player_seconds"] - sum(line["player_seconds"] for line in lines)) < 0.01
    assert 0 < summary["player_seconds"] < summary["seconds"]


@pytest.mark.integration
def test_a_partial_line_right_after_an_interval_has_no_tick_and_no_cpu_figure(tmp_path):
    """close() landing just after an interval's line, before another tick (a fake clock): its partial line has 0
    ticks, is marked partial, gives no CPU % (too short to measure), and the lines still sum to the summary."""
    now = [0.0]
    path = tmp_path / "m.jsonl"
    metrics = Metrics(path, interval=1.0, clock=lambda: now[0])
    peers = {1: type("Writer", (), {})()}  # (a connection's writer stands in: no bytes counted)
    metrics.event("join", player=1)
    for step in range(1, 21):
        now[0] = step * 0.05
        metrics.tick(0.001, peers, 0.0)
    now[0] = 1.002  # (the interval's line was just written, at 1.0; no tick since)
    metrics.event("leave", None, player=1)
    metrics.close(0.0)
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    lines = [r for r in records if "tick_ms" in r and not r.get("summary")]
    summary = records[-1]
    assert [line.get("partial", False) for line in lines] == [False, True]
    last = lines[-1]
    assert last["ticks"] == 0 and last["overruns"] == 0 and last["cpu_percent"] is None and last["seconds"] == 0.002
    assert lines[0]["ticks"] == 20 and lines[0]["cpu_percent"] is not None
    assert summary["ticks"] == sum(line["ticks"] for line in lines) == 20
    assert summary["player_seconds"] == round(sum(line["player_seconds"] for line in lines), 3) == 1.002
    assert last["player_seconds"] == 0.002


@pytest.mark.fast
def test_lan_check_report_splits_idle_and_active_and_reads_reconnects():
    from tooling.net_lan_check import build_report

    def line(wall, players, p50, overruns=0, stalled=0.0, departed=()):
        return {"t": wall, "wall": wall, "seconds": 1.0, "ticks": 20, "overruns": overruns, "cpu_percent": 2.0,
                "tick_ms": {"p50": p50, "p95": p50 * 2, "max": p50 * 3}, "memory_bytes": 2**20,
                "memory_peak_bytes": 2**21, "bytes_in": 100, "bytes_out": 900, "player_count": len(players),
                "players": {str(p): [50, 450] for p in (*players, *departed)},
                "player_seconds": len(players) + 0.5 * len(departed), "stalled": stalled}

    records = [line(100, [], 0.25, stalled=0.5), line(101, [], 0.25, stalled=0.5),
               {"event": "join", "wall": 101.2, "player": 1, "resume": False, "room": "start"},
               line(102, [1], 0.5, overruns=1, stalled=0.75), line(103, [], 1.0, departed=[1], stalled=0.75),
               {"event": "leave", "wall": 102.5, "player": 1, "room": "start"},
               {"event": "refused", "wall": 104.0, "reason": "join_secret_missing"},
               {"event": "join", "wall": 109.0, "player": 1, "resume": True, "room": "start"},
               {"summary": True, "seconds": 12.0, "ticks": 240, "overruns": 1, "cpu_percent": 2.0,
                "tick_ms": {"p50": 0.2, "p95": 1.0, "max": 1.8}, "memory_peak_bytes": 2**21, "bytes_in": 400,
                "bytes_out": 3600, "player_seconds": 2.0, "most_players": 1, "stalled": 0.75}]
    # (the active mark at 101.4 falls inside the line ending at 101 (interval 100-101: idle) and before 102's midpoint)
    marks = [(99.0, "idle"), (101.4, "active")]
    text = build_report(records, marks, {"server": "192.168.1.20:46870"})
    assert "| idle | 2.0 | 0.25 / 0.5 / 0.75 | 0 | 2.0 | 2.0 | None / None | 0.5 | 0 |" in text  # (first second's stall)
    assert "| active | 2.0 | 0.75 / 2.0 / 3.0 | 1 | 2.0 | 2.0 | 67 / 600 | 0.25 | 1 |" in text  # (1.5 player-s)
    assert "back after 6.5 s as the same player (resume), same room" in text
    assert "refused (join_secret_missing): 1" in text and "200 B/s in, 1800 B/s out" in text
    assert "APPLICATION PAYLOAD" in text and "APPROXIMATIONS" in text and "not network bandwidth" in text
    assert "admission gate, not secure authentication" in text
    assert "same character" in text and "NEW player" not in text  # (expedition: only its own checklist)
    partial = {**line(104, [], 0.0, stalled=0.75), "ticks": 0, "cpu_percent": None, "partial": True, "seconds": 0.002,
               "tick_ms": {"p50": 0.0, "p95": 0.0, "max": 0.0}, "player_seconds": 0.0, "players": {}}
    with_partial = build_report([*records[:-1], partial, records[-1]], marks, {"server": "192.168.1.20:46870"})
    assert "| active | 2.0 | 0.75 / 2.0 / 3.0 | 1 | 2.0 | 2.0 | 67 / 600 | 0.25 | 1 |" in with_partial  # (unchanged)
    project = build_report(records, marks, {}, "project")
    assert "NEW player" in project and "same character" not in project and "persistent characters" not in project
    assert "next join after 6.5 s: P1, a new player" in project


@pytest.mark.fast
def test_lan_mode_repr_never_shows_the_secret():
    mode = lan(LOOPBACK_NET)
    assert SECRET not in repr(mode) and SECRET not in str(mode) and "127.0.0.1" in repr(mode)


@pytest.mark.fast
def test_only_loopback_or_a_private_address_is_bindable():
    assert bindable("127.0.0.1") == "127.0.0.1" and bindable("192.168.1.20") == "192.168.1.20"
    for refused in ("8.8.8.8", "100.64.0.1", "0.0.0.0", "::", "", "::ffff:0.0.0.0", "::ffff:192.168.1.20", "::1",
                    "127.0.0.2", "localhost", "fe80::1", "192.168.1.20/24"):
        with pytest.raises(ValueError):
            bindable(refused)


@pytest.mark.integration
def test_server_start_never_binds_a_refused_address(monkeypatch):
    """Through Server.start and WorldServer.start (every Mesh listener), with asyncio.start_server stubbed: it is
    never called for a refused address, and is called with a private one (stopped there: nothing is bound)."""
    from mesh_net import server as server_module

    hosts = []

    class Stop(Exception):
        pass

    async def start_server(_accept, host, *_args, **_kwargs):
        hosts.append(host)
        raise Stop

    monkeypatch.setattr(server_module.asyncio, "start_server", start_server)

    async def run():
        for make in (lambda: Server(), lambda: WorldServer(None)):
            for refused in ("8.8.8.8", "::ffff:0.0.0.0", "0.0.0.0", "::", "", "localhost"):
                server = make()
                server.lan = LanMode(refused, (OTHER_NET,), SECRET)
                with pytest.raises(ValueError):
                    await server.start(0)
                assert server.listener is None
            assert hosts == []
            server = make()
            server.lan = LanMode("192.168.1.20", (OTHER_NET,), SECRET)
            with pytest.raises(Stop):
                await server.start(0)
            assert hosts.pop() == "192.168.1.20"
    asyncio.run(run())


@pytest.mark.integration
def test_a_lan_server_stopped_by_ctrl_c_deletes_its_secret_file(monkeypatch, capsys):
    """main() with --lan (the address check injected to take loopback), stopped as Ctrl+C / Ctrl+Break stop it: the
    secret file it named is gone, and on Windows Ctrl+Break is made a clean stop (SIGBREAK) for a LAN run."""
    import signal

    from mesh_net import server as server_module

    installed = []
    monkeypatch.setattr(server_module, "lan_interface", lambda text, local: IPv4Interface("127.0.0.1/8"))
    monkeypatch.setattr(server_module.signal, "signal", lambda sig, handler: installed.append(sig))

    async def interrupted(*_args, **_kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(server_module, "serve", interrupted)
    monkeypatch.setattr(sys, "argv", ["mesh_net.server", "--lan", "127.0.0.1", "--port", "0"])
    server_module.main()
    path = re.search(r"Mesh join secret written to (.+?) \(each client", capsys.readouterr().out).group(1)
    assert not os.path.exists(path)
    if sys.platform == "win32":  # (asyncio.run's own SIGINT handling aside)
        assert signal.SIGBREAK in installed
