import argparse
import os
import shutil
from pathlib import Path

from engine import json_io
from engine.tooling import (
    build_demo_command,
    check,
    cli_snapshot_command,
    export_bundle,
    plan_schema_command,
    release_command,
)
from engine.tooling.export_bundle import ExportError
from engine.version_info import get_tool_version


def handle_dist(args: argparse.Namespace, cli_parser: argparse.ArgumentParser) -> int:
    """Build the distribution beside its output folder and swap it in only when every step passed (#749). An existing
    output is replaced only when empty or an earlier distribution exactly as built; a folder that is, or holds, the
    project, the home folder, a drive root or build-demo's ``dist/demo_content``, or lies inside that, is refused before
    anything is touched. ``cli_parser``: the CLI's own parser, which its snapshot (step 4) describes."""
    engine_version = get_tool_version()
    dist_dir = Path(os.path.abspath(args.out or Path("dist") / f"mesh_dist_{engine_version}"))  # (a link is refused)
    print(f"[Mesh][Dist] Building distribution v{engine_version} to {dist_dir}...")

    def build(stage: Path) -> int:
        if _build_dist(args, engine_version, stage, cli_parser) != 0:
            raise ExportError("the distribution was not built (see above)")
        export_bundle.seal_bundle(stage, "mesh dist")
        return 0

    demo = Path("dist/demo_content")  # (build-demo's own folder: it empties it, then dist moves it in)
    if export_bundle.build_into(dist_dir, build, tag="[Mesh][Dist]", created_by="mesh dist", protected=(Path.cwd(), demo),
                                sources=(demo,), legacy=("dist_manifest.json", "plan_schema.json")) is None:
        return 1
    print(f"\n[Mesh][Dist] Distribution complete: {dist_dir}")
    return 0


def _build_dist(args: argparse.Namespace, engine_version: str, dist_dir: Path,
                cli_parser: argparse.ArgumentParser) -> int:
    """Every dist step, written into ``dist_dir`` (the build folder); 0 when all passed."""

    # 1. Quality Gate (Full)
    print("\n[Mesh][Dist] Step 1/6: Quality Gate")
    if not check.run_check(full=True):
        print("[Mesh][Dist] Quality gate failed.")
        return 1

    # 2. Release Check
    print("\n[Mesh][Dist] Step 2/6: Release Check")
    # Construct args for release check
    release_args = argparse.Namespace(
        profile=args.profile,
        world_path=args.world,
        baseline="auto",
        max_unused_assets=None,
        max_unused_prefabs=None,
        max_unused_items=None,
        max_unused_quests=None,
        ignore=None,
        allow_packs=None,
        max_unused_delta=None,
        diff_from=None,
        emit_changelog=None,
        require_golden_replays=None
    )
    try:
        release_command.release_check_command(release_args)
    except SystemExit as e:
        if e.code != 0:
            print("[Mesh][Dist] Release check failed.")
            return 1

    # 3. Build Demo
    print("\n[Mesh][Dist] Step 3/6: Build Demo")
    build_args = argparse.Namespace(
        strict_audit=True,
        diff_from=None
    )
    if build_demo_command.handle_build_demo(build_args) != 0:
        print("[Mesh][Dist] Build demo failed.")
        return 1

    # Move demo content
    demo_src = Path("dist/demo_content")
    if demo_src.exists():
        # If dist_dir/demo_content exists, remove it first (though we cleaned dist_dir)
        shutil.move(str(demo_src), str(dist_dir / "demo_content"))

    # 4. CLI Snapshot
    print("\n[Mesh][Dist] Step 4/6: CLI Snapshot")
    cli_out = dist_dir / "cli_snapshot.json"
    cli_args = argparse.Namespace(
        out=str(cli_out),
        verify=False
    )
    try:
        cli_snapshot_command.cli_snapshot_command(cli_args, cli_parser)
    except SystemExit as e:
        if e.code != 0:
            print("[Mesh][Dist] CLI snapshot generation failed.")
            return 1

    # 5. Plan Schema
    print("\n[Mesh][Dist] Step 5/6: Plan Schema")
    schema_out = dist_dir / "plan_schema.json"
    schema_args = argparse.Namespace(
        out=str(schema_out),
        verify=False
    )
    try:
        plan_schema_command.plan_schema_command(schema_args)
    except SystemExit as e:
        if e.code != 0:
            print("[Mesh][Dist] Plan schema generation failed.")
            return 1

    # Copy content.lock.json
    if Path("content.lock.json").exists():
        shutil.copy("content.lock.json", dist_dir / "content.lock.json")

    # 6. Demo Notes
    if args.profile == "demo_v0_3":
        print("\n[Mesh][Dist] Step 6/6: Generating Demo Notes")
        notes = """# Mesh Engine Demo v0.3

## Controls
- **WASD**: Move
- **SPACE**: Attack / Interact
- **Q**: Quest Log
- **I**: Inventory
- **C**: Character Sheet

## Regions Included
- Ridge Outpost (Hub, Interior, Dungeon)
- Hollow Grove (Hub, Interior, Dungeon)
- Ashen (Hub, Interior, Dungeon)

## Quest Types
- Fetch (Ridge)
- Kill (Ridge, Ashen)
- Exploration (Hollow)

## Suggested Path
1. Talk to the Guide in Ridge Outpost.
2. Accept the supply quest from the Merchant.
3. Explore the Ridge Dungeon to find supplies.
4. Return to Merchant.
5. Travel to Hollow Grove via the World Map (if enabled) or Exits.
"""
        (dist_dir / "demo_notes.md").write_text(notes, encoding="utf-8")

    # Create Dist Manifest
    dist_manifest = {
        "engine_version": engine_version,
        "profile": args.profile,
        "world": args.world,
        "components": [
            "demo_content",
            "cli_snapshot.json",
            "plan_schema.json",
            "content.lock.json"
        ]
    }

    json_io.write_json_atomic(dist_dir / "dist_manifest.json", dist_manifest)
    return 0

def add_dist_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--profile", required=True, help="Release profile")
    parser.add_argument("--world", required=True, help="World file to build")
    parser.add_argument("--out", help="Output directory")

def add_dist_command(subparsers) -> None:
    parser = subparsers.add_parser("dist", help="Build a distribution release")
    add_dist_arguments(parser)
