"""One writing surface, run for real in its own process by ``tests/test_ownership_matrix.py`` (TD3-T1b, #917).

``python tests/ownership_surface_probe.py [--held] <surface> <layout_root> <start>...`` calls the surface's real entry (the one the
CLI, MCP or Studio calls) from each ``start`` folder, in turn, and prints one JSON line per start::

    {"start": ..., "refused": bool, "locks": [the folders whose ``.mesh/owner.lock`` it made]}

Nothing is mocked: the lock is the real operating-system lock. ``locks`` are the lock files the call left behind (they are
never deleted by the engine), which is how the test learns which folder's lock the surface took; the probe removes them
after each start, so the next one is told apart (never with ``--held``: see ``main``). The ``holder`` mode instead
holds the given folders' locks, as Studio does, until its stdin closes.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import types
from collections.abc import Callable, Iterator
from pathlib import Path
from unittest.mock import patch

LOCK = Path(".mesh") / "owner.lock"


def _refused_text(text: str) -> bool:
    return "nothing was changed" in text.lower() or "wrote nothing" in text.lower()


def guard(start: Path, layout: Path) -> bool:
    from mesh_cli import write_guard  # noqa: PLC0415
    from mesh_cli.legacy.dispatch import build_parser  # noqa: PLC0415

    args = build_parser().parse_args(["place-npc", "guard", "--into", str(start / "scenes" / "room.json")])
    with contextlib.redirect_stdout(io.StringIO()):
        proceed, held = write_guard.own_for_write(args)
    for owner in held:
        owner.release()
    return not proceed


def mcp(start: Path, layout: Path) -> bool:
    from engine.mcp_server import tools  # noqa: PLC0415

    held, failure = tools._own_for_files(str(start), "probe")
    if held is not None and hasattr(held, "release"):  # (in no project: no lock, a null context)
        held.release()
    return held is None and failure is not None


def apply_plan(start: Path, layout: Path) -> bool:
    from mesh_cli import ai  # noqa: PLC0415

    os.chdir(start)
    with contextlib.redirect_stdout(io.StringIO()):
        held = ai._own_project("apply-plan")
    if held is not None and hasattr(held, "release"):
        held.release()
    return held is None


def ai_job(start: Path, layout: Path) -> bool:
    from engine.console_runtime.handlers_ai import handle_ai_job  # noqa: PLC0415

    os.chdir(start)
    job = start / "job.json"
    job.write_text(json.dumps({"operations": []}), encoding="utf-8")
    said: list[str] = []
    controller = types.SimpleNamespace(
        log=said.append, window=types.SimpleNamespace(studio=None, project_ownership=None, editor_controller=None))
    handle_ai_job(controller, [str(job)])
    job.unlink()
    return any(_refused_text(line) for line in said)


def author_apply(start: Path, layout: Path) -> bool:
    from engine import authoring_session  # noqa: PLC0415

    result = authoring_session.apply(start, [{"op": "probe"}])
    return result.get("reason") in {"project_busy", "studio_open", "other_editor_open", "ownership_unknown",
                                  "studio_session_uncertain"}


def author_recover(start: Path, layout: Path) -> bool:
    from engine import authoring_session  # noqa: PLC0415

    return authoring_session.recover(start).get("reason") in {"project_open", "ownership_unknown"}


def saves_import(start: Path, layout: Path) -> bool:
    from mesh_cli import saves  # noqa: PLC0415

    source = layout / "incoming_saves"
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        saves.import_saves(source, start)
    return _refused_text(out.getvalue())


def doctor_fix(start: Path, layout: Path) -> bool:
    from engine import project_ownership  # noqa: PLC0415
    from engine.tooling import health_defaults  # noqa: PLC0415

    try:
        health_defaults.fix(start / "worlds" / "main_world.json")
    except (project_ownership.OwnedElsewhere, project_ownership.OwnershipUnavailable):
        return True
    return False


def live_bridge(start: Path, layout: Path) -> bool:
    from engine import project_ownership  # noqa: PLC0415
    from engine.live_session_bridge import EditorLiveSessionBridge  # noqa: PLC0415

    bridge = EditorLiveSessionBridge(types.SimpleNamespace(host_kind=project_ownership.STUDIO), start)
    try:
        bridge.start(write_discovery=False)
    except project_ownership.OwnedElsewhere:
        return True
    bridge.stop()
    return False


def studio_open(start: Path, layout: Path) -> bool:
    """``open_studio`` (the direct call): its hold, whatever the window then does with it."""
    from engine import project_ownership, studio  # noqa: PLC0415

    window = types.SimpleNamespace(project_ownership=None, studio=None)
    try:
        studio.open_studio(window, start, None)
    except project_ownership.OwnedElsewhere:
        return True
    except Exception:  # noqa: BLE001  # REASON: a stub window can't finish opening; its hold was taken (and let go) first
        return False
    return False


def _guard_here(*argv: str) -> Callable[[Path, Path], bool]:
    """A CLI writer that finds its destination in the current folder, run from ``start`` through the write guard (#917
    T1c): ``own_for_write`` is what ``dispatch`` asks before any handler runs."""
    def surface(start: Path, layout: Path) -> bool:
        from mesh_cli import write_guard  # noqa: PLC0415
        from mesh_cli.legacy.dispatch import build_parser  # noqa: PLC0415

        os.chdir(start)
        args = build_parser().parse_args(list(argv))
        with contextlib.redirect_stdout(io.StringIO()):
            proceed, held = write_guard.own_for_write(args)
        for owner in held:
            owner.release()
        return not proceed
    return surface


def scaffold_objective(start: Path, layout: Path) -> bool:
    room = str(start / "scenes" / "room.json")
    argv = ["demo", "scaffold-objective", "--start-scene", room, "--speaker-id", "s", "--choice-id", "c", "--choice-text", "t",
            "--interior-scene", room, "--interior-x", "0", "--interior-y", "0", "--interior-radius", "1",
            "--cellar-scene", room, "--cellar-x", "0", "--cellar-y", "0", "--cellar-radius", "1",
            "--flag-started", "a", "--flag-mid", "b", "--flag-done", "d"]
    return _guard_here(*argv)(start, layout)


def _console(window: types.SimpleNamespace) -> tuple[types.SimpleNamespace, list[str]]:
    said: list[str] = []
    return types.SimpleNamespace(log=said.append, window=window), said


def console_scene_save(start: Path, layout: Path) -> bool:
    from engine.console_runtime.handlers_scene import handle_save_scene  # noqa: PLC0415

    os.chdir(start)
    window = types.SimpleNamespace(project_ownership=None, scene_controller=types.SimpleNamespace(current_scene_path=None),
                                   build_scene_snapshot=lambda compact=False: {"name": "probe", "entities": []})
    controller, said = _console(window)
    handle_save_scene(controller, [str(start / "scenes" / "room.json")])
    return any(_refused_text(line) for line in said)


@contextlib.contextmanager
def _existing_config(start: Path) -> Iterator[None]:
    """``saved_config.json`` exists while the console writer runs (a config.json is only written when it exists: TD3-T2a-2,
    carried (b)), and is taken away again if the writer left it as it was (a refused one), so a refusal still leaves the
    layout byte-identical."""
    path = start / "saved_config.json"
    path.write_text("{}", encoding="utf-8")
    try:
        yield
    finally:
        if path.is_file() and path.read_text(encoding="utf-8") == "{}":
            path.unlink()


def console_saveconfig(start: Path, layout: Path) -> bool:
    from engine.config import EngineConfig  # noqa: PLC0415
    from engine.console_runtime.handlers_config import handle_saveconfig  # noqa: PLC0415

    os.chdir(start)
    window = types.SimpleNamespace(project_ownership=None, engine_config=EngineConfig(),
                                   config_path=str(start / "saved_config.json"))
    controller, said = _console(window)
    with _existing_config(start), contextlib.redirect_stdout(io.StringIO()):
        handle_saveconfig(controller, [])
    return any(_refused_text(line) for line in said)


def console_bind(start: Path, layout: Path) -> bool:
    """``unbind <action>``, which saves the bindings to the config the game was loaded from."""
    from engine.config import EngineConfig  # noqa: PLC0415
    from engine.console_runtime.handlers_config import handle_unbind  # noqa: PLC0415
    from engine.input import InputManager  # noqa: PLC0415

    os.chdir(start)
    manager = InputManager()
    manager.bind("interact", 65)
    config = EngineConfig()
    setattr(config, "_config_path", str(start / "saved_config.json"))
    controller, said = _console(types.SimpleNamespace(project_ownership=None, engine_config=config, input=manager,
                                                      input_controller=None))
    with _existing_config(start), contextlib.redirect_stdout(io.StringIO()):
        handle_unbind(controller, ["interact"])
    return any(_refused_text(line) for line in said)


def entity_persist(start: Path, layout: Path) -> bool:
    from engine.tooling_runtime.entity_persist import persist_scene_payload  # noqa: PLC0415

    result = persist_scene_payload(str(start / "scenes" / "room.json"), {"name": "probe", "entities": []})
    return any(_refused_text(e) for e in result.errors)


def capture_persist(start: Path, layout: Path) -> bool:
    from engine.tooling_runtime.capture_persist import persist_capture_payload  # noqa: PLC0415

    with patch.dict(os.environ, {"MESH_CAPTURE_OUT_DIR": str(start)}):
        result = persist_capture_payload("brush", {"id": "probe", "w": 1, "h": 1, "tiles": [[1]]})
    return any(_refused_text(e) for e in result.errors)


SURFACES: dict[str, Callable[[Path, Path], bool]] = {f.__name__: f for f in (guard, mcp, apply_plan, ai_job, author_apply, author_recover, saves_import,
                                    doctor_fix, live_bridge, studio_open, scaffold_objective, console_scene_save,
                                    console_saveconfig, console_bind, entity_persist, capture_persist)}
SURFACES["dist"] = _guard_here("dist", "--profile", "p", "--world", "worlds/main_world.json")
SURFACES["doctor_assets_fix"] = _guard_here("doctor-assets", "--fix")
SURFACES["index"] = _guard_here("index")


def _holder(layout: Path, roots: list[str]) -> None:
    from engine import project_ownership  # noqa: PLC0415

    held = [project_ownership.acquire(layout / root, project_ownership.STUDIO) for root in roots]
    print("held", flush=True)
    sys.stdin.read()
    for owner in held:
        owner.release()


def main(argv: list[str]) -> int:
    """``--held`` (first argument): another process holds locks, so no lock file is ever deleted here (on POSIX that would
    give the next ``acquire`` a new file the holder's ``flock`` doesn't cover, and nothing would be refused); ``locks`` is
    then not reported. Without it nothing holds anything, and each start's lock files are removed so the next is told apart."""
    held_mode = argv[0] == "--held"
    if held_mode:
        argv = argv[1:]
    surface, layout = argv[0], Path(argv[1])
    if surface == "holder":
        _holder(layout, argv[2:])
        return 0
    for rel in argv[2:]:
        start = layout / rel
        if not held_mode:
            for stale in layout.rglob("owner.lock"):
                stale.unlink()
        try:
            refused = SURFACES[surface](start, layout)
        except Exception as exc:  # noqa: BLE001  # REASON: a surface that fails is reported to the test, which names it
            print(json.dumps({"start": rel, "error": f"{type(exc).__name__}: {exc}"}), flush=True)
            continue
        locks = [] if held_mode else sorted(
            p.parent.parent.relative_to(layout).as_posix() or "." for p in layout.rglob("owner.lock"))
        print(json.dumps({"start": rel, "refused": refused, "locks": locks}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
