import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

from engine.actions import validate_bound_actions
from engine.config import load_config
from engine.content_lock import build_lock, compute_content_fingerprint, read_lock
from engine.content_packs import validate_pack_dependencies
from engine.paths import get_content_index
from engine.tooling.preset_policy import build_preset_lint_stage_result
from engine.ui_contract import PERSISTENT_UI_ATTRS, missing_persistent_ui_attrs

from .validate_all import UnifiedValidator


def ui_theme_problems(config: object, root: Path) -> list[str]:
    """What config ``ui_theme`` names that the game won't find or can't use, as export refuses it: a font file or frame
    image absolute, outside the project folder ``root``, missing or unreadable, or a frame it doesn't define."""
    from engine.ui_theme import theme_file_problem, theme_files, unknown_frames  # noqa: PLC0415

    raw = getattr(config, "ui_theme", None)
    problems = []
    for what, path in theme_files(raw):
        full = Path(os.path.abspath(root / path))
        if path.startswith("/") or ":" in path:
            problem: str | None = "is an absolute path; a game names its files relative to its folder"
        elif not full.is_relative_to(os.path.abspath(root)):
            problem = "is outside the project folder"
        elif not full.is_file():
            problem = "is missing from the project"
        else:
            problem = theme_file_problem(full)
            problem = f"can't be used: {problem}" if problem else None
        if problem:
            problems.append(f"{what}: {path!r} {problem}")
    return problems + unknown_frames(raw)


def run_check(
    world_path: str | None = None,
    full: bool = False,
    replay_trace: Optional[str] = None,
    check_refs: bool = False,
    frozen: bool = False,
) -> bool:
    """Run daily-driver quality checks."""
    # 0. Preset Lint
    config = load_config()
    world_path = world_path or config.world_file or "worlds/main_world.json"  # (the project's own, as doctor takes it)
    lint_stage = build_preset_lint_stage_result(config)
    if not lint_stage["ok"]:
        print(json.dumps(lint_stage, sort_keys=True))
        sys.exit(2)

    def _fail() -> bool:
        print("[CHECK] Next:")
        print("  mesh preset lint")
        print(f"  mesh doctor --world {world_path}")
        print("  mesh explain --last")
        return False

    print("[Mesh][Check] Running quality gate...")

    # 0. Pack Validation
    print("[Mesh][Check] Validating content packs...")
    index = get_content_index(refresh=True)
    index.build()

    if full:
        print("[Mesh][Check] Running smoke tests...")
        res = subprocess.run([sys.executable, "-m", "mesh_cli", "cli-smoke"], capture_output=True, text=True)
        if res.returncode != 0:
            print("[Mesh][Check] Smoke tests failed!")
            print(res.stdout)
            print(res.stderr)
            return _fail()
        print("[Mesh][Check] Smoke tests passed.")

    dep_errors = validate_pack_dependencies(index.packs)
    if dep_errors:
        print("[Mesh][Check] Pack dependency errors:")
        for err in dep_errors:
            print(f"  [ERR] {err}")
        return _fail()

    if frozen:
        print("[Mesh][Check] Verifying content lock (frozen mode)...")
        existing_lock = read_lock(Path("content.lock.json")) if Path("content.lock.json").exists() else {}
        if not existing_lock:
            print("[Mesh][Check] ERROR: --frozen specified but no content.lock.json found.")
            return _fail()

        current_lock = build_lock()

        # Compare locks
        mismatch = False

        # 1. Compare pack list (order and versions)
        if len(existing_lock["packs"]) != len(current_lock["packs"]):
            print(f"[Mesh][Check] Lock mismatch: Pack count differs (Lock: {len(existing_lock['packs'])}, Current: {len(current_lock['packs'])})")
            mismatch = True
        else:
            for i, (p_lock, p_curr) in enumerate(zip(existing_lock["packs"], current_lock["packs"])):
                if p_lock != p_curr:
                    print(f"[Mesh][Check] Lock mismatch at index {i}:")
                    print(f"  Lock:    {p_lock}")
                    print(f"  Current: {p_curr}")
                    mismatch = True

        # 2. Compare overrides
        # We only care if the lock has overrides that current doesn't, or vice versa, or if they point to different things.
        # The lock stores overrides as a dict.
        if existing_lock.get("overrides") != current_lock.get("overrides"):
             print("[Mesh][Check] Lock mismatch: Overrides differ.")
             mismatch = True

        # 3. The rest of the lock (content files such as items.json, and more), as `mesh doctor` compares: the whole
        # lock, but for the version of Mesh that wrote it (that alone is no change to the content)
        if not mismatch:
            existing_lock.pop("engine_version", None)
            current_lock.pop("engine_version", None)
            if compute_content_fingerprint(existing_lock) != compute_content_fingerprint(current_lock):
                print("[Mesh][Check] Lock mismatch: The lock differs from the current content (as `mesh doctor` compares).")
                mismatch = True

        if mismatch:
            print("[Mesh][Check] Frozen check FAILED. The content environment does not match content.lock.json.")
            print("  Run 'mesh lock-packs' to update the lockfile if these changes are intentional.")
            return _fail()
        else:
            print("[Mesh][Check] Content lock verified.")

    # 1. Wiring checks (bindings + persistent UI contract)
    print("[Mesh][Check] Wiring checks...")
    cfg = load_config("config.json")
    bindings = getattr(cfg, "input_bindings", None) or {}
    unknown_actions, missing_actions = validate_bound_actions(bindings)
    missing_ui, has_ui_duplicates = missing_persistent_ui_attrs(PERSISTENT_UI_ATTRS)
    if unknown_actions or missing_actions or missing_ui or has_ui_duplicates:
        print("[Mesh][Check] Wiring FAILED")
        if unknown_actions:
            print(f"[Mesh][Check] ERROR: Unknown bound action(s): {', '.join(unknown_actions)}")
        if missing_actions:
            print(f"[Mesh][Check] ERROR: Unbound required action(s): {', '.join(missing_actions)}")
        if missing_ui:
            print(f"[Mesh][Check] ERROR: Missing persistent UI key(s): {', '.join(missing_ui)}")
        if has_ui_duplicates:
            print("[Mesh][Check] ERROR: Persistent UI keys contain duplicates")
        print("  Fix: update config.json input_bindings and/or engine/ui.py PERSISTENT_UI_ATTRS.")
        return _fail()
    print("[Mesh][Check] Wiring ok.")

    # The UI theme's files (config ui_theme: fonts, frame images), as an export checks them
    theme_problems = ui_theme_problems(cfg, Path(getattr(cfg, "_config_base_dir", None) or "."))
    if theme_problems:
        print("[Mesh][Check] UI theme FAILED")
        for problem in theme_problems:
            print(f"[Mesh][Check] ERROR: {problem}")
        return _fail()

    # 1. Validation
    print(f"[Mesh][Check] Validating world: {world_path}")
    path = Path(world_path)
    if not path.exists():
        print(f"[Mesh][Check] ERROR: World file not found: {world_path}")
        return _fail()

    validator = UnifiedValidator(
        Path("."),
        strict_compact=True,
        check_reachability=True,
        check_orphans=True,
        check_refs=check_refs
    )

    # We need to load the world data first
    try:
        with path.open("r", encoding="utf-8") as f:
            world_data = json.load(f)
    except Exception as e:
        print(f"[Mesh][Check] ERROR: Failed to parse world file: {e}")
        return _fail()

    if not validator.validate_world(path, world_data):
        print("[Mesh][Check] Validation FAILED")
        validator.print_report()
        return _fail()

    # Also check orphans explicitly if validate_world didn't cover all files on disk
    # validate_world calls check_orphans if configured, so we are good.

    if validator.print_report() != 0:
        return _fail()

    # 2. Trace Replay (Optional)
    if replay_trace:
        print(f"[Mesh][Check] Replaying trace: {replay_trace}")
        # We invoke the trace command logic directly or via subprocess
        # Using subprocess to ensure clean state
        cmd = [sys.executable, "-m", "mesh_cli", "trace", "--replay", replay_trace, "--headless"]
        # If there is an assertions file next to the trace, use it?
        # Convention: trace.jsonl -> trace.assertions.json
        trace_path = Path(replay_trace)
        assertions_path = trace_path.with_suffix(".assertions.json")
        if assertions_path.exists():
            print(f"[Mesh][Check] Found assertions: {assertions_path}")
            cmd.extend(["--assert-file", str(assertions_path)])

        try:
            result = subprocess.run(cmd, capture_output=False)
            if result.returncode != 0:
                print("[Mesh][Check] Trace replay FAILED")
                return _fail()
        except Exception as e:
            print(f"[Mesh][Check] ERROR running trace replay: {e}")
            return _fail()

    # 3. Smoke Tests
    print("[Mesh][Check] Running smoke tests...")
    # These are engine-repo tests; a game project (mesh new) has none to run.
    test_files = [
        f for f in ("tests/test_vertical_slice_smoke.py", "tests/test_world_vertical_slice.py") if Path(f).exists()
    ]

    if full:
        # Verify docs
        print("[Mesh][Check] Verifying documentation...")
        docs_cmd = [sys.executable, "-m", "mesh_cli", "docs", "--verify"]
        try:
            res = subprocess.run(docs_cmd, capture_output=True, text=True)
            if res.returncode != 0:
                print("[Mesh][Check] Docs verification FAILED:")
                print(res.stdout)
                print(res.stderr)
                return _fail()
            else:
                print("[Mesh][Check] Docs verified.")
        except Exception as e:
            print(f"[Mesh][Check] ERROR running docs verification: {e}")
            return _fail()

        # Run all tests
        cmd = [sys.executable, "-m", "pytest", "tests"]
    else:
        cmd = [sys.executable, "-m", "pytest"] + test_files

    if not full and not test_files:
        print("[Mesh][Check] No smoke tests in this project; skipping.")
    else:
        try:
            result = subprocess.run(cmd, capture_output=False)
            if result.returncode != 0:
                print("[Mesh][Check] Smoke tests FAILED")
                return _fail()
        except Exception as e:
            print(f"[Mesh][Check] ERROR running tests: {e}")
            return _fail()

    print("[Mesh][Check] PASSED")

    if full:
        print("[Mesh][Check] Running full gate checks...")

        # Linting
        print("[Mesh][Check] Running ruff...")
        if subprocess.run(["ruff", "check", "."], capture_output=False).returncode != 0:
            print("[Mesh][Check] Linting failed.")
            return _fail()

        print("[Mesh][Check] Running mypy...")
        if subprocess.run(["mypy", "."], capture_output=False).returncode != 0:
            print("[Mesh][Check] Type checking failed.")
            return _fail()

        # Docs verification
        print("[Mesh][Check] Verifying docs...")
        if subprocess.run([sys.executable, "-m", "mesh_cli", "docs", "--verify"], capture_output=False).returncode != 0:
            print("[Mesh][Check] Docs verification failed.")
            return _fail()

        # Snapshot verification
        print("[Mesh][Check] Verifying CLI snapshot...")
        if subprocess.run(
            [
                sys.executable,
                "-m",
                "mesh_cli",
                "cli-snapshot",
                "--out",
                "docs/generated/cli_snapshot.json",
                "--verify",
            ],
            capture_output=False,
        ).returncode != 0:
            print("[Mesh][Check] CLI snapshot verification failed.")
            return _fail()

        print("[Mesh][Check] Verifying Plan schema...")
        if subprocess.run(
            [
                sys.executable,
                "-m",
                "mesh_cli",
                "plan",
                "schema",
                "--out",
                "docs/generated/plan_schema.json",
                "--verify",
            ],
            capture_output=False,
        ).returncode != 0:
            print("[Mesh][Check] Plan schema verification failed.")
            return _fail()

    return True

def add_check_arguments(parser: "argparse.ArgumentParser") -> None:
    parser.add_argument("--world", default=None, help="World file to validate (default: the one config.json names)")
    parser.add_argument("--full", action="store_true",
                        help="Run Mesh's own full gate (its tests, ruff, mypy, generated docs): for Mesh's own repository, not a game's folder")
    parser.add_argument("--replay-trace", help="Optional trace file to replay")
    parser.add_argument("--frozen", action="store_true", help="Fail if content packs do not match content.lock.json")

def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Mesh Quality Gate")
    add_check_arguments(parser)
    args = parser.parse_args(argv)

    return 0 if run_check(args.world, args.full, args.replay_trace, frozen=args.frozen) else 1

if __name__ == "__main__":
    sys.exit(main())
