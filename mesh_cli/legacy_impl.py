"""Command-line interface for Mesh Engine."""

from __future__ import annotations

import argparse
import sys
from typing import TYPE_CHECKING, Any

from engine.log_utils import single_line_error as _single_line_error  # noqa: F401  # (one of the old single-file CLI's names)
from engine.path_norm import normalize_path_for_json as _normalize_path_for_json  # noqa: F401  # (the same)

from .common import _configure_stdout_newline_for_json
from .inventory import _maybe_run_content_inventory_early
from .legacy.dispatch import build_parser as _build_parser
from .legacy.dispatch import main as _dispatch_main
from .legacy.registry import TOOLING_EXPORT_NAMES, get_tooling_export

if TYPE_CHECKING:
    from engine.config import load_config as load_config
    from engine.encounter_report import generate_encounter_report as generate_encounter_report
    from engine.tooling import (
        plan_linter as plan_linter,
    )
    from engine.tooling import (
        replay_script as replay_script,
    )
    from engine.tooling import (
        replay_suite as replay_suite,
    )
    from engine.tooling import (
        state_dump as state_dump,
    )
    from engine.tooling import (
        validate_all as validate_all,
    )
    from engine.tooling import (
        verify_demo as verify_demo,
    )

_JSON_COMMANDS: set[str] = {
    "verify-demo",
    "verify-replays",
    "verify-strict",
    "verify-all",
    "list-worlds",
    "list-encounter-presets",
    "lint-presets",
    "doctor-assets",
    "dump-state",
    "replay-script",
    "replay-suite",
}

from .headless_arcade import install_arcade_stub_if_missing as _install_arcade_stub_if_missing

_install_arcade_stub_if_missing()

_SWALLOW_ONCE_TAGS: set[str] = set()

_maybe_run_content_inventory_early()

_json_mode = len(sys.argv) >= 2 and sys.argv[1] in _JSON_COMMANDS
from engine.logging_tools import configure_logging  # noqa: E402
from engine.logging_tools import suppress_stdout as suppress_stdout  # noqa: E402

if _json_mode:
    _configure_stdout_newline_for_json()
    configure_logging(json_mode=True)
else:
    configure_logging()


def __getattr__(name: str) -> Any:
    if name in TOOLING_EXPORT_NAMES:
        return get_tooling_export(name)
    raise AttributeError(name)



def _handle_play(args: argparse.Namespace) -> int:
    from . import misc as misc_commands
    return misc_commands.handle(args)

def _resolve_scene_paths(path: str) -> list[str]:
    # Delegation-only wrapper kept for monkeypatch seams.
    from . import reports as report_commands

    return report_commands._resolve_scene_paths(path)


def load_report(path: str):  # noqa: ANN201 - legacy wrapper
    # Delegation-only wrapper kept for monkeypatch seams.
    from engine.encounter_report_diff import load_report as _load_report

    return _load_report(path)


def diff_reports(old_report, new_report):  # noqa: ANN201 - legacy wrapper
    # Delegation-only wrapper kept for monkeypatch seams.
    from engine.encounter_report_diff import diff_reports as _diff_reports

    return _diff_reports(old_report, new_report)


def _handle_list_worlds(args: argparse.Namespace) -> int:
    from . import inventory as inventory_commands

    return inventory_commands._handle_list_worlds(args)


def _handle_list_encounter_presets(args: argparse.Namespace) -> int:
    from . import inventory as inventory_commands

    return inventory_commands._handle_list_encounter_presets(args)


def _handle_lint_presets(args: argparse.Namespace) -> int:
    from . import inventory as inventory_commands

    return inventory_commands._handle_lint_presets(args)


def _handle_doctor_assets(args: argparse.Namespace) -> int:
    from . import assets as asset_commands

    return asset_commands.handle(args)


def _handle_index(args: argparse.Namespace) -> int:
    """Run the project indexer."""
    from . import assets as asset_commands

    return asset_commands.handle(args)


def _handle_docs(args: argparse.Namespace) -> int:
    from . import misc as misc_commands
    return misc_commands.handle(args)


def _handle_wizard(args: argparse.Namespace) -> int:
    from . import misc as misc_commands
    return misc_commands.handle(args)


def _handle_new_behaviour(args: argparse.Namespace) -> int:
    from . import authoring as authoring_commands
    return authoring_commands.handle(args)


def _handle_selftest(args: argparse.Namespace) -> int:
    from . import qa as qa_commands

    return qa_commands._handle_selftest(args)


def _handle_tilemap_validate(args: argparse.Namespace) -> int:
    from . import scene as scene_commands

    return int(scene_commands._handle_tilemap_validate(args))


def _handle_world_link_scenes(args: argparse.Namespace) -> int:
    """Insert SceneTransition entities into scenes for a world link (idempotent)."""
    from . import world as world_commands

    return world_commands._handle_world_link_scenes(args)



def _handle_new_quest(args: argparse.Namespace) -> int:
    from . import authoring as authoring_commands
    return authoring_commands.handle(args)


def _handle_polish(args: argparse.Namespace) -> int:
    """Run the polish command."""
    from . import assets as asset_commands

    return asset_commands.handle(args)


def _handle_new_npc(args: argparse.Namespace) -> int:
    from . import authoring as authoring_commands
    return authoring_commands.handle(args)


def _handle_demo(args: argparse.Namespace) -> int:
    from . import misc as misc_commands

    return misc_commands._handle_demo(args)


def _handle_dump_state(args: argparse.Namespace) -> int:
    from . import misc as misc_commands

    return misc_commands._handle_dump_state(args)


def _handle_demo_scaffold_objective(args: argparse.Namespace) -> int:
    from . import demo as demo_commands

    return demo_commands._handle_demo_scaffold_objective(args)


def _handle_place_npc(args: argparse.Namespace) -> int:
    from . import authoring as authoring_commands
    return authoring_commands.handle(args)


def _handle_apply_plan(args: argparse.Namespace) -> int:
    from . import ai as ai_commands
    return ai_commands.handle(args)

def build_parser() -> argparse.ArgumentParser:
    return _build_parser()


def create_parser() -> argparse.ArgumentParser:
    return build_parser()


def _handle_add_puzzle(args: argparse.Namespace) -> int:
    from . import authoring as authoring_commands
    return authoring_commands.handle(args)


def main(argv: list[str] | None = None) -> int:
    return int(_dispatch_main(argv, impl_module=sys.modules[__name__]))


if __name__ == "__main__":
    sys.exit(main())
