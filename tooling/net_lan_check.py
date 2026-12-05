"""Online Step 2: the two-computer LAN test, run on PC A (checkout tooling; never CI). docs/networking/lan_testing.md.

    py -3.13 tooling/net_lan_check.py --lan 192.168.1.20 --report D:/lan_report.md [--minutes 20] [--idle-seconds 60]
    py -3.13 tooling/net_lan_check.py --lan 192.168.1.20 --report R.md --project D:/copy/of/project --scene ROOM

It makes a new temp folder holding a fresh DISPOSABLE character store and two key files (expedition mode, the
default; --project mode needs neither), starts ``mesh_net.server`` with ``--lan`` and ``--metrics``, and prints the
client command for PC A and for PC B (copy the printed folder to PC B first). The windows are the owner's to play:
this tool never sends input to them. The first --idle-seconds are the IDLE phase (leave the clients unconnected or
standing still); after that it is ACTIVE (move). Enter in this console toggles the phase. It runs until Ctrl+C or
--minutes, stops the server, writes a Markdown report (the server's metrics for the run and per phase, the joins,
leaves, refusals and reconnects it saw, and the checklist of the mode it ran), and deletes the temp folder it made
(the disposable store, the key files and the copy of the join secret).

It always ends the server it started, whatever happens (Ctrl+C while it starts, a failure, an error), and never
throws a run's measurements away: if the report can't be written, the metrics are kept beside it.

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
READY_LINE = "Mesh room listening on "
READY_TIMEOUT = 120.0  # s for the server to start listening
STOP_GRACE = 15.0  # s for the server to stop cleanly (its summary, its secret file deleted) before it is killed

CHECKLISTS = {
    "expedition": [
        "PC A and PC B both joined (each with its own disposable character), each moved, and each saw the other move "
        "where it was",
        "PC B network off ~10 s, then on, R: back as the same character in the same room (the table above: same "
        "player, same room); PC A unaffected",
        "PC B's client killed and restarted with the same key file: back as the same character",
        "the server kept running throughout",
    ],
    "project": [
        "PC A and PC B both joined the one shared room, each moved, and each saw the other move where it was "
        "(positions agree)",
        "PC B network off ~10 s, then on: PC B rejoined the room (R, or N as a NEW player); PC A unaffected",
        "PC B's client killed and restarted: it joined again as a NEW player (a project room keeps no character, "
        "so nothing persistent is checked here)",
        "the server kept running throughout",
    ],
}
NEGATIVE_CHECKS = [
    "a client without --join-secret was refused (join_secret)",
    "a client with a wrong or previous run's secret file was refused",
    "a client given a non-private --server (e.g. 8.8.8.8) refused to start",
    "the firewall rule was removed afterwards, and the copied folder deleted from PC B",
]


def phase_at(wall: float, marks: list[tuple[float, str]]) -> str:
    """The phase in force at ``wall``: the last mark at or before it."""
    phase = marks[0][1]
    for at, name in marks:
        if at <= wall:
            phase = name
    return phase


def line_phase(line: dict[str, Any], marks: list[tuple[float, str]]) -> str:
    """The one phase a per-second line belongs to: the phase in force at its interval's midpoint (so no second is
    counted in both phases, nor lost)."""
    return phase_at(line["wall"] - line["seconds"] / 2, marks)


def stats(lines: list[dict[str, Any]]) -> dict[str, Any] | None:
    """One phase from its per-second lines (each with ``stalled_delta``: its own increase of ``stalled``). Tick p50
    is APPROXIMATE (the median of the seconds' p50s), so is p95 (the worst second's); max is exact. The last, partial
    line may hold no tick (its zero spread is left out) and no CPU % (null: too short to measure; left out)."""
    if not lines:
        return None
    player_seconds = sum(line["player_seconds"] for line in lines)
    player_bytes = [b for line in lines for b in line["players"].values()]
    seconds = sum(line["seconds"] for line in lines)
    ticked = [line["tick_ms"] for line in lines if line["ticks"]]
    measured = [line for line in lines if line["cpu_percent"] is not None]
    cpu_seconds = sum(line["seconds"] for line in measured)
    return {"seconds": round(seconds, 1), "p50": median(t["p50"] for t in ticked) if ticked else None,
            "p95": max(t["p95"] for t in ticked) if ticked else None, "max": max(t["max"] for t in ticked) if ticked else None,
            "overruns": sum(line["overruns"] for line in lines), "ticks": sum(line["ticks"] for line in lines),
            "cpu": round(sum(line["cpu_percent"] * line["seconds"] for line in measured) / cpu_seconds, 1) if cpu_seconds else None,
            "memory_mib": round(max(line["memory_peak_bytes"] for line in lines) / 2**20, 1),
            "in_per_player": round(sum(b[0] for b in player_bytes) / player_seconds) if player_seconds else None,
            "out_per_player": round(sum(b[1] for b in player_bytes) / player_seconds) if player_seconds else None,
            "stalled": round(sum(line["stalled_delta"] for line in lines), 3),
            "most_players": max(line["player_count"] for line in lines)}


def reconnects(events: list[dict[str, Any]], mode: str) -> list[str]:
    """Each leave, and what came back. Expedition: whether that player came back (the world keeps a character's
    player number while it is retained, so the same number back is the same character), when, and into which room.
    Project room: the next join, a new player (nothing persists)."""
    rows = []
    start = events[0]["wall"] if events else 0.0
    for i, leave in enumerate(events):
        if leave["event"] != "leave":
            continue
        gone = f"{leave['wall'] - start:8.1f} s  P{leave['player']} left (room {leave.get('room') or 'the room'})"
        later = [e for e in events[i + 1:] if e["event"] == "join"]
        if mode == "project":
            nxt = later[0] if later else None
            rows.append(f"| {gone} | " + (f"next join after {nxt['wall'] - leave['wall']:.1f} s: P{nxt['player']}, a new "
                                          "player" if nxt else "no later join") + " |")
            continue
        back = next((e for e in later if e.get("player") == leave["player"]), None)
        if back is None:
            rows.append(f"| {gone} | did not come back as P{leave['player']} |")
            continue
        same_room = back.get("room") == leave.get("room")
        rows.append(f"| {gone} | back after {back['wall'] - leave['wall']:.1f} s as the same player"
                    f"{' (resume)' if back.get('resume') else ''}, {'same room' if same_room else 'room ' + str(back.get('room'))} |")
    return rows


def build_report(records: list[dict[str, Any]], marks: list[tuple[float, str]], context: dict[str, str],
                 mode: str = "expedition") -> str:
    lines, before = [], 0.0
    for record in records:
        if "tick_ms" in record and not record.get("summary"):
            lines.append({**record, "stalled_delta": record["stalled"] - before})
            before = record["stalled"]
    events = [r for r in records if "event" in r]
    summary = next((r for r in reversed(records) if r.get("summary")), None)
    out = ["# Mesh LAN test report", ""]
    out += [f"- {key}: {value}" for key, value in context.items()]
    out += ["", "Bytes are APPLICATION PAYLOAD (the frames the server wrote and read), not network bandwidth: TCP/IP "
            "headers, ACKs and retransmissions are not counted (Windows Resource Monitor, or Get-NetAdapterStatistics "
            "before and after, measures the network).", "", "## Whole run (the server's summary: exact)", ""]
    if summary is None:
        out.append("No summary line: the server did not stop cleanly (see the phases below).")
    else:
        t = summary["tick_ms"]
        per = summary["player_seconds"]
        out += [f"- {summary['seconds']:.0f} s, {summary['ticks']} ticks; tick (step + send) p50 {t['p50']} ms, "
                f"p95 {t['p95']} ms, max {t['max']} ms; overruns (longer than a tick) {summary['overruns']}; "
                f"stalled {summary['stalled']} s",
                f"- process CPU {summary['cpu_percent']} %; peak memory {summary['memory_peak_bytes'] / 2**20:.1f} MiB",
                f"- payload bytes in {summary['bytes_in']}, out {summary['bytes_out']}; per player "
                + (f"{summary['bytes_in'] / per:.0f} B/s in, {summary['bytes_out'] / per:.0f} B/s out" if per else "n/a")
                + f" (over {per} player-seconds); most players at once {summary['most_players']}"]
    out += ["", "## Idle and active phases", "",
            "Tick p50 and p95 here are APPROXIMATIONS (the median of the seconds' p50s, the worst second's p95); max, "
            "overruns, CPU, memory, payload and stalled are exact sums or peaks of the phase's seconds. The whole-run "
            "figures above are exact.", "",
            "| phase | seconds | tick ~p50 / ~p95 / max ms | overruns | CPU % | peak MiB | payload B/s per player in / out "
            "| stalled s | most players |", "|---|---|---|---|---|---|---|---|---|"]
    for phase in ("idle", "active"):
        s = stats([line for line in lines if line_phase(line, marks) == phase])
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
    out += reconnects(events, mode) or ["| none | |"]
    title = "expedition: disposable persistent characters" if mode == "expedition" else "project room: no accounts"
    out += ["", f"## Checklist ({title}; tick on the run)", ""]
    out += [f"- [ ] {item}" for item in CHECKLISTS[mode] + NEGATIVE_CHECKS]
    out += ["", "The join secret is an admission gate, not secure authentication; the traffic was unencrypted and "
            "observable on the network."
            + (" Only disposable test characters were used; they are deleted with the temp folder."
               if mode == "expedition" else ""), ""]
    return "\n".join(out)


def read_records(path: Path) -> list[dict[str, Any]]:
    """The metrics file's records; a line cut short (a killed server) or otherwise unreadable is skipped."""
    records = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines() if path.exists() else []:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            records.append(record)
    return records


def server_command(args: argparse.Namespace, metrics: Path, store: Path | None) -> list[str]:
    cmd = [sys.executable, "-m", "mesh_net.server", "--lan", args.lan, "--port", str(args.port), "--metrics", str(metrics)]
    if store is not None:
        return [*cmd, "--expedition", "--store", str(store)]
    return [*cmd, "--project", str(args.project.resolve()), "--scene", args.scene]


def copy_secret(source: str, destination: Path) -> None:
    shutil.copyfile(source, destination)


def write_report(path: Path, text: str) -> None:
    with path.open("x", encoding="utf-8") as handle:
        handle.write(text)


def pump(server: subprocess.Popen[str], log_path: Path, secret_copy: Path, ready: threading.Event,
         failed: list[str]) -> None:
    """The server's output: to its log and this console; the join secret file copied for PC B; ``ready`` once it
    listens with that copy made. A failure is recorded in ``failed`` and ends the pump (the caller sees it dead)."""
    assert server.stdout is not None
    copied = False
    try:
        with log_path.open("w", encoding="utf-8") as log:
            for line in server.stdout:
                log.write(line)
                print(f"[server] {line}", end="", flush=True)
                if line.startswith(SECRET_LINE):
                    copy_secret(line[len(SECRET_LINE):].split(" (each client")[0].strip(), secret_copy)
                    copied = True
                elif line.startswith(READY_LINE):
                    if not copied:
                        failed.append("the server named no join secret file")
                        return
                    ready.set()
    except OSError as exc:
        failed.append(f"{type(exc).__name__}: {exc}")


def stop_server(server: subprocess.Popen[str], stop: int) -> None:
    """End the server: cleanly (Ctrl+Break / SIGINT: its summary written, its secret file deleted), else killed."""
    if server.poll() is not None:
        return
    try:
        server.send_signal(stop)
        server.wait(STOP_GRACE)
    except (OSError, subprocess.TimeoutExpired):
        server.kill()
        server.wait()


def run(args: argparse.Namespace, temp: Path, report: Path) -> bool:
    """One test; True once its report is written. The server it starts is always ended before this returns."""
    share = temp / "for_pc_b"
    share.mkdir()
    metrics = temp / "metrics.jsonl"
    mode = "project" if args.project is not None else "expedition"
    store = None
    if mode == "expedition":
        store = temp / "characters.db"
        admin = [sys.executable, "-m", "mesh_net.characters"]
        subprocess.run([*admin, "new-store", str(store), "--disposable"], check=True, capture_output=True)
        for name, key in (("PlayerA", temp / "a.json"), ("PlayerB", share / "b.json")):
            subprocess.run([*admin, "create", str(store), name, "--key-file", str(key)], check=True, capture_output=True)
        client = [sys.executable, "-m", "mesh_net.world_client"]
        own, other = ["--character", str(temp / "a.json")], ["--character", "<FOLDER>/b.json"]
    else:
        client = [sys.executable, "-m", "mesh_net.scene_client", "--project", "<PROJECT>", "--scene", args.scene]
        own, other = [], []
    flags, stop = 0, signal.SIGINT
    if sys.platform == "win32":  # (its own process group, stopped with Ctrl+Break: the server then cleans up)
        flags, stop = subprocess.CREATE_NEW_PROCESS_GROUP, signal.CTRL_BREAK_EVENT
    server = subprocess.Popen(server_command(args, metrics, store), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, creationflags=flags)
    reader: threading.Thread | None = None
    started = time.time()
    marks = [(started, "idle"), (started + args.idle_seconds, "active")]
    try:
        ready, failed = threading.Event(), list[str]()
        reader = threading.Thread(target=pump, args=(server, temp / "server.log", share / "join_secret.txt", ready, failed),
                                  daemon=True)
        reader.start()
        limit = time.monotonic() + READY_TIMEOUT
        while not ready.is_set():
            if server.poll() is not None or not reader.is_alive() or time.monotonic() > limit:
                why = "; ".join(failed) or (f"it exited ({server.returncode})" if server.poll() is not None else "timed out")
                print(f"The server did not start: {why}. See its lines above.", flush=True)
                return False
            time.sleep(0.2)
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
            try:
                for _ in sys.stdin:
                    phase = "active" if phase_at(time.time(), marks) == "idle" else "idle"
                    marks.append((time.time(), phase))
                    print(f"phase: {phase.upper()}", flush=True)
            except (OSError, ValueError):
                return  # (no console to read: phases from --idle-seconds only)

        threading.Thread(target=keys, daemon=True).start()
        deadline = started + args.minutes * 60 if args.minutes else None
        try:
            while server.poll() is None and (deadline is None or time.time() < deadline):
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
    finally:
        stop_server(server, stop)
        if reader is not None:
            reader.join(5)
        if server.stdout is not None and (reader is None or not reader.is_alive()):
            server.stdout.close()  # (never under a pump still reading: that would block)
    context = {"date": time.strftime("%Y-%m-%d %H:%M"), "server": f"{args.lan.split('/')[0]}:{args.port}",
               "mode": "project room (no accounts)" if mode == "project" else "expedition, disposable characters",
               "server exit": str(server.returncode), "temp folder (deleted)": str(temp)}
    text = build_report(read_records(metrics), marks, context, mode)
    try:
        write_report(report, text)
    except OSError as exc:
        print(f"The report could not be written to {report}: {exc}", flush=True)
        return False
    print(f"Report written to {report}", flush=True)
    return True


def finish(temp: Path, report: Path, written: bool) -> None:
    """Delete the run's temp folder (its disposable store, key files and secret copy), first keeping the metrics beside
    the report when no report was written; if they can't be kept, the folder stays and is named."""
    metrics = temp / "metrics.jsonl"
    if not written and metrics.exists() and metrics.stat().st_size:
        kept = report.with_name(report.stem + ".metrics.jsonl")
        try:
            with kept.open("xb") as handle:
                handle.write(metrics.read_bytes())
            print(f"The run's metrics are kept in {kept}", flush=True)
        except OSError as exc:
            print(f"The run's metrics could not be kept ({exc}): they stay in {temp} (delete it after: it holds "
                  "disposable keys)", flush=True)
            return
    try:
        shutil.rmtree(temp)
    except OSError as exc:
        print(f"Could not delete {temp} ({exc}): delete it yourself (it holds disposable keys)", flush=True)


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
    if not report.parent.is_dir():
        parser.error(f"{report.parent} is not a folder")
    if report.exists():
        parser.error(f"{report} exists; a report never replaces a file")
    temp = Path(tempfile.mkdtemp(prefix="mesh-lan-check-"))
    written = False
    try:
        written = run(args, temp, report)
        return 0 if written else 1
    except KeyboardInterrupt:
        print("Stopped before the test began; the server was ended.", flush=True)
        return 130
    finally:
        finish(temp, report, written)


if __name__ == "__main__":
    raise SystemExit(main())
