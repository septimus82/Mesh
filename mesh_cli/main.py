from __future__ import annotations

import argparse
import io
import sys
import warnings

# Suppress arcade draw_text PerformanceWarning
warnings.filterwarnings("ignore", message=".*draw_text is an extremely slow function.*")


def create_parser() -> argparse.ArgumentParser:
    # Canonical parser wiring now lives in legacy.dispatch/registry.
    from .legacy.dispatch import create_parser as dispatch_create_parser

    return dispatch_create_parser()


def _maybe_dispatch_runtime_only(argv: list[str] | None) -> int | None:
    args = list(argv) if argv is not None else list(sys.argv[1:])
    if not args or args[0] != "play-runtime":
        return None
    from .runtime_only_cli import run_play_runtime_argv

    return int(run_play_runtime_argv(args[1:]))


def main(argv: list[str] | None = None) -> int:
    if (sys.argv[1:] if argv is None else argv)[:1] == ["play"] and sys.stderr is None:
        # (a game started without a console: one that fails while it loads says so, #918)
        from engine.startup_errors import install_no_console_reporting

        install_no_console_reporting()
    # Piped on Windows, the output has the PC's old code page: a sign it lacks is written as its code, never a crash
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="backslashreplace")

    runtime_only_code = _maybe_dispatch_runtime_only(argv)
    if runtime_only_code is not None:
        return int(runtime_only_code)

    # Keep behavior unchanged while removing one indirection layer.
    from .legacy.dispatch import main as dispatch_main

    return int(dispatch_main(argv))
