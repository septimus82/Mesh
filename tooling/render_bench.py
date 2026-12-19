"""Rendering benchmark baseline (R-P0): generated 2D and HD-2D rooms with N sprites, measured in one hidden window.

    py -3.13 tooling/render_bench.py --out OUT_DIR [--rooms 2d,hd2d] [--modes static,moving,animated]
        [--counts 100,250,500,1000,2000] [--warmup 10] [--frames 60] [--min-frames 34] [--repeats 3] [--count-frames 20]
        [--seed 7] [--spin-up 30] [--textures 20]

Measurement only: nothing in the engine is changed. OUT_DIR must not exist (or be empty); it gets the disposable
project the rooms are generated into (``project/``, Mesh's own bundled art only), a user folder for the run
(``user/``: MESH_USER_DIR, MESH_PROJECTS_*, MESH_RUNTIME_SETTINGS_PATH are always pointed there; values they had are
recorded in summary.json), one raw JSON per pass (``raw/``, every frame's samples), ``summary.json`` (metadata +
aggregates, rewritten after every scenario) and ``summary.md``. Both JSON kinds carry ``schema_version``.

Workloads (identical for a given seed, room, mode and count): N entities on a seeded layout, half of them placed inside
the fixed camera's 2D view and half elsewhere on a 2560 x 1440 px map, the player (the camera follows it) standing
still at the map's centre. Textures: 20 single frames cropped from five of Mesh's starter sheets (static, moving), or
4-frame walk clips over those sheets (animated: 80 distinct frames), so batches are mixed (``--textures N`` uses only
the first N of the 20, e.g. 1 for a single-texture variant). ``moving``: the tool sets
each entity's position from a seeded circle of the frame index before each update, OUTSIDE the timed region: no
movement, physics or behaviour cost is measured, only what the moved sprites cost the engine's update and draw.
Fixed dt (1/60 s) per update; no workload reads the wall clock. No audio (pyglet's silent driver), hidden windows only.

The run starts with ``--spin-up`` seconds of discarded frames (spin_up: the first scenario ran slow without). A scenario
(room, mode, N) is: for each repeat, a fresh load of the room, 60 settle updates, ``--warmup`` drawn frames
(discarded), then the measured frames: ``--frames`` up to 250 entities, proportionally fewer above that, never fewer
than ``--min-frames`` (frames_for). Then one more load, the same settle and warm-up, and ``--count-frames``
*instrumented* frames for draw calls and HD-2D on-screen counts. Every load is followed by ``gc.collect()`` (outside
the timing), so the load's garbage is not collected inside measured frames. Their timings are kept but never aggregated, because
the counting wrappers cost time. Free RAM is checked before each scenario; below ``--min-free-gb`` the run stops
cleanly and writes what it has.

Three different times, not to be confused:
* serialized frame time (frame_ms): CPU update + CPU draw + waiting for the GPU to finish, every frame, one after
  another. CPU and GPU never overlap, so 1000 / frame_ms is a pessimistic FPS.
* GPU timing span (gpu_ms): the timer query around the draw. It includes the GPU idling while the CPU feeds it, so it
  is not GPU busy time; it also moves with the GPU's clock state, which the tool does not control.
* actual gameplay performance: not measured by this tool. In the running game the CPU's next frame overlaps the GPU's
  last one, vsync is on, and game logic, behaviours and physics run; none of that is in these numbers.

How each metric is measured (also in summary.json "methods"):
* update_ms / draw_ms: the engine's own PerfStats samples (GameWindow.on_update / on_draw, CPU wall time).
* frame_ms: serialized frame time: wall time from before on_update to after the GPU finished (the timer query's
  result, ctx.finish()) and arcade's ctx.gc() ran (what Window.flip() runs; the hidden window's buffers are never
  swapped). Mean FPS = 1000 / mean frame_ms: pessimistic, not gameplay FPS (CPU and GPU serialized, no vsync).
  The "moving" repositioning runs before the timed region starts.
* gpu_ms: a GL_TIME_ELAPSED query (arcade ctx.query) around on_draw; "not measurable" with the reason when the context
  has no timer queries. Software renderers (llvmpipe) are flagged untrusted. It is the span on the GPU's timeline from
  the frame's first command to its last, so it includes the GPU idling while a slow CPU feeds it: for a CPU-bound frame
  it is an upper bound on GPU work, not GPU busy time. It also scales with the GPU's clock state (power management),
  which the tool does not pin: an identical workload can read several times lower when the GPU happens to be clocked up.
* gpu_tail_ms: wall time from on_draw returning to the GPU finishing (the query's result, ctx.finish()): GPU work not
  hidden behind the CPU's submission (a lower bound on GPU work).
* draw_calls: GL draw calls counted by wrapping every binding, in the loaded pyglet and arcade modules, of each
  glDraw* / glMultiDraw* name pyglet.gl exposes except glDrawBuffer(s) (instrumented pass only; the names are in
  summary.json "draw_entry_points", the bindings wrapped in each instrumented raw file). Also recorded: the engine's own estimates (render.draw_calls,
  tile_draw_calls in 2D; Hd2dRenderer.stats() draw_calls / shadow_draws in HD-2D).
* visible: 2D, the engine's render_sprites_submitted counter (sprites that passed its camera cull and went to the
  render queue; culled = world.entities.count - that; its render_sprites_culled counter is never incremented, so it is
  not used). HD-2D: the renderer culls no sprites; the tool counts billboards with a corner inside the clip volume of the renderer's last
  view-projection (instrumented pass only).
* GL objects: arcade ctx.stats (created, freed) per kind, per-frame deltas, live counts at the end of each pass
  (queries left out: arcade's freed count for them overshoots).
* percentiles: nearest rank (index int(n * q)); n/a unless a sample lies above the rank (p99 needs 101 samples).
* repeat spread: (highest - lowest) / lowest of the timing passes' frame p50s, flagged above 15%.
* gc_collections: Python garbage collections (all generations) during each measured frame.
* process memory: Windows GetProcessMemoryInfo (working set = RSS, peak working set for the process so far, private).
* VRAM: GL_NVX_gpu_memory_info (device-wide, all processes) or GL_ATI_meminfo (free pools), else "not measurable".
  Reported as the change over each pass (start to end) and as the device-wide absolute.
* moving: the tool sets the sprites' positions before each frame's timed region starts; movement, physics and
  behaviour cost is not included, only the update and draw cost of sprites that moved.
* gameplay performance: not measured. frame_ms serializes CPU and GPU with no vsync; gpu_ms is a span that includes
  GPU idle and follows the GPU's clock state. In the running game CPU and GPU overlap, vsync is on and game logic runs.
"""

from __future__ import annotations

import argparse
import gc
import json
import math
import os
import random
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

REPO = Path(__file__).resolve().parents[1]

DT = 1 / 60
SETTLE_UPDATES = 60
TILE = 32
MAP_TILES = (80, 45)  # 2560 x 1440 px
VIEW = (1280, 720)
CENTRE = (MAP_TILES[0] * TILE / 2, MAP_TILES[1] * TILE / 2)
FRAME = (32, 48)  # the starter sheets: 4 x 4 frames of 32 x 48, one row per direction
SHEETS = ("assets/sprites/starter_hero.png", "assets/sprites/starter_villager.png", "assets/sprites/hd2d_hero.png",
          "assets/sprites/hd2d_villager.png", "assets/sprites/hd2d_merchant.png")  # Mesh's own (assets/NOTICE.md)
GRASS = "assets/hd2d_starter/textures/grass.png"
SCENES = "packs/core_regions/scenes"
HD2D_CAMERA = {"pitch": 32, "fov": 30, "distance": 40, "follow": "player"}  # about the 2D view's 40 m across
ROOMS = ("2d", "hd2d")
MODES = ("static", "moving", "animated")
COUNTS = (100, 250, 500, 1000, 2000)
OMEGA = 1.5  # rad/s: the moving workload's angular speed
# (not "query": arcade 3.3 counts a query's deletion again when its finalizer runs after an explicit delete(), so its
# freed count overshoots and live goes negative)
GL_KINDS = ("buffer", "vertex_array", "geometry", "texture", "framebuffer", "program")
NOT_DRAWS = ("glDrawBuffer", "glDrawBuffers")  # (glDraw* names that set state and draw nothing)
PERCENTILES = (50, 90, 95, 99)
SCHEMA_VERSION = 1  # raw/*.json and summary.json; bump when a field changes meaning
SPREAD_FLAG = 0.15  # a scenario whose timing passes' frame p50s differ by more than this (of the lowest) is flagged
TEXTURES = 20  # distinct textures (5 sheets x 4 rows); --textures uses fewer
FULL_FRAMES_UP_TO = 250  # entities: --frames measured up to this count, proportionally fewer above (frames_for)


# ---------------------------------------------------------------------- pure parts (tests/test_render_bench.py)
def summarize(values: list[float]) -> dict[str, Any]:
    """count, mean, min, p50/p90/p95/p99 (nearest rank, index int(n * q), as engine.perf.PerfStats picks them), max,
    stdev. A percentile is None (n/a) unless at least one sample lies above its rank: with too few samples it would
    only repeat the maximum (p99 needs 101 samples)."""
    data = sorted(float(v) for v in values)
    if not data:
        return {"count": 0}
    n = len(data)
    out: dict[str, Any] = {"count": n, "mean": round(sum(data) / n, 4), "min": round(data[0], 4)}
    for q in PERCENTILES:
        rank = int(n * q / 100)
        out[f"p{q}"] = round(data[rank], 4) if rank <= n - 2 else None
    out["max"] = round(data[-1], 4)
    out["stdev"] = round(statistics.pstdev(data), 4)
    return out


def layout(n: int, seed: int) -> list[dict[str, Any]]:
    """N entities: even ones inside the 2D camera's view (centred on the map), odd ones on the map outside it. Each
    draws the same number of random values, so a smaller count's layout is the start of a larger one's."""
    rng = random.Random(seed)
    w, h = MAP_TILES[0] * TILE, MAP_TILES[1] * TILE
    vx0, vy0 = CENTRE[0] - VIEW[0] / 2, CENTRE[1] - VIEW[1] / 2
    out = []
    for i in range(n):
        u, v, texture, phase, radius = rng.random(), rng.random(), rng.randrange(len(SHEETS) * 4), rng.random(), rng.random()
        if i % 2 == 0:
            x, y = vx0 + 24 + u * (VIEW[0] - 48), vy0 + 32 + v * (VIEW[1] - 64)
        else:  # outside the view: a band around it, unrolled from (u, v) without rejection
            band_w = w - VIEW[0]  # left + right strips
            if u < 0.5:
                x = 24 + (u * 2) * (band_w - 48)
                x = x if x < vx0 else x + VIEW[0]
                y = 32 + v * (h - 64)
            else:
                x = 24 + ((u - 0.5) * 2) * (w - 48)
                y = 32 + v * (h - VIEW[1] - 64)
                y = y if y < vy0 else y + VIEW[1]
        out.append({"x": round(x, 2), "y": round(y, 2), "texture": texture, "phase": round(phase * math.tau, 4),
                    "radius": round(8 + radius * 40, 2)})
    return out


def frames_for(count: int, frames: int, min_frames: int) -> int:
    """Measured frames per pass: ``frames`` up to FULL_FRAMES_UP_TO entities, scaled down in proportion above it (a
    2D room's frame costs about linearly more), never below ``min_frames`` (nor above ``frames``). Fixed by the
    arguments, so a scenario measures the same frames on every commit."""
    scaled = round(frames * min(1.0, FULL_FRAMES_UP_TO / max(1, count)))
    return min(frames, max(min_frames, scaled))


def moving_position(item: dict[str, Any], frame: int) -> tuple[float, float]:
    """Where a moving entity is at ``frame`` (fixed dt): a circle around its layout point."""
    angle = item["phase"] + OMEGA * frame * DT
    return item["x"] + item["radius"] * math.cos(angle), item["y"] + item["radius"] * math.sin(angle)


def aggregate(passes: list[dict[str, Any]], instrumented: dict[str, Any] | None) -> dict[str, Any]:
    """A scenario's figures: timings pooled over its timing passes (and per pass, for variance), counts from the
    instrumented pass."""
    pooled = {key: [v for p in passes for v in p["frames"].get(key, []) if v is not None]
              for key in ("update_ms", "draw_ms", "frame_ms", "gpu_ms", "gpu_tail_ms")}
    out: dict[str, Any] = {key: summarize(values) for key, values in pooled.items()}
    frame_mean = out["frame_ms"].get("mean")
    out["mean_fps"] = round(1000 / frame_mean, 2) if frame_mean else None
    out["per_pass"] = [{"frame_p50": summarize(p["frames"]["frame_ms"]).get("p50"),
                        "frame_mean": summarize(p["frames"]["frame_ms"]).get("mean"),
                        "load_ms": p["load_ms"], "gc_collections": sum(p["frames"].get("gc_collections", []))}
                       for p in passes]
    out["repeat_spread"] = repeat_spread([p["frame_p50"] for p in out["per_pass"]])
    created = [v for p in passes for v in p["frames"]["gl_created"]["buffer"]]
    out["buffers_created_per_frame"] = summarize(created)
    visible = [v for p in passes for v in p["frames"].get("visible", []) if v is not None]
    if instrumented is not None:
        frames = instrumented["frames"]
        out["draw_calls"] = summarize(frames["draw_calls"])
        visible = visible or [v for v in frames.get("visible", []) if v is not None]
        for key in ("engine_draw_calls", "hd2d_draw_calls", "hd2d_shadow_draws"):
            values = [v for v in frames.get(key, []) if v is not None]
            if values:
                out[key] = summarize(values)
    out["visible"] = summarize(visible)
    last = passes[-1] if passes else {}
    out["memory_end"] = last.get("memory_end")
    out["vram_end"] = last.get("vram_end")
    deltas = [p["vram_delta_mb"] for p in passes if p.get("vram_delta_mb") is not None]
    out["vram_delta_mb"] = summarize(deltas) if deltas else None
    return out


def repeat_spread(p50s: list[float | None]) -> dict[str, Any]:
    """How far the timing passes' frame p50s disagree: (highest - lowest) / lowest, flagged above SPREAD_FLAG."""
    values = [v for v in p50s if v is not None]
    if len(values) < 2 or min(values) <= 0:
        return {"spread": None, "flagged": False}
    spread = (max(values) - min(values)) / min(values)
    return {"spread": round(spread, 4), "flagged": spread > SPREAD_FLAG}


def file_hashes(root: Path, folders: tuple[str, ...]) -> dict[str, str]:
    """sha256 of every file under ``folders`` of ``root`` (relative POSIX paths, sorted)."""
    import hashlib

    return {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for folder in folders for path in sorted((root / folder).rglob("*")) if path.is_file()}


def methods() -> dict[str, str]:
    """How each metric is measured: the module docstring's list, by metric."""
    section = (__doc__ or "").split("How each metric is measured", 1)[1]
    bullets = (chunk.split(":", 1) for chunk in section.split("\n* ")[1:])
    return {name.strip(): " ".join(text.split()) for name, text in bullets}


def _spread(spread: dict[str, Any] | None) -> str:
    if not spread or spread.get("spread") is None:
        return "-"
    text = f"{spread['spread']:.0%}"
    return f"**{text}**" if spread.get("flagged") else text


def _fmt(value: Any, digits: int = 2) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def _textures_line(textures: Any) -> str:
    if textures == 1:
        return "1, shared by every entity (the 2D batcher's best case: every neighbour shares it)"
    worst = " (the 2D batcher's worst case)" if textures == TEXTURES else ""
    return f"{textures} distinct, mixed{worst}: the 2D batcher merges only neighbours sharing a texture"


def summary_markdown(meta: dict[str, Any], scenarios: list[dict[str, Any]]) -> str:
    """The summary table: one row per scenario."""
    gpu = meta.get("gpu_timing", {})
    lines = [f"# Render bench: {meta.get('commit', {}).get('sha', '?')[:12]}"
             f"{' (dirty)' if meta.get('commit', {}).get('dirty') else ''}", "",
             f"- Machine: {meta.get('machine', {}).get('cpu', '?')}; {meta.get('machine', {}).get('gpu', '?')}",
             f"- GL: {meta.get('machine', {}).get('gl_version_and_driver', '?')}",
             f"- Window {meta.get('window', {}).get('size')}, vsync {meta.get('window', {}).get('vsync')}; "
             f"frames: {meta.get('args', {}).get('warmup')} warm-up + measured (column frames) "
             f"x {meta.get('args', {}).get('repeats')} repeats; draw calls from {meta.get('args', {}).get('count_frames')} "
             f"instrumented frames",
             f"- GPU timing: {'measurable' if gpu.get('measurable') else 'not measurable: ' + str(gpu.get('reason'))}"
             f"{' (UNTRUSTED: ' + gpu['untrusted'] + ')' if gpu.get('untrusted') else ''}",
             f"- VRAM: {meta.get('vram_start', {}).get('source') or 'not measurable: ' + str(meta.get('vram_start', {}).get('reason'))}",
             f"- Textures: {_textures_line(meta.get('args', {}).get('textures'))}",
             "", "Reading the table (times in ms; every method is in summary.json \"methods\"):",
             "- frame = serialized frame time: update + draw + waiting for the GPU + ctx.gc(), one after another, CPU and "
             "GPU never overlapping, so mean FPS (1000 / mean frame) is pessimistic.",
             "- GPU span: the timer query around the draw, including the GPU idling while the CPU submits (an upper bound "
             "when CPU-bound) and moving with the GPU's clock state, which is not pinned; GPU tail: GPU work left after "
             "on_draw returned (a lower bound).",
             "- Not measured: actual gameplay performance (CPU and GPU overlap, vsync on, game logic and physics run).",
             "- visible: 2D, sprites past the engine's camera cull (its render_sprites_submitted); HD-2D, billboards with a "
             "corner on screen (the HD-2D renderer culls nothing and draws every sprite).",
             "- moving: the tool repositions the sprites before each frame's timed region (no physics, no behaviours): "
             "the update and render cost of moved sprites; movement and physics cost is not included.",
             f"- p-values are '-' (n/a) when too few samples lie above them; repeat spread = (highest - lowest) / lowest of "
             f"the repeats' frame p50s, **bold** above {SPREAD_FLAG:.0%}.",
             "- VRAM: device-wide used (every process) at the end, and its change over each pass (median).", "",
             "| room | mode | N | frames | visible | update p50 | update p95 | draw p50 | draw p95 | frame p50 | p90 | p95 | p99 | max "
             "| mean FPS | GPU span p50 | GPU span p95 | GPU tail p50 | draw calls | buffers/frame | frame p50 per repeat "
             "| repeat spread | RSS MB | peak RSS MB | VRAM used MB (device) | VRAM change MB (pass) |",
             "|" + "---|" * 26]
    for s in scenarios:
        a = s.get("aggregate") or {}
        u, d, f, g, tail = (a.get(k, {}) for k in ("update_ms", "draw_ms", "frame_ms", "gpu_ms", "gpu_tail_ms"))
        mem = a.get("memory_end") or {}
        lines.append("| " + " | ".join([
            s["room"], s["mode"], str(s["count"]), _fmt(s.get("frames_per_pass")), _fmt(a.get("visible", {}).get("p50")),
            _fmt(u.get("p50")), _fmt(u.get("p95")), _fmt(d.get("p50")), _fmt(d.get("p95")),
            _fmt(f.get("p50")), _fmt(f.get("p90")), _fmt(f.get("p95")), _fmt(f.get("p99")), _fmt(f.get("max")),
            _fmt(a.get("mean_fps"), 1), _fmt(g.get("p50")), _fmt(g.get("p95")), _fmt(tail.get("p50")),
            _fmt(a.get("draw_calls", {}).get("p50")), _fmt(a.get("buffers_created_per_frame", {}).get("mean")),
            ", ".join(_fmt(p["frame_p50"]) for p in a.get("per_pass", [])), _spread(a.get("repeat_spread")),
            _fmt(mem.get("rss_mb"), 1), _fmt(mem.get("peak_rss_mb"), 1), _fmt((a.get("vram_end") or {}).get("used_mb"), 1),
            _fmt((a.get("vram_delta_mb") or {}).get("p50"), 1)]) + " |")
    flagged = [f"{s['room']}/{s['mode']}/{s['count']}" for s in scenarios
               if ((s.get("aggregate") or {}).get("repeat_spread") or {}).get("flagged")]
    if flagged:
        lines += ["", f"**Repeats disagree by more than {SPREAD_FLAG:.0%}:** {', '.join(flagged)}"]
    if meta.get("aborted"):
        lines += ["", f"**Run stopped early:** {meta['aborted']}"]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------- the machine
def free_ram_bytes() -> tuple[int, int]:
    """(available, total) physical memory in bytes."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class MemoryStatus(ctypes.Structure):
            _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                        *((name, ctypes.c_ulonglong) for name in ("ullTotalPhys", "ullAvailPhys", "ullTotalPageFile",
                                                                   "ullAvailPageFile", "ullTotalVirtual", "ullAvailVirtual",
                                                                   "ullAvailExtendedVirtual"))]

        status = MemoryStatus()
        status.dwLength = ctypes.sizeof(MemoryStatus)
        if not ctypes.WinDLL("kernel32").GlobalMemoryStatusEx(ctypes.byref(status)):
            raise OSError("GlobalMemoryStatusEx failed")
        return int(status.ullAvailPhys), int(status.ullTotalPhys)
    page = os.sysconf("SC_PAGE_SIZE")
    return os.sysconf("SC_AVPHYS_PAGES") * page, os.sysconf("SC_PHYS_PAGES") * page


def process_memory() -> dict[str, Any]:
    """This process's working set (RSS), its peak so far, and its private bytes (MB; Windows)."""
    if sys.platform != "win32":
        return {"measurable": False, "reason": "GetProcessMemoryInfo is Windows-only"}
    import ctypes
    from ctypes import wintypes

    class _Counters(ctypes.Structure):  # PROCESS_MEMORY_COUNTERS_EX
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                    *((name, ctypes.c_size_t) for name in (
                        "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
                        "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage",
                        "PrivateUsage"))]

    counters = _Counters()
    counters.cb = ctypes.sizeof(counters)
    kernel32, psapi = ctypes.WinDLL("kernel32"), ctypes.WinDLL("psapi")
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Counters), wintypes.DWORD]
    if not psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
        return {"measurable": False, "reason": "GetProcessMemoryInfo failed"}
    return {"rss_mb": round(counters.WorkingSetSize / 2**20, 1), "peak_rss_mb": round(counters.PeakWorkingSetSize / 2**20, 1),
            "private_mb": round(counters.PrivateUsage / 2**20, 1)}


def vram() -> dict[str, Any]:
    """GPU memory, as far as the driver says (kB)."""
    from pyglet.gl import GLint, gl_info, glGetIntegerv

    def get(enum: int, n: int = 1) -> list[int]:
        values = (GLint * n)()
        glGetIntegerv(enum, values)
        return [int(v) for v in values]

    if gl_info.have_extension("GL_NVX_gpu_memory_info"):
        dedicated, total, current, evictions, evicted = (get(e)[0] for e in (0x9047, 0x9048, 0x9049, 0x904A, 0x904B))
        return {"measurable": True, "source": "GL_NVX_gpu_memory_info (device-wide, every process)", "dedicated_kb": dedicated,
                "total_available_kb": total, "current_available_kb": current, "used_mb": round((total - current) / 1024, 1),
                "eviction_count": evictions, "evicted_kb": evicted}
    if gl_info.have_extension("GL_ATI_meminfo"):
        texture, vbo = get(0x87FC, 4), get(0x87FB, 4)
        return {"measurable": True, "source": "GL_ATI_meminfo (free pools, device-wide)", "texture_free_kb": texture[0],
                "vbo_free_kb": vbo[0]}
    return {"measurable": False, "reason": "the driver exposes neither GL_NVX_gpu_memory_info nor GL_ATI_meminfo"}


def git_state() -> dict[str, Any]:
    def git(*args: str) -> str:
        return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True, check=True).stdout.strip()

    status = git("status", "--porcelain", "--untracked-files=no").splitlines()
    return {"sha": git("rev-parse", "HEAD"), "branch": git("rev-parse", "--abbrev-ref", "HEAD"), "dirty": bool(status),
            "dirty_files": status[:50]}


def metadata(window: Any, args: argparse.Namespace, gpu_timing: dict[str, Any], project: Path) -> dict[str, Any]:
    import platform

    import pyglet
    from hd2d_m1b_scene import machine  # CPU, GPU, GL strings with the driver, OS, Python, framebuffer

    import engine.optional_arcade as optional_arcade

    available, total = free_ram_bytes()
    return {
        "schema_version": SCHEMA_VERSION,
        "tool": "tooling/render_bench.py", "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "commit": git_state(),
        "machine": {**machine(window), "ram_total_gb": round(total / 2**30, 1), "ram_free_gb_at_start": round(available / 2**30, 1),
                    "platform_machine": platform.machine()},
        "versions": {"python": sys.version.split()[0], "arcade": getattr(optional_arcade.arcade, "__version__", None), "pyglet": pyglet.version},
        "window": {"size": list(window.get_size()), "framebuffer": list(window.get_framebuffer_size()),
                   "vsync": getattr(window, "vsync", None), "visible": False, "buffer_swaps": False},
        "renderer_settings": {k: getattr(window, k, None) for k in ("render_batching_enabled", "render_culling_enabled",
                                                                     "tilemap_batching_enabled", "tilemap_chunk_size")},
        "gpu_timing": gpu_timing, "vram_start": vram(),
        "args": {k: (list(v) if isinstance(v, tuple) else v) for k, v in vars(args).items() if k != "out"},
        "workload": {"map_px": [MAP_TILES[0] * TILE, MAP_TILES[1] * TILE], "camera_centre_px": list(CENTRE), "dt": DT,
                     "settle_updates": SETTLE_UPDATES, "sheets": list(SHEETS), "hd2d_camera": HD2D_CAMERA, "omega": OMEGA},
        "methods": methods(),
        "draw_entry_points": draw_entry_points(),
        "environment": {k: v for k, v in sorted(os.environ.items()) if k.startswith("MESH_")},
        "project_files_sha256": file_hashes(project, ("packs", "assets/sprites", "assets/hd2d_starter", "assets/tilesets")),
    }


# ---------------------------------------------------------------------- the disposable project
def _room_path(room: str, mode: str, count: int) -> str:
    return f"{SCENES}/bench_{room}_{mode}_{count}.json"


def make_project(project: Path, rooms: list[str], modes: list[str], counts: list[int], seed: int,
                 textures: int = TEXTURES) -> None:
    """A blank-template project with one generated room per scenario (Mesh's own bundled art only), its entities using
    the first ``textures`` of the 20 frames (or walk clips)."""
    import shutil

    from PIL import Image

    from engine import json_io
    from engine import project_ops as ops
    from engine.project_scaffold import create_project

    create_project(project, "Render bench", "blank")
    for rel in (*SHEETS, GRASS):
        (project / rel).parent.mkdir(parents=True, exist_ok=True)
        if not (project / rel).exists():
            shutil.copyfile(REPO / rel, project / rel)
    crops = []
    (project / "assets/sprites/bench").mkdir(parents=True, exist_ok=True)
    for s, sheet in enumerate(SHEETS):
        with Image.open(project / sheet) as image:
            for row in range(4):
                rel = f"assets/sprites/bench/sheet{s}_row{row}.png"
                image.crop((0, row * FRAME[1], FRAME[0], (row + 1) * FRAME[1])).save(project / rel)
                crops.append(rel)
    walkers = []
    for s, sheet in enumerate(SHEETS):
        for row in range(4):
            clip = ops.clip_spec(sheet, FRAME[0], FRAME[1], 4, row, 0, 4, 8, sheet_rows=4)
            entity = ops.set_animation({"entities": [{"id": "_", "sprite": sheet}]}, "_", {"walk": clip})["entities"][0]
            walkers.append({k: v for k, v in entity.items() if k != "id"})
    start = json.loads((project / SCENES / "start.json").read_text(encoding="utf-8"))
    player = next(e for e in start["entities"] if e.get("prefab_id") == "player")  # (the template's, as it places it)
    for room in rooms:
        for mode in modes:
            for count in counts:
                path = _room_path(room, mode, count)
                entities = [{**player, "x": CENTRE[0], "y": CENTRE[1]}]
                for i, item in enumerate(layout(count, seed)):
                    which = item["texture"] % textures
                    look = dict(walkers[which]) if mode == "animated" else {"sprite": crops[which]}
                    entities.append({"id": f"bench_{i}", "name": f"Bench {i}", **look, "x": item["x"], "y": item["y"]})
                scene: dict[str, Any] = {"name": f"Bench {room} {mode} {count}", "schema_version": 1, "version": 1,
                                         "entities": entities}
                scene, map_path, skeleton = ops.add_map(scene, path, width=MAP_TILES[0], height=MAP_TILES[1],
                                                        ground=ops.STARTER_GRASS)
                json_io.write_json_atomic(project / map_path, skeleton)
                settings = scene.setdefault("settings", {})
                settings.update({"world_width": MAP_TILES[0] * TILE, "world_height": MAP_TILES[1] * TILE})
                if room == "hd2d":
                    settings["hd2d"] = {"structures": [], "camera": dict(HD2D_CAMERA),
                                        "ground": {"texture": GRASS, "from": [0, 0],
                                                   "to": [MAP_TILES[0] * TILE, MAP_TILES[1] * TILE]}}
                json_io.write_json_atomic(project / path, scene)


# ---------------------------------------------------------------------- measuring
class DrawCounter:
    """Counts GL draw calls: every binding of the draw entry points (draw_entry_points) in the loaded pyglet and arcade
    modules (arcade calls ``pyglet.gl.<name>``; pyglet's graphics and image modules hold their own bindings) is
    replaced by a counting wrapper while installed. ``wrapped``: the bindings it replaced. Tool process only."""

    def __init__(self) -> None:
        self.count = 0
        self._saved: list[tuple[Any, str, Any]] = []
        self.wrapped: list[str] = []

    def install(self) -> None:
        import pyglet.gl

        originals = {name: getattr(pyglet.gl, name) for name in draw_entry_points()}
        for module_name, module in list(sys.modules.items()):
            if module is None or not module_name.startswith(("pyglet", "arcade")):
                continue
            namespace = vars(module)
            for name, original in originals.items():
                if namespace.get(name) is original:
                    self._saved.append((module, name, original))
                    setattr(module, name, self._wrap(original))
        self.wrapped = sorted(f"{module.__name__}.{name}" for module, name, _ in self._saved)

    def _wrap(self, original: Callable[..., Any]) -> Callable[..., Any]:
        def counted(*args: Any) -> Any:
            self.count += 1
            return original(*args)

        return counted

    def uninstall(self) -> None:
        for module, name, original in reversed(self._saved):
            setattr(module, name, original)
        self._saved.clear()


def draw_entry_points() -> list[str]:
    """Every GL draw entry point pyglet.gl exposes: its glDraw* and glMultiDraw* names (indirect, base-vertex, instanced,
    transform-feedback and mesh-task ones included), less the two that only set state (NOT_DRAWS)."""
    import pyglet.gl

    return draw_names(dir(pyglet.gl))


def draw_names(names: list[str]) -> list[str]:
    """The draw entry points among GL function names: glDraw* and glMultiDraw*, less NOT_DRAWS."""
    return sorted(name for name in names if name.startswith(("glDraw", "glMultiDraw")) and name not in NOT_DRAWS)


def _gl_stats(ctx: Any) -> dict[str, tuple[int, int]]:
    return {k: tuple(getattr(ctx.stats, k)) for k in GL_KINDS if hasattr(ctx.stats, k)}


def _hd2d_on_screen(hd: Any) -> int:
    """Billboards the HD-2D renderer drew last frame with a corner inside its view-projection's clip volume."""
    from engine.hd2d.placement import billboard_stretch
    from engine.hd2d.settings import PIXELS_PER_METRE
    from engine.physics_model import feet_y

    m = hd.last_vp
    right = hd.camera.right()
    stretch = billboard_stretch(hd.camera.pitch)
    seen = 0
    for sprite in hd._sprites():  # noqa: SLF001  # (exactly the sprites its draw() takes)
        half, h = abs(sprite.width) / PIXELS_PER_METRE / 2, abs(sprite.height) / PIXELS_PER_METRE * stretch
        x, y, z = sprite.center_x / PIXELS_PER_METRE, feet_y(sprite) / PIXELS_PER_METRE, hd.elevation_of(sprite) / PIXELS_PER_METRE
        for sx in (-1, 1):
            for top in (0.0, h):
                p = (x + sx * right[0] * half, y + sx * right[1] * half, z + top, 1.0)
                cx, cy, _, cw = (sum(m[r][c] * p[c] for c in range(4)) for r in range(4))
                if cw > 0 and -cw <= cx <= cw and -cw <= cy <= cw:
                    seen += 1
                    break
            else:
                continue
            break
    return seen


def run_pass(game: Any, room: str, mode: str, count: int, items: list[dict[str, Any]], *, warmup: int, frames: int,
             gpu: bool, instrumented: bool) -> dict[str, Any]:
    """Load the room fresh and measure ``frames`` frames after the settle updates and the warm-up."""
    window = game.window
    ctx = window.ctx
    t0 = time.perf_counter()
    game.load(_room_path(room, mode, count))
    load_ms = round((time.perf_counter() - t0) * 1000, 1)
    gc.collect()  # the load's garbage, collected now: not by a collection inside the measured frames
    hd = getattr(window, "hd2d_renderer", None)
    if (room == "hd2d") != (hd is not None):
        raise RuntimeError(f"{room} room loaded with hd2d_renderer={hd!r}")
    by_id = {(getattr(s, "mesh_entity_data", None) or {}).get("id"): s for s in window.scene_controller.all_sprites}
    missing = [i for i in range(count) if f"bench_{i}" not in by_id]
    if missing:
        raise RuntimeError(f"{len(missing)} of {count} bench entities have no sprite after loading")
    movers = [(by_id[f"bench_{i}"], item) for i, item in enumerate(items)] if mode == "moving" else []
    query = ctx.query(samples=False, time=True, primitives=False) if gpu else None
    counter = DrawCounter() if instrumented else None
    keys = ["update_ms", "draw_ms", "frame_ms", "gpu_ms", "gpu_tail_ms", "visible", "culled", "entities", "engine_draw_calls",
            "tile_draw_calls", "render_batches", "hd2d_draw_calls", "hd2d_shadow_draws", "draw_calls"]
    samples: dict[str, Any] = {k: [] for k in keys}
    samples["gc_collections"] = []
    samples["gl_created"] = {k: [] for k in GL_KINDS}
    samples["gl_freed"] = {k: [] for k in GL_KINDS}
    def place(frame: int) -> None:
        for sprite, item in movers:
            sprite.center_x, sprite.center_y = moving_position(item, frame)

    for frame_index in range(SETTLE_UPDATES):
        place(frame_index)
        window.dispatch_event("on_update", DT)
    frame_index = SETTLE_UPDATES
    vram_start = vram()
    try:
        for i in range(warmup + frames):
            record = i >= warmup
            if counter is not None and i == warmup:
                counter.install()  # (from here to the end of the pass: the wrappers' cost stays out of the warm-up)
            frame_index = _frame(window, query, counter, samples, hd, place, frame_index, record, instrumented)
    finally:
        if counter is not None:
            counter.uninstall()
    samples = {k: v for k, v in samples.items() if not (isinstance(v, list) and not any(x is not None for x in v))}
    vram_end = vram()
    out: dict[str, Any] = {"load_ms": load_ms, "frames": samples, "memory_end": process_memory(), "vram_start": vram_start,
                           "vram_end": vram_end,
                           "vram_delta_mb": (round(vram_end["used_mb"] - vram_start["used_mb"], 1)
                                             if "used_mb" in vram_end and "used_mb" in vram_start else None),
                           "gl_live_end": {k: v[0] - v[1] for k, v in _gl_stats(ctx).items()},
                           "scene_settings": dict(window.scene_controller.scene_settings or {})}
    sc = window.scene_controller
    out["shadow_settings_2d"] = {k: getattr(sc, f"_{k}", None) for k in ("shadows_enabled", "shadows_ao_enabled",
                                                                         "shadows_contact_enabled")}
    lighting = getattr(window, "lighting", None)
    out["lighting_2d"] = lighting.get_stats() if lighting is not None and hd is None else None
    if hd is not None:
        out["hd2d_stats"] = hd.stats()
    if counter is not None:
        out["draw_entry_points_wrapped"] = counter.wrapped
    # (no query.delete(): arcade 3.3's Query.delete() doesn't clear its GL name, and in context_gc mode the dropped Query
    # is queued and deleted again by the next ctx.gc(). The driver hands the freed name to the next pass's query, so that
    # second delete kills a live query: mid-draw once the engine runs ctx.gc() inside on_draw (#864). Dropping it is enough.)
    return out


def _frame(window: Any, query: Any, counter: DrawCounter | None, samples: dict[str, Any], hd: Any,
           place: Callable[[int], None], frame_index: int, record: bool, instrumented: bool) -> int:
    """One frame: placed, updated, drawn (timed by the query), finished and collected; samples kept if ``record``.
    Returns the next frame index."""
    ctx, perf = window.ctx, window.perf_stats
    place(frame_index)
    perf.counters.clear()  # (this frame's counters only: an HD-2D frame sets none of the 2D ones)
    before = _gl_stats(ctx)
    collections = sum(s["collections"] for s in gc.get_stats())
    start = time.perf_counter()
    window.dispatch_event("on_update", DT)
    if counter is not None:
        counter.count = 0
    if query is not None:
        with query:  # (its exit waits for the GPU's result)
            window.dispatch_event("on_draw")
            drawn = time.perf_counter()
    else:
        window.dispatch_event("on_draw")
        drawn = time.perf_counter()
    ctx.finish()
    finished = time.perf_counter()
    ctx.gc()
    frame_ms = (time.perf_counter() - start) * 1000
    if not record:
        return frame_index + 1
    after = _gl_stats(ctx)
    samples["gc_collections"].append(sum(s["collections"] for s in gc.get_stats()) - collections)
    c = perf.counters
    samples["update_ms"].append(round(perf.samples["update_ms"][-1], 4))
    samples["draw_ms"].append(round(perf.samples["draw_ms"][-1], 4))
    samples["frame_ms"].append(round(frame_ms, 4))
    samples["gpu_ms"].append(round(query.time_elapsed / 1e6, 4) if query is not None else None)
    samples["gpu_tail_ms"].append(round((finished - drawn) * 1000, 4))
    for k in GL_KINDS:
        if k in after:
            samples["gl_created"][k].append(after[k][0] - before[k][0])
            samples["gl_freed"][k].append(after[k][1] - before[k][1])
    if hd is None:
        entities, submitted = c.get("world.entities.count"), c.get("render_sprites_submitted")
        samples["entities"].append(entities)
        samples["visible"].append(submitted)  # (passed the engine's camera cull and went to the render queue)
        samples["culled"].append(entities - submitted if entities is not None and submitted is not None else None)
        samples["engine_draw_calls"].append(c.get("render.draw_calls"))
        samples["tile_draw_calls"].append(c.get("tile_draw_calls"))
        samples["render_batches"].append(c.get("render_batches_drawn"))
    elif instrumented:
        stats = hd.stats()
        samples["hd2d_draw_calls"].append(stats["draw_calls"])
        samples["hd2d_shadow_draws"].append(stats["shadow_draws"])
        samples["visible"].append(_hd2d_on_screen(hd))
        samples["entities"].append(len(hd._sprites()))  # noqa: SLF001
        samples["culled"].append(0)  # (the HD-2D renderer culls no sprites)
    if counter is not None:
        samples["draw_calls"].append(counter.count)
    return frame_index + 1


def _gpu_timing(window: Any) -> dict[str, Any]:
    """Can this context time a frame (GL_TIME_ELAPSED)? Tried once on a real frame."""
    ctx = window.ctx
    info = f"{ctx.info.VENDOR} {ctx.info.RENDERER}"
    if os.environ.get("MESH_LIGHTING_PROFILE"):
        return {"measurable": False, "reason": "MESH_LIGHTING_PROFILE is set: its own GL_TIME_ELAPSED query would nest"}
    if tuple(ctx.gl_version) < (3, 3):
        return {"measurable": False, "reason": f"GL {ctx.gl_version} has no core timer queries (needs 3.3)"}
    from pyglet.gl.lib import GLException

    try:
        query = ctx.query(samples=False, time=True, primitives=False)
        with query:
            window.dispatch_event("on_draw")
        elapsed = query.time_elapsed  # (dropped, not deleted: see run_pass)
    except (GLException, NotImplementedError) as exc:  # (the driver refused, or arcade's backend has no queries)
        return {"measurable": False, "reason": f"timer query failed: {type(exc).__name__}: {exc}"}
    if elapsed <= 0:
        return {"measurable": False, "reason": f"timer query returned {elapsed} ns for a drawn frame"}
    out: dict[str, Any] = {"measurable": True, "method": "arcade ctx.query(time=True): GL_TIME_ELAPSED around on_draw"}
    if "llvmpipe" in info.lower() or "software" in info.lower():
        out["untrusted"] = f"software renderer ({info}): timer queries are not GPU time"
    return out


def spin_up(window: Any, seconds: float) -> None:
    """Draw the first room, discarded, for ``seconds`` of wall time before anything is measured. Without it, the first
    scenario measured up to 2.5x slower than the same scenario run later; 8 s still left it 2.4x slower, 30 s brought it
    in line (RTX 4070, 2026-12-06; the cause, CPU/GPU clocks or driver warm-up, was not isolated). Its frames are never
    recorded, so its wall-clock length doesn't touch the workloads, which run on fixed dt."""
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        window.dispatch_event("on_update", DT)
        window.dispatch_event("on_draw")
        window.ctx.finish()
        window.ctx.gc()


def run(args: argparse.Namespace) -> int:
    out: Path = args.out
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} is not empty: pick a new folder (raw results are never overwritten)")
    (out / "raw").mkdir(parents=True, exist_ok=True)
    user = out / "user"
    overridden = {}
    for key, value in (("MESH_USER_DIR", user), ("MESH_PROJECTS_DIR", user / "projects"),
                       ("MESH_PROJECTS_PATH", user / "projects.json"), ("MESH_RUNTIME_SETTINGS_PATH", user / "user_settings.json"),
                       ("MESH_STUDIO_NO_AI_BRIDGE", "1")):
        if os.environ.get(key) not in (None, str(value)):
            overridden[key] = os.environ[key]
        os.environ[key] = str(value)  # always the run's own folder: never a person's settings or recent projects
    if os.environ.get("MESH_LIGHTING_PROFILE"):
        overridden["MESH_LIGHTING_PROFILE"] = os.environ.pop("MESH_LIGHTING_PROFILE")  # (its own timer query would nest)
    import pyglet

    pyglet.options["audio"] = ("silent",)  # never the sound card: before anything opens one
    sys.path.insert(0, str(REPO))
    sys.path.insert(1, str(REPO / "tooling"))
    from hd2d_demo import HiddenGame  # the hidden, never-activated GameWindow harness (no_activate, visible=False)

    floor = args.min_free_gb * 2**30
    available, _ = free_ram_bytes()
    if available < floor:
        raise SystemExit(f"only {available / 2**30:.1f} GB RAM free; the floor is {args.min_free_gb} GB")
    project = out / "project"
    make_project(project, args.rooms, args.modes, args.counts, args.seed, args.textures)
    game = HiddenGame(project, size=tuple(args.size))
    scenarios: list[dict[str, Any]] = []
    meta: dict[str, Any] = {}
    code = 0

    def write_summary() -> None:  # (after every scenario: a crash keeps what was measured)
        (out / "summary.json").write_text(json.dumps({"schema_version": SCHEMA_VERSION, "meta": meta, "scenarios": scenarios},
                                                     indent=1, default=str) + "\n", encoding="utf-8")
        (out / "summary.md").write_text(summary_markdown(meta, scenarios), encoding="utf-8")

    try:
        game.load(_room_path(args.rooms[0], args.modes[0], args.counts[0]))
        game.step(2)
        gpu_timing = _gpu_timing(game.window)
        meta = metadata(game.window, args, gpu_timing, project)  # before the spin-up, and written at once
        meta["environment_overridden"] = overridden
        write_summary()
        spin_up(game.window, args.spin_up)
        for room in args.rooms:
            for mode in args.modes:
                for count in args.counts:
                    available, _ = free_ram_bytes()
                    if available < floor:
                        meta["aborted"] = (f"free RAM {available / 2**30:.1f} GB < {args.min_free_gb} GB before "
                                           f"{room}/{mode}/{count}")
                        code = 3
                        break
                    items = layout(count, args.seed)
                    scenario: dict[str, Any] = {"room": room, "mode": mode, "count": count, "total_entities": count + 1,
                                                "room_file": _room_path(room, mode, count),
                                                "frames_per_pass": frames_for(count, args.frames, args.min_frames),
                                                "free_ram_gb_before": round(available / 2**30, 1)}
                    passes: list[dict[str, Any]] = []
                    print(f"[render_bench] {room} {mode} {count}", flush=True)
                    for k in range(args.repeats + 1):
                        instrumented = k == args.repeats
                        result = run_pass(game, room, mode, count, items, warmup=args.warmup,
                                          frames=args.count_frames if instrumented else scenario["frames_per_pass"],
                                          gpu=bool(gpu_timing["measurable"]), instrumented=instrumented)
                        name = f"{room}_{mode}_{count}_{'instrumented' if instrumented else f'r{k}'}.json"
                        raw = {"schema_version": SCHEMA_VERSION, "commit": meta["commit"], "seed": args.seed, "textures": args.textures,
                               "scenario": scenario, "pass": "instrumented" if instrumented else k,
                               "instrumented": instrumented, **result}
                        (out / "raw" / name).write_text(json.dumps(raw) + "\n", encoding="utf-8")
                        if instrumented:
                            scenario["aggregate"] = aggregate(passes, result)
                        else:
                            passes.append(result)
                    scenario["raw_files"] = sorted(p.name for p in (out / "raw").glob(f"{room}_{mode}_{count}_*.json"))
                    scenarios.append(scenario)
                    write_summary()
                if code:
                    break
            if code:
                break
    finally:
        game.close()
        meta["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        write_summary()
    return code


def _csv(kind: Callable[[str], Any], allowed: tuple[Any, ...] | None = None) -> Callable[[str], list[Any]]:
    def parse(text: str) -> list[Any]:
        values = [kind(v.strip()) for v in text.split(",") if v.strip()]
        bad = [v for v in values if allowed is not None and v not in allowed]
        if not values or bad:
            raise argparse.ArgumentTypeError(f"expected a comma-separated list{' of ' + ', '.join(map(str, allowed)) if allowed else ''}")
        return values

    return parse


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--out", type=Path, required=True, help="a new (or empty) folder for the project and results")
    parser.add_argument("--rooms", type=_csv(str, ROOMS), default=list(ROOMS))
    parser.add_argument("--modes", type=_csv(str, MODES), default=list(MODES), help="workloads: static, moving, animated")
    parser.add_argument("--counts", type=_csv(int), default=list(COUNTS))
    parser.add_argument("--warmup", type=int, default=10, help="drawn frames discarded before measuring")
    parser.add_argument("--frames", type=int, default=60, help=f"measured frames per repeat, up to {FULL_FRAMES_UP_TO} entities "
                        "(proportionally fewer above, never below --min-frames)")
    parser.add_argument("--min-frames", type=int, default=34, help="the fewest measured frames per repeat (34 x 3 repeats: "
                        "the 101 pooled samples a p99 needs)")
    parser.add_argument("--repeats", type=int, default=3, help="timing passes per scenario (each a fresh room load)")
    parser.add_argument("--count-frames", type=int, default=20, help="instrumented frames (draw calls, HD-2D on-screen)")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--textures", type=int, choices=range(1, TEXTURES + 1), default=TEXTURES, metavar="1-20",
                        help="distinct textures the entities use (20: mixed, the 2D batcher's worst case; 1: one texture)")
    parser.add_argument("--spin-up", type=float, default=30.0, help="seconds of discarded frames before the first scenario "
                        "(the first scenario ran slow without)")
    parser.add_argument("--size", type=int, nargs=2, default=list(VIEW), metavar=("W", "H"))
    parser.add_argument("--min-free-gb", type=float, default=8.0, help="stop before a scenario with less RAM free")
    args = parser.parse_args(argv)
    args.out = args.out.resolve()
    return args


if __name__ == "__main__":
    raise SystemExit(run(parse_args()))
