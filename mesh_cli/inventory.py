"""Content inventory commands (list-worlds, list-encounter-presets, lint-presets): JSON read from the project's files
without loading the engine. (``list-scenes`` is in ``mesh_cli.scene.ops``.)"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from engine.log_utils import single_line_error as _single_line_error
from engine.logging_tools import suppress_stdout
from engine.swallowed_exceptions import _log_swallow

from .common import _configure_stdout_newline_for_json


def register(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    list_worlds_parser = subparsers.add_parser("list-worlds", help="List and analyze world JSON files (no engine load)")
    list_worlds_parser.add_argument("--out", help="Optional path to write JSON output")

    list_presets_parser = subparsers.add_parser(
        "list-encounter-presets", help="List available encounter preset ids (no engine load)"
    )
    list_presets_parser.add_argument("--out", help="Optional path to write JSON output")

    lint_presets_parser = subparsers.add_parser(
        "lint-presets",
        help="Check that all scene encounter_preset_id values exist (no engine load)",
    )
    lint_presets_parser.add_argument("--out", help="Optional path to write JSON output")


def handle(args: argparse.Namespace) -> int:
    if args.command == "list-worlds":
        return _handle_list_worlds(args)
    if args.command == "list-encounter-presets":
        return _handle_list_encounter_presets(args)
    return _handle_lint_presets(args)


def _maybe_run_content_inventory_early() -> None:
    """Fast-path inventory commands before importing engine modules with side effects.

    This keeps `list-scenes` / `list-worlds` free of import-time engine/editor behavior.
    """
    if len(sys.argv) < 2:
        return
    command = sys.argv[1]
    if command not in {"list-worlds", "list-encounter-presets", "lint-presets"}:
        return

    parser = argparse.ArgumentParser(prog=f"python -m mesh_cli {command}")
    parser.add_argument("--out", help="Optional path to write JSON output")
    args = parser.parse_args(sys.argv[2:])

    from engine.logging_tools import configure_logging, suppress_stdout
    from engine.persistence_io import dumps_json_deterministic, write_json_atomic
    from engine.repo_root import get_repo_root
    from engine.tooling.content_inventory import list_encounter_presets, list_worlds
    from engine.tooling.preset_lint import lint_encounter_preset_references

    configure_logging(json_mode=True)
    try:
        with suppress_stdout():
            repo_root = get_repo_root(start=Path.cwd(), strict=True)
            if command == "list-worlds":
                payload = list_worlds(repo_root=repo_root)
            elif command == "lint-presets":
                payload = lint_encounter_preset_references(repo_root=repo_root)
            else:
                payload = list_encounter_presets(repo_root=repo_root)
    except Exception as exc:  # noqa: BLE001  # REASON: cli fallback isolation
        _log_swallow("LEGI-005", "mesh_cli.legacy_impl blanket exception fallback")
        payload = {"ok": False, "error": _single_line_error(f"{type(exc).__name__}: {exc}")}
        text = dumps_json_deterministic(payload, indent=2, sort_keys=True, trailing_newline=True)
        _configure_stdout_newline_for_json()
        sys.stdout.write(text)
        raise SystemExit(2)
    text = dumps_json_deterministic(payload, indent=2, sort_keys=True, trailing_newline=True)

    out_path = str(getattr(args, "out", "") or "").strip() or None
    if out_path:
        with suppress_stdout():
            write_json_atomic(Path(out_path), payload, indent=2, sort_keys=True, trailing_newline=True)

    _configure_stdout_newline_for_json()
    sys.stdout.write(text)
    raise SystemExit(0 if payload.get("ok") is True else 1)


def _handle_list_worlds(args: argparse.Namespace) -> int:
    try:
        from engine.repo_root import get_repo_root
        from engine.tooling.content_inventory import list_worlds as _inventory_list_worlds

        with suppress_stdout():
            repo_root = get_repo_root(start=Path.cwd(), strict=True)
            payload = _inventory_list_worlds(repo_root=repo_root)
    except Exception as exc:  # noqa: BLE001  # REASON: cli fallback isolation
        _log_swallow("LEGI-006", "mesh_cli.legacy_impl blanket exception fallback")
        payload = {"ok": False, "error": _single_line_error(f"{type(exc).__name__}: {exc}")}
    out_path = str(getattr(args, "out", "") or "").strip() or None
    from .scene.ops import _emit_inventory

    return _emit_inventory(payload, out_path)


def _handle_list_encounter_presets(args: argparse.Namespace) -> int:
    try:
        from engine.repo_root import get_repo_root
        from engine.tooling.content_inventory import list_encounter_presets

        with suppress_stdout():
            repo_root = get_repo_root(start=Path.cwd(), strict=True)
            payload = list_encounter_presets(repo_root=repo_root)
    except Exception as exc:  # noqa: BLE001  # REASON: cli fallback isolation
        _log_swallow("LEGI-007", "mesh_cli.legacy_impl blanket exception fallback")
        payload = {"ok": False, "error": _single_line_error(f"{type(exc).__name__}: {exc}")}
    out_path = str(getattr(args, "out", "") or "").strip() or None
    from .scene.ops import _emit_inventory

    return _emit_inventory(payload, out_path)


def _handle_lint_presets(args: argparse.Namespace) -> int:
    from engine.persistence_io import dumps_json_deterministic, write_json_atomic

    out_path = str(getattr(args, "out", "") or "").strip() or None
    try:
        from engine.repo_root import get_repo_root
        from engine.tooling.preset_lint import lint_encounter_preset_references

        with suppress_stdout():
            repo_root = get_repo_root(start=Path.cwd(), strict=True)
            payload = lint_encounter_preset_references(repo_root=repo_root)
    except Exception as exc:  # noqa: BLE001  # REASON: cli fallback isolation
        _log_swallow("LEGI-008", "mesh_cli.legacy_impl blanket exception fallback")
        payload = {"ok": False, "error": _single_line_error(f"{type(exc).__name__}: {exc}")}

    if out_path:
        with suppress_stdout():
            write_json_atomic(Path(out_path), payload, indent=2, sort_keys=True, trailing_newline=True)

    sys.stdout.write(dumps_json_deterministic(payload, indent=2, sort_keys=True, trailing_newline=True))
    return 0 if payload.get("ok") is True else 1
