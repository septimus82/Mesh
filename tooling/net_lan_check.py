"""Online Step 2: the two-computer LAN test, run on PC A (checkout tooling; never CI). docs/networking/lan_testing.md.

    py -3.13 tooling/net_lan_check.py --lan 192.168.1.20 --report D:/lan_report.md [--minutes 20] [--idle-seconds 60]
    py -3.13 tooling/net_lan_check.py --lan 192.168.1.20 --report R.md --project D:/copy/of/project --scene ROOM

It makes a new temp folder holding a fresh DISPOSABLE character store and two key files (expedition mode, the
default; --project mode needs neither), starts ``mesh_net.server`` with ``--lan`` and ``--metrics``, and prints the
client command for PC A and for PC B (copy the printed folder to PC B first). The windows are the owner's to play:
this tool never sends input to them. The first --idle-seconds are the IDLE phase (leave the clients unconnected or
standing still); after that it is ACTIVE (move). Enter in this console toggles the phase. It runs until Ctrl+C or
--minutes, stops the server, writes a Markdown report (the server's metrics for the run and per phase, the joins,
leaves, refusals and reconnects it saw, and a checklist to tick), and deletes only the temp folder it made.

The join secret is an admission gate, not secure authentication; the traffic is unencrypted and observable on the
network. Neither the secret nor any key is ever printed or written into the report.
"""

from __future__ import annotations

import argparse
import json
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from statistics import median
from typing import Any

SECRET_LINE = "Mesh join secret written to "


def phase_at(wall: float, marks: list[tuple[float, str]]) -> str:
    """The phase in force at ``wall``: the last mark at or before it."""
    phase = marks[0][1]
    for at, name in marks:
        if at <= wall:
            phase = name
    return phase


def stats(lines: list[dict[str, Any]]) -> dict[str, Any] | None:
    """One phase from its per-second lines. Tick p50 is the median of the seconds' p50s, p95 the worst second's p95,
    max the run's max (the lines carry each second's spread, not every tick)."""
    if not lines:
        return None
    player_seconds = sum(line["player_count"] * line["seconds"] for line in lines)
    player_bytes = [b for line in lines for b in line["players"].values()]
    return {"seconds": round(sum(line["seconds"] for line in lines), 1),
            "p50": median(line["tick_ms"]["p50"] for line in lines), "p95": max(line["tick_ms"]["p95"] for line in lines),
            "max": max(line["tick_ms"]["max"] for line in lines), "overruns": sum(line["overruns"] for line in lines),
            "ticks": sum(line["ticks"] for line in lines),
            "cpu": round(sum(line["cpu_percent"] * line["seconds"] for line in lines) / sum(line["seconds"] for line in lines), 1),
            "memory_mib": round(max(line["memory_peak_bytes"] for line in lines) / 2**20, 1),
            "in_per_player": round(sum(b[0] for b in player_bytes) / player_seconds) if player_seconds else None,
            "out_per_player": round(sum(b[1] for b in player_bytes) / player_seconds) if player_seconds else None,
            "stalled": round(lines[-1]["stalled"] - lines[0]["stalled"], 3), "most_players": max(line["player_count"] for line in lines)}


def reconnects(events: list[dict[str, Any]]) -> list[str]:
    """Each leave, and whether that player came back (the world keeps a character's player number while it is
    retained, so the same number back is the same character), when, and into which room."""
    rows = []
    start = events[0]["wall"] if events else 0.0
    for i, leave in enumerate(events):
        if leave["event"] != "leave":
            continue
        back = next((e for e in events[i + 1:] if e["event"] == "join" and e.get("player") == leave["player"]), None)
        gone = f"{leave['wall'] - start:8.1f} s  P{leave['player']} left (room {leave.get('room') or 'the room'})"
        if back is None:
            rows.append(f"| {gone} | did not come back as P{leave['player']} |")
            continue
        same_room = back.get("room") == leave.get("room")
        rows.append(f"| {gone} | back after {back['wall'] - leave['wall']:.1f} s as the same player"
                    f"{' (resume)' if back.get('resume') else ''}, {'same room' if same_room else 'room ' + str(back.get('room'))} |")
    return rows


def build_report(records: list[dict[str, Any]], marks: list[tuple[float, str]], context: dict[str, str]) -> str:
    lines = [r for r in records if "tick_ms" in r and not r.get("summary")]
    events = [r for r in records if "event" in r]
    summary = next((r for r in reversed(records) if r.get("summary")), None)
    out = ["# Mesh LAN test report", ""]
    out += [f"- {key}: {value}" for key, value in context.items()]
    out += ["", "## Whole run (the server's summary)", ""]
    if summary is None:
        out.append("No summary line: the server did not stop cleanly (see the phases below).")
    else:
        t = summary["tick_ms"]
        per = summary["player_seconds"]
        out += [f"- {summary['seconds']:.0f} s, {summary['ticks']} ticks; tick (step + send) p50 {t['p50']} ms, "
                f"p95 {t['p95']} ms, max {t['max']} ms; overruns (longer than a tick) {summary['overruns']}; "
                f"stalled {summary['stalled']} s",
                f"- process CPU {summary['cpu_percent']} %; peak memory {summary['memory_peak_bytes'] / 2**20:.1f} MiB",
                f"- bytes in {summary['bytes_in']}, out {summary['bytes_out']}; per player "
                + (f"{summary['bytes_in'] / per:.0f} B/s in, {summary['bytes_out'] / per:.0f} B/s out" if per else "n/a")
                + f"; most players at once {summary['most_players']}"]
    out += ["", "## Idle and active phases", "",
            "| phase | seconds | tick p50 / worst p95 / max ms | overruns | CPU % | peak MiB | B/s per player in / out "
            "| stalled s | most players |", "|---|---|---|---|---|---|---|---|---|"]
    for phase in ("idle", "active"):
        s = stats([line for line in lines if phase_at(line["wall"], marks) == phase])
        if s is None:
            out.append(f"| {phase} | no data | | | | | | | |")
        else:
            out.append(f"| {phase} | {s['seconds']} | {s['p50']} / {s['p95']} / {s['max']} | {s['overruns']} | {s['cpu']} "
                       f"| {s['memory_mib']} | {s['in_per_player']} / {s['out_per_player']} | {s['stalled']} "
                       f"| {s['most_players']} |")
    kinds: dict[str, int] = {}
    for e in events:
        key = e["event"] + (f" ({e['reason']})" if "reason" in e else "") + (" (resume)" if e.get("resume") else "")
        kinds[key] = kinds.get(key, 0) + 1
    out += ["", "## Sessions seen", ""] + ([f"- {k}: {n}" for k, n in sorted(kinds.items())] or ["- none"])
    out += ["", "## Disconnects and reconnects", "", "| left | came back |", "|---|---|"]
    out += reconnects(events) or ["| none | |"]
    out += ["", "## Checklist (tick on the run)", "",
            "- [ ] PC A and PC B both joined the one room, each moved, and each saw the other move where it was",
            "- [ ] PC B network off ~10 s, then on, R: back as the same character in the same room; PC A unaffected",
            "- [ ] PC B's client killed and restarted with the same key file: back as the same character",
            "- [ ] the server kept running throughout",
            "- [ ] a client without --join-secret was refused (join_secret)",
            "- [ ] a client with a wrong or previous run's secret file was refused",
            "- [ ] a client given a non-private --server (e.g. 8.8.8.8) refused to start",
            "- [ ] the firewall rule was removed afterwards",
            "", "The join secret is an admission gate, not secure authentication; the traffic was unencrypted and "
            "observable on the network. Only disposable test characters were used; they are deleted with the temp "
            "folder.", ""]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lan", required=True, help="PC A's private address (ADDRESS[/PREFIX]), as mesh_net.server")
    parser.add_argument("--port", type=int, default=46870)
    parser.add_argument("--report", type=Path, required=True, help="where to write the Markdown report (new file)")
    parser.add_argument("--minutes", type=float, help="stop after this long (else Ctrl+C)")
    parser.add_argument("--idle-seconds", type=float, default=60.0, help="the idle phase at the start (default 60)")
    parser.add_argument("--project", type=Path, help="host this project's room instead (an operator-supplied copy)")
    parser.add_argument("--scene", help="with --project: the room")
    args = parser.parse_args(argv)
    if (args.project is None) != (args.scene is None):
        parser.error("--project and --scene go together")
    report = args.report.resolve()
    if report.exists():
        parser.error(f"{report} exists; a report never replaces a file")
    python = [sys.executable]
    temp = Path(tempfile.mkdtemp(prefix="mesh-lan-check-"))
    share = temp / "for_pc_b"
    share.mkdir()
    metrics = temp / "metrics.jsonl"
    server_cmd = [*python, "-m", "mesh_net.server", "--lan", args.lan, "--port", str(args.port), "--metrics", str(metrics)]
    try:
        if args.project is None:
            store = temp / "characters.db"
            admin = [*python, "-m", "mesh_net.characters"]
            subprocess.run([*admin, "new-store", str(store), "--disposable"], check=True, capture_output=True)
            for name, key in (("PlayerA", temp / "a.json"), ("PlayerB", share / "b.json")):
                subprocess.run([*admin, "create", str(store), name, "--key-file", str(key)], check=True, capture_output=True)
            server_cmd += ["--expedition", "--store", str(store)]
            client = [*python, "-m", "mesh_net.world_client"]
            own, other = ["--character", str(temp / "a.json")], ["--character", "<FOLDER>/b.json"]
        else:
            server_cmd += ["--project", str(args.project.resolve()), "--scene", args.scene]
            client = [*python, "-m", "mesh_net.scene_client", "--project", "<PROJECT>", "--scene", args.scene]
            own, other = [], []
        flags, stop = 0, signal.SIGINT
        if sys.platform == "win32":  # (its own process group, stopped with Ctrl+Break: the server then writes its summary)
            flags, stop = subprocess.CREATE_NEW_PROCESS_GROUP, signal.CTRL_BREAK_EVENT
        server = subprocess.Popen(server_cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                  creationflags=flags)
        started = time.time()
        marks = [(started, "idle"), (started + args.idle_seconds, "active")]
        ready = threading.Event()

        def pump() -> None:
            assert server.stdout is not None
            with (temp / "server.log").open("w", encoding="utf-8") as log:
                for line in server.stdout:
                    log.write(line)
                    print(f"[server] {line}", end="", flush=True)
                    if line.startswith(SECRET_LINE):
                        shutil.copyfile(line[len(SECRET_LINE):].split(" (each client")[0].strip(), share / "join_secret.txt")
                    if line.startswith("Mesh room listening on "):
                        ready.set()

        threading.Thread(target=pump, daemon=True).start()
        while not ready.wait(0.5):
            if server.poll() is not None:
                print(f"The server stopped (exit {server.returncode}); see its lines above.")
                return 1
        address = args.lan.split("/")[0]
        target = ["--server", address, "--port", str(args.port)]
        pc_a = [str(args.project) if c == "<PROJECT>" else c for c in client] + target + own
        pc_b = ["python", *client[1:], *target, *other, "--join-secret", "<FOLDER>/join_secret.txt"]
        project_note = "; <PROJECT> = its own copy of the project" if args.project else ""
        secret_a = str(share / "join_secret.txt")
        print("", f"Copy this folder to PC B (a USB stick): {share}",
              f"PC B (<FOLDER> = where you copied it{project_note}):", f"  {subprocess.list2cmdline(pc_b)}",
              "PC A:", f"  {subprocess.list2cmdline([*pc_a, '--join-secret', secret_a])}",
              f"IDLE for the first {args.idle_seconds:.0f} s, then ACTIVE; Enter toggles. Ctrl+C ends the test.", "",
              sep="\n", flush=True)

        def keys() -> None:
            for _ in sys.stdin:
                phase = "active" if phase_at(time.time(), marks) == "idle" else "idle"
                marks.append((time.time(), phase))
                print(f"phase: {phase.upper()}", flush=True)

        threading.Thread(target=keys, daemon=True).start()
        deadline = started + args.minutes * 60 if args.minutes else None
        try:
            while server.poll() is None and (deadline is None or time.time() < deadline):
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        if server.poll() is None:
            server.send_signal(stop)
            try:
                server.wait(15)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
        time.sleep(0.5)  # (the pump's last lines)
        records = [json.loads(line) for line in metrics.read_text(encoding="utf-8").splitlines()] if metrics.exists() else []
        context = {"date": time.strftime("%Y-%m-%d %H:%M"), "server": f"{address}:{args.port}",
                   "mode": "project room" if args.project else "expedition, disposable characters",
                   "server exit": str(server.returncode), "temp folder (deleted)": str(temp)}
        with report.open("x", encoding="utf-8") as handle:
            handle.write(build_report(records, marks, context))
        print(f"Report written to {report}")
        return 0
    finally:
        shutil.rmtree(temp, ignore_errors=True)  # (only the folder this run made)


if __name__ == "__main__":
    raise SystemExit(main())
