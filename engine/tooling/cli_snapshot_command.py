import argparse
import re
import sys
from pathlib import Path
from typing import Any, Dict

from engine import json_io
from engine.tooling.metadata import argument_required


def _type_label(type_: object) -> str | None:
    # str() of a plain function embeds its memory address, so the snapshot
    # never verified against itself; name functions by qualname instead.
    if not type_:
        return None
    if isinstance(type_, type) or not hasattr(type_, "__qualname__"):
        return str(type_)
    return f"<function {getattr(type_, '__qualname__')}>"


def extract_parser_info(parser: argparse.ArgumentParser, prog: str | None = None) -> Dict[str, Any]:
    """Extract structure from an ArgumentParser. ``prog``: the name the root parser took from how Python was started
    (``__main__.py``, ``mesh_cli.py``...), written as ``mesh``: otherwise the snapshot only matched the same launcher."""
    prog = prog or parser.prog
    usage = parser.format_usage().strip().replace(f"usage: {prog}", "usage: mesh", 1)
    # Normalize usage string to avoid terminal width wrapping issues
    usage = re.sub(r'\n\s+', ' ', usage)

    arguments: list[dict[str, Any]] = []
    subcommands: dict[str, Any] = {}
    info: dict[str, Any] = {
        "description": parser.description,
        "usage": usage,
        "arguments": arguments,
        "subcommands": subcommands,
    }

    for action in parser._actions:
        if isinstance(action, argparse._HelpAction):
            continue

        if isinstance(action, argparse._SubParsersAction):
            for name, subparser in action.choices.items():
                subcommands[name] = extract_parser_info(subparser, prog)
            continue

        arg_info = {
            "option_strings": action.option_strings,
            "dest": action.dest,
            "help": action.help,
            "required": argument_required(action),
            "default": str(action.default) if action.default is not argparse.SUPPRESS else None,
            "type": _type_label(action.type),
            "choices": list(action.choices) if action.choices else None,
            "nargs": str(action.nargs) if action.nargs else None
        }
        arguments.append(arg_info)

    # Sort arguments for deterministic output
    arguments.sort(key=lambda x: x["dest"])
    return info

def cli_snapshot_command(args: argparse.Namespace, cli_parser: argparse.ArgumentParser) -> None:
    """Generate a snapshot of the CLI structure: ``cli_parser``, which the CLI passes in."""
    snapshot = extract_parser_info(cli_parser)

    output_json = json_io.dumps_stable(snapshot)

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)

        if args.verify:
            if not out_path.exists():
                print(f"[Mesh][Snapshot] FAILURE: Snapshot file '{out_path}' does not exist.")
                sys.exit(1)

            existing = out_path.read_text(encoding="utf-8")
            # Normalize newlines
            existing = existing.replace("\r\n", "\n")
            output_json = output_json.replace("\r\n", "\n")

            if existing.strip() != output_json.strip():
                print("[Mesh][Snapshot] FAILURE: CLI snapshot mismatch.")
                import difflib
                diff = difflib.unified_diff(
                    existing.strip().splitlines(),
                    output_json.strip().splitlines(),
                    fromfile='existing',
                    tofile='new',
                    lineterm=''
                )
                for line in diff:
                    print(line)
                print(f"Run 'mesh cli-snapshot --out {args.out}' to update.")
                sys.exit(1)
            else:
                print("[Mesh][Snapshot] CLI snapshot verified.")
        else:
            json_io.write_json_atomic(out_path, snapshot)
            print(f"[Mesh][Snapshot] Wrote CLI snapshot to {out_path}")
    else:
        print(output_json)

def add_cli_snapshot_command(subparsers) -> None:
    parser = subparsers.add_parser("cli-snapshot", help="Generate CLI structure snapshot")
    parser.add_argument("--out", help="Output JSON file path")
    parser.add_argument("--verify", action="store_true", help="Verify against existing snapshot")
