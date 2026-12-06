"""Headless benchmark of the online world server: an in-process mesh_net.world.World (N7) driven by scripted inputs.

    python tooling/net_world_bench.py [--fixtures expedition,generated,hd2d] [--kinds shared,party]
        [--players 1,2,4,8] [--instances 1,2,4,8] [--ticks 200] [--warmup 20] [--seed 1] [--tracemalloc]
        [--beyond-ceilings] [--out DIR]

No sockets, no windows, no audio. Each scenario builds a fresh World from a Mesh-made fixture, joins the players,
walks them through doors (World.transfer, the call World.step makes for a door) until the scenario's instances
exist, then steps it ``--ticks`` times with a deterministic input script (same seed, same script). Everything is timed
from outside World: around World.step, around each instance's room.step, around World._create, and around
World.deliver plus mesh_net.protocol.encode done as mesh_net.server.WorldServer._send does it (one encoding per frame
object). The report states numbers only: it sets no limit and recommends none. See docs/networking/world_bench.md.
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import math
import platform
import random
import sys
import time
import tracemalloc
from collections import Counter, deque
from collections.abc import Sequence
from contextlib import ExitStack
from functools import cache
from pathlib import Path
from typing import Any
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):  # (run as a script: the checkout's packages)
    sys.path.insert(0, str(REPO))

from mesh_net import protocol as wire  # noqa: E402
from mesh_net import world as world_mod  # noqa: E402
from mesh_net.scene_room import disposable_project  # noqa: E402
from mesh_net.world import World, expedition_files  # noqa: E402

CEILINGS = ("MAX_INSTANCES", "MAX_CONNECTIONS", "MAX_CHARACTERS")
KINDS = ("shared", "party")
MAX_HOLD = 4  # ticks a scripted direction is held; then reversed as long: a player stays within 4 steps (30 px)
ATTACK_EVERY = 25  # on average one attack every this many ticks per player


def stats(values: Sequence[float]) -> dict[str, Any]:
    """n, p50, p95, max, mean (nearest-rank percentiles), rounded to 4 places; n 0 gives None values."""
    if not values:
        return {"n": 0, "p50": None, "p95": None, "max": None, "mean": None}
    ordered = sorted(values)

    def rank(p: float) -> float:
        return ordered[max(0, math.ceil(p / 100 * len(ordered)) - 1)]

    return {"n": len(ordered), "p50": round(rank(50), 4), "p95": round(rank(95), 4), "max": round(ordered[-1], 4),
            "mean": round(sum(ordered) / len(ordered), 4)}


def script(seed: int, players: int, ticks: int) -> list[list[tuple[int, int, str | None]]]:
    """Per player, per tick: (dx, dy, action). A direction is held 1..MAX_HOLD ticks, then reversed as long (net zero,
    so a player stays near where it arrived, clear of the door it came through); now and then an attack."""
    out = []
    for p in range(players):
        rng = random.Random(f"{seed}:{p}")  # (a str seed is hashed with SHA-512: stable across runs and hosts)
        moves: list[tuple[int, int, str | None]] = []
        while len(moves) < ticks:
            dx, dy = rng.choice(((1, 0), (-1, 0), (0, 1), (0, -1)))
            hold = rng.randint(1, MAX_HOLD)
            for sx, sy in ((dx, dy), (-dx, -dy)):
                for _ in range(hold):
                    moves.append((sx, sy, "attack" if rng.randrange(ATTACK_EVERY) == 0 else None))
        out.append(moves[:ticks])
    return out


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, separators=(",", ":")).encode()).hexdigest()


# --- fixtures (all made by Mesh itself) ----------------------------------------------------------------


def generated_files(shared: int = 3, layers: int = 4) -> dict[str, bytes]:
    """The packaged expedition grown with Mesh Studio's own edits (engine.project_ops, as tooling/make_expedition.py):
    ``shared`` more shared rooms off the hub and the expedition chain made ``layers`` deep, each new room a 48x32-tile
    map with three enemies and a lever-opened gate. Rooms: 1 + shared + layers."""
    from engine import project_ops as ops  # noqa: PLC0415
    from engine.project_templates import VILLAGER_SHEET  # noqa: PLC0415
    from tooling.make_expedition import HUB, HUB_LABEL, RUINS_2, SCENES, WORLD, _enemy, _lever_and_gate, _passages  # noqa: PLC0415

    if shared > 8 or layers < 2:
        raise ValueError("the generated world has 0..8 extra shared rooms and at least the packaged 2 layers")
    out = expedition_files()
    world = json.loads(out[WORLD])
    hub = json.loads(out[HUB])
    template = ops.thin_player(next(e for e in hub["entities"] if e.get("prefab_id") == ops.PLAYER_PREFAB))
    prev_key = "ancient_ruins_layer_2"
    prev_path = world["scenes"][prev_key]["path"]
    prev, prev_label, prev_door = json.loads(out[prev_path]), RUINS_2, (704.0, 160.0)

    def room(label: str) -> tuple[dict, str, str]:
        nonlocal world
        world, scene, key, path = ops.new_room(world, label, SCENES, template)
        scene, map_path, skeleton = ops.add_map(scene, path, width=48, height=32, ground=ops.STARTER_FLOOR,
                                                border=ops.STARTER_WALL)
        out[map_path] = (json.dumps(skeleton, indent=2, sort_keys=True) + "\n").encode()
        scene = _lever_and_gate(ops, scene, key, (352, 352), (544, 544), f"{key}_gate")
        for n, at in enumerate(((800, 352), (1056, 672), (1312, 416))):
            scene = _enemy(ops, scene, key, VILLAGER_SHEET, f"Bandit {n + 1}", at, hp=3, item="relic_shard", seed=n + 1)
        return scene, key, path

    for i in range(shared):
        label = f"Shared Room {i + 1}"
        scene, key, path = room(label)
        hub, scene = ops.link_rooms(hub, "start", HUB_LABEL, (256.0 + 128 * (i % 4), 96.0 if i < 4 else 416.0),
                                    scene, key, label, (64.0, 256.0))
        out[path] = _text(_passages(ops, scene))
    for depth in range(3, layers + 1):
        label = f"Ancient Ruins — Layer {depth}"
        scene, key, path = room(label)
        world["scenes"][key]["tags"] = [world_mod.EXPEDITION_TAG]
        prev, scene = ops.link_rooms(prev, prev_key, prev_label, prev_door, scene, key, label, (64.0, 256.0))
        out[prev_path] = _text(_passages(ops, prev))
        prev, prev_key, prev_path, prev_label, prev_door = _passages(ops, scene), key, path, label, (1472.0, 512.0)
    out[prev_path] = _text(prev)
    out[HUB] = _text(_passages(ops, hub))
    out[WORLD] = _text(world)
    return out


def _text(doc: Any) -> bytes:
    return (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode()


@cache
def fixture_files(name: str, shared: int, layers: int) -> dict[str, bytes]:
    if name == "expedition":  # the packaged N7 sample (mesh_net/expedition)
        return expedition_files()
    if name == "generated":
        return generated_files(shared, layers)
    if name == "hd2d":  # M4's HD-2D crossing with FloorRoute enemies plus a 2D room (tooling/m4_demo_world.py)
        from tooling.m4_demo_world import files  # noqa: PLC0415

        return dict(files())
    raise ValueError(f"unknown fixture '{name}'")


# --- placing players --------------------------------------------------------------------------------


def paths(world: World, through_expeditions: bool) -> dict[str, list[str]]:
    """Room key -> the room keys a walk from the start goes through (BFS by door order; the start's path is [])."""
    found: dict[str, list[str]] = {world.start: []}
    queue = deque([world.start])
    while queue:
        key = queue.popleft()
        for door in world.defs[key].doors:
            if door.target not in found and (through_expeditions or not world.defs[door.target].expedition):
                found[door.target] = [*found[key], door.target]
                queue.append(door.target)
    return found


def plan(world: World, kind: str, players: int, instances: int) -> list[tuple[int, str]] | str:
    """The walks that make ``instances`` instances: [(player index, destination key)] in order, or why it can't.

    shared: the first ``instances`` shared rooms (BFS order, the hub first); player j % players walks to room j % instances
    for j < max(players, instances): every room is entered, players end spread round-robin, rooms left behind stay
    (N7 keeps a shared room once started). party: every player leads a party of one; extra instance k goes to party
    k % players, which walks one layer deeper (the layers it leaves are kept while it is in a deeper one)."""
    if kind == "shared":
        rooms = [k for k, p in sorted(paths(world, False).items(), key=lambda kv: (len(kv[1]), kv[0]))
                 if not world.defs[k].expedition]
        if len(rooms) < instances:
            return f"the fixture has {len(rooms)} shared room(s) reachable without a party"
        return [(j % players, rooms[j % instances]) for j in range(max(players, instances)) if j % instances]
    chain = [k for k, p in sorted(paths(world, True).items(), key=lambda kv: (len(kv[1]), kv[0]))
             if world.defs[k].expedition]
    depth = [0] * players
    for k in range(instances - 1):
        depth[k % players] += 1
    if instances == 1:
        return "a party instance needs at least 2 instances (the hub is shared)"
    if max(depth) > len(chain):
        return f"{players} solo parties x {len(chain)} expedition layer(s) + the hub make at most {1 + players * len(chain)}"
    return [(p, chain[d - 1]) for p, d in enumerate(depth) if d]


def walk(world: World, pid: int, dest: str, route: dict[str, list[str]]) -> list[str]:
    """Walk player ``pid`` to ``dest``, door by door (back to the start first if needed). The transfer results."""
    results = []
    m = world.members[pid]
    here = world.instances[m.instance or ""].key
    hops = ([world.start] if here != world.start else []) + route[dest]
    for target in hops:
        inst = world.instances[m.instance or ""]
        door = next((d for d in world.defs[inst.key].doors if d.target == target), None)
        if door is None:
            results.append("no_door")
            break
        result = world.transfer(m, inst, door).value
        results.append(result)
        if result != "moved":
            break
    return results


# --- one scenario -----------------------------------------------------------------------------------


def rss() -> int | None:
    """This process's resident set size (bytes): Windows' working set or Linux's /proc; None elsewhere."""
    if sys.platform == "win32":
        import ctypes  # noqa: PLC0415
        from ctypes import wintypes  # noqa: PLC0415

        class Counters(ctypes.Structure):  # PROCESS_MEMORY_COUNTERS
            _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD), *((n, ctypes.c_size_t) for n in (
                "peak_ws", "ws", "peak_paged_pool", "paged_pool", "peak_nonpaged_pool", "nonpaged_pool",
                "pagefile", "peak_pagefile"))]

        psapi, kernel = ctypes.WinDLL("psapi"), ctypes.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
        c = Counters(cb=ctypes.sizeof(Counters))
        if psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(c), c.cb):
            return int(c.ws)
        return None
    try:
        with open("/proc/self/statm", encoding="ascii") as f:
            import os  # noqa: PLC0415

            return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except OSError:  # (no /proc: macOS and others report no RSS)
        return None


def run(root: Path, fixture: str, kind: str, players: int, instances: int, *, ticks: int, warmup: int, seed: int,
        trace: bool) -> dict[str, Any]:
    name = f"{fixture}/{kind}/p{players}/i{instances}"
    creates: list[dict[str, Any]] = []
    transfers: Counter[str] = Counter()
    real_create, real_transfer = World._create, World.transfer

    def timed_create(self: World, key: str, party: int | None) -> Any:
        if trace:  # (traced only while it runs: what the new instance still holds when it returns)
            tracemalloc.start()
        t = time.perf_counter_ns()
        inst = real_create(self, key, party)
        row = {"key": key, "kind": "shared" if party is None else "party", "ms": (time.perf_counter_ns() - t) / 1e6}
        if trace:
            row["tracemalloc_kib"] = round(tracemalloc.get_traced_memory()[0] / 1024, 1)
            tracemalloc.stop()
        creates.append(row)
        return inst

    def counted_transfer(self: World, *args: Any) -> Any:
        result = real_transfer(self, *args)
        transfers[result.value] += 1
        return result

    gc.collect()
    rss_start = rss()
    with ExitStack() as stack:
        stack.enter_context(mock.patch.object(World, "_create", timed_create))
        stack.enter_context(mock.patch.object(World, "transfer", counted_transfer))
        world = World(root)
        steps = plan(world, kind, players, instances)
        if isinstance(steps, str):
            return {"name": name, "fixture": fixture, "kind": kind, "players": players, "instances_target": instances,
                    "skipped": steps}
        pids = [world.connect(None)[0] for _ in range(players)]
        if kind == "party":
            for pid in pids:
                world.party(pid, {"v": wire.VERSION, "type": "party", "op": "create"})
        route = paths(world, kind == "party")
        placement = [r for p, dest in steps for r in walk(world, pids[p], dest, route)]
        enter_bytes = [len(wire.encode(f)) for frames in world.deliver().values() for f in frames if f["type"] == "enter"]
        moves = script(seed, players, warmup + ticks)
        occupied: list[float] = []
        kept: list[float] = []
        wrapped: set[str] = set()

        def wrap_new() -> None:
            for inst in world.instances.values():
                if inst.id not in wrapped:
                    wrapped.add(inst.id)
                    raw = inst.room.step

                    def step(raw: Any = raw, room: Any = inst.room) -> None:
                        busy = bool(room.players)
                        t = time.perf_counter_ns()
                        raw()
                        (occupied if busy else kept).append((time.perf_counter_ns() - t) / 1e6)
                    inst.room.step = step  # type: ignore[method-assign]  # (this instance only; World is unchanged)

        start = {"instances": len(world.instances), "kept": sum(not i.room.players for i in world.instances.values()),
                 "rss": rss(), "by_kind": dict(Counter("shared" if i.party is None else "party"
                                                      for i in world.instances.values()))}
        world_ms: list[float] = []
        send_ms: list[float] = []
        state_bytes: list[int] = []
        wire_bytes: list[int] = []
        oversize = 0
        counts: list[int] = []
        transfers_before = sum(transfers.values())
        seqs = dict.fromkeys(pids, 0)
        for t in range(warmup + ticks):
            measure = t >= warmup
            if t == warmup:
                occupied.clear()
                kept.clear()
            wrap_new()
            for i, pid in enumerate(pids):
                m = world.members[pid]
                dx, dy, action = moves[i][t]
                seqs[pid] += 1
                inst = world.instances[m.instance or ""]
                world.input(pid, wire.input_frame(m.eid or 0, seqs[pid], dx, dy, tick=inst.room.tick, action=action,
                                                  room=inst.id))
            t0 = time.perf_counter_ns()
            world.step()
            t1 = time.perf_counter_ns()
            encoded: dict[int, bytes] = {}  # mesh_net.server.WorldServer._send: one encoding per frame object
            sent = 0
            for frames in world.deliver().values():
                for frame in frames:
                    data = encoded.get(id(frame))
                    if data is None:
                        try:
                            data = encoded[id(frame)] = wire.encode(frame)
                        except wire.Invalid:
                            oversize += 1
                            continue
                        if measure and frame["type"] == "room_state":
                            state_bytes.append(len(data))
                    sent += len(data)
            t2 = time.perf_counter_ns()
            if measure:
                world_ms.append((t1 - t0) / 1e6)
                send_ms.append((t2 - t1) / 1e6)
                wire_bytes.append(sent)
                counts.append(len(world.instances))
        gc.collect()
        return {
            "name": name, "fixture": fixture, "kind": kind, "players": players, "instances_target": instances,
            "script_sha256": digest(moves),
            "placement_transfers": dict(Counter(placement)),
            "instances": {"start": start["instances"], "kept_at_start": start["kept"], "by_kind": start["by_kind"],
                          "min": min(counts), "max": max(counts), "end": counts[-1]},
            "world_step_ms": stats(world_ms),
            "instance_step_ms": {"occupied": stats(occupied), "kept": stats(kept)},
            "send_ms": stats(send_ms),
            "room_state_bytes": stats(state_bytes),
            "enter_bytes": stats(enter_bytes),
            "wire_bytes_per_tick": stats(wire_bytes),
            "oversize_frames": oversize,
            "creates": [{**c, "ms": round(c["ms"], 4)} for c in creates],
            "run_transfers": sum(transfers.values()) - transfers_before,
            "transfers": dict(transfers),
            "rss_bytes": {"before_world": rss_start, "after_placement": start["rss"], "end": rss()},
        }


def timer_overhead_ns(n: int = 20000) -> float:
    """What one perf_counter_ns pair costs here (each timed sample includes it once)."""
    clock = time.perf_counter_ns
    t = clock()
    for _ in range(n):
        clock()
        clock()
    return round((clock() - t) / n, 1)


# --- the sweep and its report ------------------------------------------------------------------------


def bench(fixtures: list[str], kinds: list[str], players: list[int], instances: list[int], *, ticks: int, warmup: int,
          seed: int, trace: bool, shared: int, layers: int, beyond: bool) -> dict[str, Any]:
    ceilings = {name: getattr(world_mod, name) for name in CEILINGS}
    if max(players) > world_mod.MAX_CONNECTIONS:
        raise SystemExit(f"players above {world_mod.MAX_CONNECTIONS}: every player joins in the hub, one room, which "
                         f"holds wire.MAX_PLAYERS ({wire.MAX_PLAYERS}); the bench never lifts that protocol bound")
    need = max(max(instances), 1 + shared + layers if "generated" in fixtures else 0)
    if need > world_mod.MAX_INSTANCES and not beyond:
        raise SystemExit(f"{need} instances or rooms exceed MAX_INSTANCES ({world_mod.MAX_INSTANCES}); "
                         "--beyond-ceilings lifts it in this process only")
    lifted = {"MAX_INSTANCES": need} if beyond and need > world_mod.MAX_INSTANCES else {}
    if trace and tracemalloc.is_tracing():
        raise SystemExit("--tracemalloc needs tracemalloc off at start (not python -X tracemalloc): the bench starts and "
                         "stops it around each instance creation")
    scenarios = []
    with ExitStack() as stack:
        if lifted:
            print(f"WARNING: --beyond-ceilings: MAX_INSTANCES lifted from {world_mod.MAX_INSTANCES} to {need} in this "
                  "bench process only; the server's defaults are unchanged", file=sys.stderr, flush=True)
            stack.enter_context(mock.patch.object(world_mod, "MAX_INSTANCES", need))
        for fixture in fixtures:
            files = fixture_files(fixture, shared, layers)
            with disposable_project(files, scaffold=False) as root:
                for kind in kinds:
                    for p in players:
                        for i in instances:
                            row = run(root, fixture, kind, p, i, ticks=ticks, warmup=warmup, seed=seed, trace=trace)
                            print(f"[bench] {row['name']}: {row.get('skipped') or row['world_step_ms']}", file=sys.stderr,
                                  flush=True)
                            scenarios.append(row)
    return {"tool": "net_world_bench", "format": 1, "seed": seed, "ticks": ticks, "warmup": warmup, "hz": wire.HZ,
            "tracemalloc": trace, "beyond_ceilings": bool(lifted), "ceilings": ceilings, "lifted": lifted,
            "generated": {"shared": shared, "layers": layers},
            "timer_overhead_ns": timer_overhead_ns(),
            "environment": {"python": platform.python_version(), "system": platform.system(),
                            "machine": platform.machine(), "processor": platform.processor()},
            "scenarios": scenarios}


def _fmt(s: dict[str, Any], *keys: str) -> str:
    return "/".join("-" if s[k] is None else f"{s[k]:.3f}" for k in keys)


def markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Online world server bench (numbers only: no limit is set or recommended)", "",
        f"seed {report['seed']}, {report['ticks']} measured ticks after {report['warmup']} warm-up at {report['hz']} Hz, "
        f"tracemalloc {'on (creation ms inflated)' if report['tracemalloc'] else 'off'}, "
        f"beyond ceilings {'ON' if report['beyond_ceilings'] else 'off'}, ceilings {report['ceilings']}, "
        f"timer pair {report['timer_overhead_ns']} ns, {report['environment']}", "",
        "Times in ms (p50/p95/max). Kept: instances with no player in them (still stepped every tick).", "",
        "| scenario | instances (kept) | world step | occupied instance step | kept instance step | deliver+encode "
        "| room_state bytes p50/max | wire bytes/tick p50 | transfers | RSS MiB |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    creates: dict[tuple[str, str], list[dict[str, Any]]] = {}
    skipped: dict[str, list[str]] = {}
    for s in report["scenarios"]:
        if "skipped" in s:
            skipped.setdefault(f"{s['fixture']}: {s['skipped']}", []).append(s["name"])
            continue
        for c in s["creates"]:
            creates.setdefault((s["fixture"], c["key"]), []).append(c)
        inst, end_rss = s["instances"], s["rss_bytes"]["end"]
        rb = s["room_state_bytes"]
        span = "" if inst["min"] == inst["max"] == inst["start"] else f" run {inst['min']}-{inst['max']}"
        lines.append(
            f"| {s['name']} | {inst['start']} ({inst['kept_at_start']})"
            f"{span} "
            f"| {_fmt(s['world_step_ms'], 'p50', 'p95', 'max')} "
            f"| {_fmt(s['instance_step_ms']['occupied'], 'p50', 'p95', 'max')} "
            f"| {_fmt(s['instance_step_ms']['kept'], 'p50', 'p95', 'max')} "
            f"| {_fmt(s['send_ms'], 'p50', 'p95', 'max')} "
            f"| {rb['p50'] if rb['n'] else '-'}/{rb['max'] if rb['n'] else '-'} "
            f"| {s['wire_bytes_per_tick']['p50']} | {s['transfers']} "
            f"| {'-' if end_rss is None else round(end_rss / 2**20, 1)} |")
    if skipped:
        lines += ["", "Not reachable with the fixture (skipped):"]
        lines += [f"- {why}: {', '.join(names)}" for why, names in skipped.items()]
    lines += ["", "## Instance creation (World._create: the deep copy of the room), all scenarios", "",
              "| fixture | room key | kind | n | ms p50/p95/max | tracemalloc KiB p50/max |", "|---|---|---|---|---|---|"]
    for (fixture, key), rows in sorted(creates.items()):
        ms = stats([r["ms"] for r in rows])
        kib = stats([r["tracemalloc_kib"] for r in rows if "tracemalloc_kib" in r])
        lines.append(f"| {fixture} | {key} | {rows[0]['kind']} | {ms['n']} | {_fmt(ms, 'p50', 'p95', 'max')} "
                     f"| {'-' if kib['n'] == 0 else str(kib['p50']) + '/' + str(kib['max'])} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> None:
    def ints(text: str) -> list[int]:
        values = [int(v) for v in text.split(",")]
        if not values or min(values) < 1:
            raise argparse.ArgumentTypeError("a comma list of whole numbers from 1")
        return values

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--fixtures", default="expedition,generated,hd2d")
    parser.add_argument("--kinds", default="shared,party")
    parser.add_argument("--players", type=ints, default=[1, 2, 4, 8])
    parser.add_argument("--instances", type=ints, default=[1, 2, 4, 8])
    parser.add_argument("--ticks", type=int, default=200)
    parser.add_argument("--warmup", type=int, default=20)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--tracemalloc", action="store_true", help="memory each created instance holds (inflates creation ms only)")
    parser.add_argument("--generated-shared", type=int, default=3, help="extra shared rooms in the generated world")
    parser.add_argument("--generated-layers", type=int, default=4, help="expedition layers in the generated world")
    parser.add_argument("--beyond-ceilings", action="store_true",
                        help="lift MAX_INSTANCES (instances and world rooms) in this bench process only, with a warning")
    parser.add_argument("--out", type=Path, help="write world_bench.json and world_bench.md here (else Markdown to stdout)")
    args = parser.parse_args(argv)
    kinds = args.kinds.split(",")
    if not set(kinds) <= set(KINDS) or args.ticks < 1 or args.warmup < 0:
        parser.error("kinds are shared and party; ticks from 1, warmup from 0")
    report = bench(args.fixtures.split(","), kinds, args.players, args.instances, ticks=args.ticks, warmup=args.warmup,
                   seed=args.seed, trace=args.tracemalloc, shared=args.generated_shared, layers=args.generated_layers,
                   beyond=args.beyond_ceilings)
    text = markdown(report)
    if args.out is None:
        print(text)
        return
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "world_bench.json").write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    (args.out / "world_bench.md").write_text(text, encoding="utf-8")
    print(f"wrote {args.out / 'world_bench.json'} and world_bench.md")


if __name__ == "__main__":
    main()
