"""Opt-in LAN test mode (Online Step 2): address rules, the join secret and server metrics. Graphics-free.

Loopback (127.0.0.1) stays the default everywhere. ``python -m mesh_net.server --lan ADDRESS`` serves one of this
machine's own private IPv4 addresses, for a test on a trusted private network: never a wildcard, a public address,
IPv6 or a hostname. A LAN server also refuses connections from outside the address's subnet and joins without the
run's join secret, and serves only a disposable character store. The join secret is an ADMISSION GATE against a
stray client on the same network, not secure authentication. The wire is NOT encrypted: character keys, the join
secret and all play stay observable to anyone on the network, so disposable test values only. The secret is written
to its file and nowhere else (never printed, logged or measured). See docs/networking/lan_testing.md.
"""

from __future__ import annotations

import hmac
import ipaddress
import json
import os
import re
import secrets
import socket
import sys
import tempfile
import time
import weakref
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Interface, IPv4Network
from pathlib import Path
from typing import Any

from . import protocol as wire

LOOPBACK = "127.0.0.1"
PRIVATE = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16"))
DEFAULT_PREFIX = 24  # the subnet a LAN server accepts peers from, unless ADDRESS/PREFIX says otherwise
SECRET = re.compile(r"[0-9a-f]{32}")


class SecretRefused(wire.Invalid):
    """A join to a LAN server without the run's join secret (or with another)."""

    code = "join_secret"  # (the ``refused`` frame's code, as wire.VersionMismatch's)


@dataclass(frozen=True)
class LanMode:
    """What a LAN server binds (``address``), whom it accepts (``networks``) and the run's join ``secret``."""

    address: str
    networks: tuple[IPv4Network, ...]
    secret: str


def _private(text: str) -> tuple[IPv4Address, IPv4Network]:
    if not text:
        raise ValueError("an empty address is a wildcard (every interface): give this machine's own private address")
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        raise ValueError(f"{text[:64]!r} is not an IPv4 address (a hostname is never accepted)") from None
    if address.is_unspecified:
        raise ValueError(f"{address} is a wildcard: give this machine's own private address")
    if not isinstance(address, IPv4Address):
        raise ValueError(f"{address} is IPv6: LAN mode is IPv4 only")
    if address.is_loopback:
        raise ValueError(f"{address} is loopback: LAN mode needs a real interface (leave --lan off for loopback)")
    block = next((n for n in PRIVATE if address in n), None)
    if not isinstance(block, IPv4Network):
        raise ValueError(f"{address} is not private (10/8, 172.16/12, 192.168/16, 169.254/16): a public network is "
                         "never served")
    return address, block


def lan_interface(text: str, local: Collection[IPv4Address]) -> IPv4Interface:
    """``--lan ADDRESS[/PREFIX]``: a private IPv4 address of this machine (one of ``local``) and the subnet whose
    peers it accepts (default /24; the PREFIX must keep it inside the address's private block). ValueError naming
    what is wrong."""
    text = text.strip()
    address_text, slash, prefix_text = text.partition("/")
    address, block = _private(address_text)
    if address not in local:
        raise ValueError(f"{address} is not an address of this machine (ipconfig / ip addr lists them)")
    prefix = DEFAULT_PREFIX
    if slash:
        if not prefix_text.isdigit() or not 8 <= int(prefix_text) <= 30:
            raise ValueError(f"{text[:64]!r}: the prefix is a whole number from 8 to 30")
        prefix = int(prefix_text)
    interface = IPv4Interface(f"{address}/{prefix}")
    if not interface.network.subnet_of(block):
        raise ValueError(f"{interface.network} reaches outside the private block {block}")
    return interface


def server_address(text: str) -> str:
    """A client's ``--server``: 127.0.0.1 (the default), or a private IPv4 address (another machine's: not checked
    against this one's). ValueError naming what is wrong."""
    text = text.strip()
    if text == LOOPBACK:
        return LOOPBACK
    if "/" in text:
        raise ValueError(f"{text[:64]!r}: give the server's address alone, no prefix")
    return str(_private(text)[0])


def local_addresses() -> set[IPv4Address]:
    """This machine's IPv4 addresses, as its own name resolves (no traffic leaves the machine on Windows)."""
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except OSError:
        return set()
    return {IPv4Address(info[4][0]) for info in infos}


def peer_allowed(peer: Any, networks: Iterable[IPv4Network]) -> bool:
    """Whether a connection's peer (asyncio's ``peername``: (host, port, ...), or None) is inside ``networks``."""
    try:
        address = ipaddress.ip_address(peer[0])
    except (TypeError, IndexError, ValueError):
        return False
    return any(address in network for network in networks)


def secret_matches(given: object, secret: str) -> bool:
    """A join's ``secret`` against the run's, in constant time."""
    return isinstance(given, str) and hmac.compare_digest(given.encode("utf-8", "surrogatepass"), secret.encode())


def write_secret() -> tuple[Path, str]:
    """A fresh join secret in a new private file named by this process (the caller deletes it at exit)."""
    secret = secrets.token_hex(16)
    fd, name = tempfile.mkstemp(prefix="mesh-join-secret-", suffix=".txt")
    with os.fdopen(fd, "w", encoding="ascii") as handle:
        handle.write(secret + "\n")
    return Path(name), secret


def read_secret(path: str | Path) -> str:
    """A client's ``--join-secret FILE``. ValueError when it holds no join secret."""
    text = Path(path).read_text(encoding="ascii", errors="replace").strip()
    if not SECRET.fullmatch(text):
        raise ValueError(f"{path} does not hold a Mesh join secret")
    return text


def add_client_arguments(parser: Any) -> None:
    parser.add_argument("--server", default=LOOPBACK, help="the server's address: 127.0.0.1 (default), or for a LAN "
                        "test the private address its --lan serves")
    parser.add_argument("--join-secret", help="for a LAN server: the join secret file it wrote")


def client_target(parser: Any, args: Any) -> tuple[str, str | None]:
    """(server address, join secret or None) from add_client_arguments' flags; a bad one ends with parser.error."""
    try:
        return server_address(args.server), read_secret(args.join_secret) if args.join_secret else None
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
        raise  # (parser.error exits)


def memory() -> tuple[int, int]:
    """(current, peak) resident memory of this process in bytes (Windows: working set); 0 where the OS won't say."""
    if sys.platform == "win32":
        import ctypes  # noqa: PLC0415
        from ctypes import wintypes  # noqa: PLC0415

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        *((name, ctypes.c_size_t) for name in (
                            "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
                            "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage",
                            "PeakPagefileUsage"))]

        counters = Counters()
        counters.cb = ctypes.sizeof(Counters)
        kernel, psapi = ctypes.WinDLL("kernel32"), ctypes.WinDLL("psapi")
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        if not psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
            return 0, 0
        return int(counters.WorkingSetSize), int(counters.PeakWorkingSetSize)
    try:
        fields = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines() if ":" in line)
        return int(fields["VmRSS"].split()[0]) * 1024, int(fields["VmHWM"].split()[0]) * 1024
    except (OSError, KeyError, ValueError):
        import resource  # noqa: PLC0415

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss  # (KiB, but bytes on macOS)
        return 0, peak if sys.platform == "darwin" else peak * 1024


def _spread(durations: list[float]) -> dict[str, float]:
    """p50 / p95 / max of tick durations (s) in ms, nearest rank."""
    if not durations:
        return {"p50": 0.0, "p95": 0.0, "max": 0.0}
    ordered = sorted(durations)
    pick = lambda q: ordered[min(len(ordered) - 1, int(q * len(ordered)))]  # noqa: E731
    return {"p50": round(pick(0.5) * 1000, 3), "p95": round(pick(0.95) * 1000, 3), "max": round(ordered[-1] * 1000, 3)}


class Count:
    def __init__(self) -> None:
        self.bytes_in = self.bytes_out = self.mark_in = self.mark_out = 0


class Metrics:
    """``--metrics FILE``: one JSON line a second (tick p50/p95/max of the room's step + send, overruns: ticks whose
    step + send took longer than a tick, process CPU %, memory, bytes in and out per player and in all, players,
    stalled), session events as they happen (join, leave, refused), and a summary line at exit; each with ``wall``
    (time.time) so a reader can split a run into phases. Appended to FILE, flushed each line."""

    def __init__(self, path: Path, interval: float = 1.0, clock: Callable[[], float] = time.perf_counter,
                 budget: float = 1 / wire.HZ) -> None:
        self.file = path.open("a", encoding="utf-8")
        self.interval, self.clock, self.budget = interval, clock, budget  # budget: a tick's time (s); longer overruns
        self.start = self.at = clock()
        self.cpu_start = self.cpu_at = time.process_time()
        self.second: list[float] = []
        self.run: list[float] = []  # ponytail: every tick of the run kept (20 floats/s); a histogram if runs get long
        self.counts: weakref.WeakKeyDictionary[Any, Count] = weakref.WeakKeyDictionary()  # writer -> its connection's
        self.total = Count()
        self.player_seconds = 0.0
        self.most = 0
        self.overruns = self.second_overruns = 0

    def _line(self, record: dict[str, Any]) -> None:
        self.file.write(json.dumps(record, separators=(",", ":"), sort_keys=True) + "\n")
        self.file.flush()

    def count(self, reader: Any, writer: Any) -> None:
        """Count a connection's bytes as they arrive (reader.feed_data) and as they are sent (writer.write)."""
        count, total = self.counts.setdefault(writer, Count()), self.total
        feed, write = reader.feed_data, writer.write

        def fed(data: bytes) -> None:
            count.bytes_in += len(data)
            total.bytes_in += len(data)
            feed(data)

        def wrote(data: bytes) -> None:
            count.bytes_out += len(data)
            total.bytes_out += len(data)
            write(data)

        reader.feed_data, writer.write = fed, wrote

    def event(self, kind: str, **fields: Any) -> None:
        self._line({"event": kind, "t": round(self.clock() - self.start, 3), "wall": round(time.time(), 3), **fields})

    def tick(self, seconds: float, peers: dict[int, Any], stalled: float) -> None:
        self.second.append(seconds)
        self.run.append(seconds)
        if seconds > self.budget:
            self.overruns += 1
            self.second_overruns += 1
        now = self.clock()
        if now - self.at < self.interval:
            return
        cpu = time.process_time()
        current, peak = memory()
        players: dict[str, list[int]] = {}
        for pid, writer in sorted(peers.items()):
            count = self.counts.get(writer)
            if count is not None:
                players[str(pid)] = [count.bytes_in - count.mark_in, count.bytes_out - count.mark_out]
                count.mark_in, count.mark_out = count.bytes_in, count.bytes_out
        total = self.total
        self._line({"t": round(now - self.start, 3), "wall": round(time.time(), 3), "seconds": round(now - self.at, 3),
                    "ticks": len(self.second), "tick_ms": _spread(self.second), "overruns": self.second_overruns,
                    "cpu_percent": round(100 * (cpu - self.cpu_at) / (now - self.at), 1), "memory_bytes": current,
                    "memory_peak_bytes": peak, "bytes_in": total.bytes_in - total.mark_in, "bytes_out": total.bytes_out - total.mark_out,
                    "players": players, "player_count": len(peers), "stalled": round(stalled, 3)})
        self.player_seconds += len(peers) * (now - self.at)
        self.most = max(self.most, len(peers))
        total.mark_in, total.mark_out = total.bytes_in, total.bytes_out
        self.second, self.at, self.cpu_at, self.second_overruns = [], now, cpu, 0

    def close(self, stalled: float) -> None:
        """The run's summary line; then the file is closed."""
        seconds = max(1e-9, self.clock() - self.start)
        self._line({"summary": True, "wall": round(time.time(), 3), "seconds": round(seconds, 3), "ticks": len(self.run),
                    "tick_ms": _spread(self.run), "overruns": self.overruns,
                    "cpu_percent": round(100 * (time.process_time() - self.cpu_start) / seconds, 1),
                    "memory_peak_bytes": memory()[1], "bytes_in": self.total.bytes_in,
                    "bytes_out": self.total.bytes_out, "player_seconds": round(self.player_seconds, 3),
                    "most_players": self.most, "stalled": round(stalled, 3)})
        self.file.close()
