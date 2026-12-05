"""Online step 1: one local server hosts a room of a real Mesh project and two independent client windows walk it.

    py -3.13 tooling/net_project_demo.py PROJECT ROOM OUT [--strip-unsupported]

Checkout tooling, never a test or a CI job: PROJECT is whatever folder the command line names, and is only read (the
server and each window play disposable copies of it). It runs ``python -m mesh_net.server --project PROJECT --scene
ROOM --port 0`` (loopback only) and two windows (tooling/net_scene_probe.py, each its own process with its own copy),
hidden and never activated, driven only through the probes' command channel: key events dispatched into each window,
no OS mouse or keyboard input, audio silent. The script:

1. both windows join; each sees both players;
2. A holds Up for 6.5 s (blocked or not, as the room has it: its position sampled every 0.25 s), then Right for 1 s;
   meanwhile B holds Left for 1 s, then Up for 1 s;
3. both stand for 1.5 s; then each window's latest snapshot (the server's own numbers) must give both players the same
   place, and each window must draw the other's avatar there (within 0.5 px).

Everything goes to OUT: ``demo_log.json`` (each step's replies), ``demo_log.txt`` (the server's output and the
verdicts) and ``frames/`` (both windows' read-back framebuffers when joined, once B stands aside, during the walk
and at the end).
Exit status 0 only when every check held.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from tooling.net_windows import command, stop_workers, worker_logs  # noqa: E402

TOLERANCE = 0.5  # px: a window's drawn avatar against the snapshot row, once everyone stands


def rows(reply: dict[str, Any]) -> dict[int, list[float]]:
    return {r[0]: r[1:3] for r in (reply["state"] or {}).get("players", [])}


async def run(project: Path, room: str, out: Path, strip: bool) -> bool:
    (out / "frames").mkdir(parents=True, exist_ok=True)
    log: list[dict[str, Any]] = []
    text: list[str] = []
    extra = ["--strip-unsupported"] if strip else []
    # Every process's temp folder: each plays from a copy of the project there (scene_room.disposable_project), which
    # a stopped process can't remove; this run removes the folder, so no copy of the project outlives it.
    temp = tempfile.mkdtemp(prefix="mesh-net-demo-")
    env = {**os.environ, "TMP": temp, "TEMP": temp, "TMPDIR": temp}
    try:
        server = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "mesh_net.server", "--project", str(project), "--scene", room, "--port", "0", *extra,
            cwd=REPO, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
    except OSError:  # (no server started: nothing of it to stop, only the folder to remove)
        shutil.rmtree(temp, ignore_errors=True)
        raise
    assert server.stdout is not None
    out_stream = server.stdout
    windows: list[Any] = []
    ok = True

    def check(name: str, held: bool, detail: Any) -> None:
        nonlocal ok
        ok = ok and held
        text.append(f"{'PASS' if held else 'FAIL'} {name}: {detail}")

    async def both(cmd_a: str, cmd_b: str | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
        a, b = await asyncio.gather(command(windows[0], cmd_a), command(windows[1], cmd_b or cmd_a))
        log.append({"t": round(time.monotonic() - start, 3), "a": cmd_a, "b": cmd_b or cmd_a, "reply_a": a, "reply_b": b})
        return a, b

    start = time.monotonic()
    try:
        async with asyncio.timeout(120):
            while not (line := (await out_stream.readline()).decode(errors="replace")).startswith("Mesh room listening"):
                if not line:
                    raise RuntimeError("the server stopped:\n" + "\n".join(text))
                text.append("server: " + line.rstrip())
        text.append("server: " + line.rstrip())
        host, port = line.split()[-1].rsplit(":", 1)
        check("the server listens on loopback only", host == "127.0.0.1", host)
        for _ in range(2):
            windows.append(await asyncio.create_subprocess_exec(
                sys.executable, "-m", "tooling.net_scene_probe", port, "--project", str(project), "--scene", room, *extra,
                cwd=REPO, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env))
        async with asyncio.timeout(120):
            while True:
                a, b = await both("state")
                if len(rows(a)) == 2 and len(rows(b)) == 2:
                    break
                await asyncio.sleep(0.25)
        ea, eb = a["entity"], b["entity"]
        a_start, b_start = rows(a)[ea], rows(b)[eb]
        text.append(f"window A is player {ea}, window B is player {eb}; A status: {a['status']}")
        check("both windows joined the same room", a["identity"] == b["identity"], a["identity"][:12])
        if strip:  # (a degraded diagnostic run says so: every line the server printed of it, and each window)
            said = [t for t in text if t.startswith("server: ") and ("strip" in t.lower() or "DEGRADED" in t)]
            check("the server marks every line of the degraded run DEGRADED",
                  bool(said) and all("DEGRADED" in t for t in said), said[-1:] if said else "none")
            check("each window's caption says DEGRADED", all(r["caption"].startswith("DEGRADED") for r in (a, b)),
                  (a["caption"], b["caption"]))
            check("each window printed what was left out, marked DEGRADED",
                  all(any(x.startswith("DEGRADED") for x in worker_logs[w]) for w in windows),
                  [sum(x.startswith("DEGRADED") for x in worker_logs[w]) for w in windows])
        await both(f"frame {out / 'frames' / 'a_1_joined.png'}", f"frame {out / 'frames' / 'b_1_joined.png'}")

        await both("press UP", "press LEFT")
        held_up = []
        for i in range(26):  # 6.5 s of A holding Up
            await asyncio.sleep(0.25)
            a, b = await both("state")
            held_up.append(rows(a)[ea])
            if i == 3:  # (1 s: B turns Up)
                await both("state", "release LEFT")
                await both("state", "press UP")
            if i == 7:  # (2 s: B stops)
                await both("state", "release UP")
            if i == 8:  # (B stands aside, A still walking: each window shows both players)
                await both(f"frame {out / 'frames' / 'a_1b_apart.png'}", f"frame {out / 'frames' / 'b_1b_apart.png'}")
        await both("release UP", "state")
        moved = abs(held_up[-1][1] - a_start[1]) > 1 or abs(held_up[-1][0] - a_start[0]) > 1
        stuck = len({tuple(p) for p in held_up[-4:]}) == 1
        check("A walked while holding Up", moved, f"{a_start} -> {held_up[-1]}")
        text.append(f"{'BLOCKED' if stuck else 'not blocked'}: A's place over the last second of holding Up "
                    f"{held_up[-4:]} (the server stops it at whatever solid it reached)")
        await both("press RIGHT", "state")
        await asyncio.sleep(1.0)
        await both(f"frame {out / 'frames' / 'a_2_walking.png'}", f"frame {out / 'frames' / 'b_2_walking.png'}")
        await both("release RIGHT", "state")
        await asyncio.sleep(1.5)
        a, b = await both("state")
        text.append(f"settled: A sees {rows(a)}, B sees {rows(b)}; A draws {a['avatars']}, B draws {b['avatars']}")
        check("A moved from its start", rows(a)[ea] != a_start, f"{a_start} -> {rows(a)[ea]}")
        check("B moved from its start", rows(b)[eb] != b_start, f"{b_start} -> {rows(b)[eb]}")
        check("both windows' snapshots agree on both players", rows(a) == rows(b), (rows(a), rows(b)))
        for name, reply, other in (("A", a, eb), ("B", b, ea)):
            drawn, truth = reply["avatars"][str(other)], rows(reply)[other]
            error = max(abs(drawn[0] - truth[0]), abs(drawn[1] - truth[1]))
            check(f"window {name} draws the other player where the server has it", error <= TOLERANCE,
                  f"drawn {drawn}, server {truth}, error {error:.3f} px")
        await both(f"frame {out / 'frames' / 'a_3_settled.png'}", f"frame {out / 'frames' / 'b_3_settled.png'}")
    finally:
        try:
            problems = await stop_workers(windows) if windows else []
        finally:
            server.terminate()  # (even when a window already died: no server left behind)
            rest = (await out_stream.read()).decode(errors="replace")
            await server.wait()
            copies = sorted(p.name for p in Path(temp).glob("mesh-room-*"))
            for _ in range(20):  # (a just-stopped process's handles can take a moment to go)
                shutil.rmtree(temp, ignore_errors=True)
                if not os.path.exists(temp):
                    break
                await asyncio.sleep(0.25)
        text += ["server: " + r for r in rest.splitlines()] + [f"window problem: {p}" for p in problems]
        check("no copy of the project outlives the run (the processes' temp folder removed)", not os.path.exists(temp),
              f"{len(copies)} copies there when the processes stopped")
        ok = ok and not problems
        (out / "demo_log.json").write_text(json.dumps(log, indent=1), encoding="utf-8")
        (out / "demo_log.txt").write_text("\n".join(text) + "\n", encoding="utf-8")
    return ok


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("project", type=Path)
    parser.add_argument("room")
    parser.add_argument("out", type=Path)
    parser.add_argument("--strip-unsupported", action="store_true")
    args = parser.parse_args()
    ok = asyncio.run(run(args.project.resolve(), args.room, args.out.resolve(), args.strip_unsupported))
    print((args.out / "demo_log.txt").read_text(encoding="utf-8"))
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
