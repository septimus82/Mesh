import argparse
import json
import os
import sys
from typing import Callable

from engine.config import load_config
from engine.tooling import build_demo_command, release_command
from engine.tooling.preset_policy import build_preset_lint_stage_result as build_preset_lint_stage_result
from engine.tooling.preset_policy import get_preset_policy_snapshot as get_preset_policy_snapshot
from engine.tooling.preset_policy import validate_preset_env as validate_preset_env
from engine.tooling.preset_policy import validate_preset_python_step
from engine.tooling.preset_policy import validate_presets as validate_presets

# Preset linting lives in preset_policy (TD3-T3f A-10). The names above stay importable from here as the same
# objects, and this module's commands look build_preset_lint_stage_result up here, so patches of it still apply.
# Private alias for backward compatibility if needed, but prefer using the imported one
_validate_python_step = validate_preset_python_step

# The CLI's entry point (``mesh_cli.main.main``): the CLI passes it in, so engine.tooling never imports the CLI.
CliMain = Callable[[list[str]], int]


def run_preset_command(args: argparse.Namespace, run_cli: CliMain | None = None) -> None:
    """Run a command preset defined in config; ``run_cli`` runs its mesh-command (``cmd``) steps.
    Whatever fails ends it with an exit code that isn't 0."""
    preset_name = args.name
    config = load_config()

    lint_stage = build_preset_lint_stage_result(config)
    if not lint_stage["ok"]:
        print(json.dumps(lint_stage, sort_keys=True))
        sys.exit(2)

    presets = getattr(config, "presets", {})
    if preset_name not in presets:
        print(f"[Mesh][Preset] ERROR: Preset '{preset_name}' not found in config.")
        print("Available presets:", ", ".join(presets.keys()))
        sys.exit(1)

    preset = presets[preset_name]

    description = ""
    notes = ""
    steps = None

    if isinstance(preset, list):
        steps = preset
    elif isinstance(preset, dict):
        description = preset.get("description", "")
        notes = preset.get("notes", "")
        steps = preset.get("steps")

    # Prepare environment variables
    env_vars = {}
    if isinstance(preset, dict):
        env_vars = preset.get("env", {}).copy()

    # Always set preset metadata
    env_vars["MESH_ACTIVE_PRESET"] = preset_name
    if description:
        env_vars["MESH_PRESET_DESCRIPTION"] = description
    if notes:
        env_vars["MESH_PRESET_NOTES"] = notes

    # Store original env vars to restore later
    original_env = {}
    vars_to_set = {}

    for k, v in env_vars.items():
        vars_to_set[k] = str(v)

    for k, v in vars_to_set.items():
        if k in os.environ:
            original_env[k] = os.environ[k]
        os.environ[k] = v

    try:
        if steps is not None:
            for i, step in enumerate(steps):
                cmd = step.get("cmd")
                cmd_args = step.get("args", [])

                if cmd == "python":
                    import subprocess
                    print(f"[Mesh][Preset] Running python {' '.join(cmd_args)}...")
                    # Use sys.executable to ensure we use the same python environment
                    ret = subprocess.call([sys.executable] + cmd_args)
                    if ret != 0:
                        print(f"[Mesh][Preset] Python command failed with code {ret}.")
                        sys.exit(ret)
                    continue

                if cmd:
                    print(f"[Mesh][Preset] Running '{cmd}'...")
                    if run_cli is None:
                        raise ValueError(f"preset step '{cmd}' is a mesh command; run the preset through the mesh command")
                    ret = run_cli([cmd] + cmd_args)
                    if ret != 0:
                        print(f"[Mesh][Preset] Command '{cmd}' failed with code {ret}.")
                        sys.exit(ret)
            return

        action = preset.get("action", "release-check")
        preset_args = preset.get("args", {})

        print(f"[Mesh][Preset] Running preset '{preset_name}' (Action: {action})...")

        # Construct a new Namespace merging CLI args (if any) with preset args
        # For now, we just use preset args.
        # We need to map dictionary args to Namespace attributes.

        # Create a dummy namespace with defaults
        # This is tricky because we don't know all defaults for the target command.
        # But the target command functions usually expect specific args.

        # Let's create a Namespace from the preset args
        cmd_args = argparse.Namespace(**preset_args)

        # We might need to fill in missing required args if they aren't in preset.
        # For release-check, 'world_path' is required.

        if action == "release-check":
            if not hasattr(cmd_args, "world_path"):
                # Fallback to config default world if not specified?
                # Or error out.
                if config.world_file:
                    cmd_args.world_path = config.world_file
                else:
                    print("[Mesh][Preset] ERROR: Preset for release-check must specify 'world_path' or config must have 'world_file'.")
                    sys.exit(1)

            # Ensure other optional args exist as None if not present
            defaults = [
                "max_unused_assets", "max_unused_prefabs", "max_unused_items",
                "max_unused_quests", "ignore", "allow_packs", "baseline",
                "max_unused_delta", "diff_from", "emit_changelog", "profile", "require_golden_replays"
            ]
            for d in defaults:
                if not hasattr(cmd_args, d):
                    setattr(cmd_args, d, None)

            release_command.release_check_command(cmd_args)  # (it exits by itself when it fails)
            ret = 0

        elif action == "build-demo":
            # build-demo args: out (required?)
            if not hasattr(cmd_args, "out"):
                 print("[Mesh][Preset] ERROR: Preset for build-demo must specify 'out'.")
                 sys.exit(1)

            ret = build_demo_command.handle_build_demo(cmd_args)

        elif action == "check":
            # check command (from check.py)
            from engine.tooling import check
            # The preset's own args are the command's options: {"full": true} is `mesh check --full`
            argv: list[str] = []
            for key, value in preset_args.items():
                if value is True:
                    argv.append("--" + key.replace("_", "-"))
                elif value not in (False, None):
                    argv += ["--" + key.replace("_", "-"), str(value)]
            ret = check.main(argv)

        else:
            print(f"[Mesh][Preset] ERROR: Unknown action '{action}'. Supported: release-check, build-demo, check")
            ret = 1
        if ret != 0:
            print(f"[Mesh][Preset] Preset '{preset_name}' failed with code {ret}.")
            sys.exit(ret)

    finally:
        # Restore environment variables
        for k in vars_to_set:
            if k in original_env:
                os.environ[k] = original_env[k]
            else:
                if k in os.environ:
                    del os.environ[k]


def run_preset_lint_command(args: argparse.Namespace) -> int:
    """Lint all presets in config."""
    config = load_config()
    result = build_preset_lint_stage_result(config)
    print(json.dumps(result, sort_keys=True))
    return 2 if not result["ok"] else 0
