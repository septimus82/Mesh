"""TD4 L-d (A-09): engine.tooling never imports mesh_cli, so each CLI command passes in what its handler needs of the
CLI: its parser, its entry point or its apply-plan command. (tests/test_layer_boundaries.py holds the import rule.)"""

from __future__ import annotations

import argparse
import json
import runpy
import sys
from pathlib import Path
from typing import Any

import pytest

import mesh_cli
from engine.tooling import dist_command, plan_apply, preset_commands, triage_command


@pytest.fixture
def applied(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[argparse.Namespace]:
    """An empty project as the current folder; the CLI's apply-plan command records its calls and refuses (exit 7)."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.json").write_text(json.dumps({"presets": {"two": {"description": "d", "steps": [
        {"cmd": "recipes"}, {"cmd": "encounter-report", "args": ["nowhere"]}]}}}), encoding="utf-8")
    calls: list[argparse.Namespace] = []

    def handler(args: argparse.Namespace) -> int:
        calls.append(args)
        return 7

    monkeypatch.setattr("mesh_cli.ai._handle_apply_plan", handler)
    monkeypatch.setattr("mesh_cli.pipeline._handle_apply_plan", handler)
    return calls


@pytest.mark.fast
def test_pipeline_applies_with_the_cli_apply_plan_command(applied: list[argparse.Namespace]) -> None:
    assert mesh_cli.main(["pipeline", "p.json", "w.json", "--ai-safe"]) == 7
    assert [(a.command, a.plan_path, a.ai_safe) for a in applied] == [("apply-plan", "p.json", True)]


@pytest.mark.fast
def test_wizard_applies_with_the_cli_apply_plan_command(applied: list[argparse.Namespace]) -> None:
    argv = ["wizard", "new-puzzle", "--scene", "scenes/s.json", "--plan", "w.json", "--run"]
    assert mesh_cli.main(argv) == 7
    assert [a.plan_path for a in applied] == ["w.json"]


@pytest.mark.fast
def test_a_wizard_macro_applies_with_the_cli_apply_plan_command(applied: list[argparse.Namespace], tmp_path: Path) -> None:
    (tmp_path / "config.json").write_text(json.dumps({"wizard_macros": {"m": {
        "wizard": "new-puzzle", "inputs": {"scene": "scenes/s.json", "plan": "m.json", "apply": True}}}}), encoding="utf-8")
    mesh_cli.main(["wizard", "macro", "--run", "m"])
    assert [a.plan_path for a in applied] == ["m.json"]


@pytest.mark.fast
def test_assist_passes_a_handler_that_never_applies(applied: list[argparse.Namespace], monkeypatch: pytest.MonkeyPatch,
                                                    capsys: pytest.CaptureFixture[str]) -> None:
    def triage(args: argparse.Namespace) -> int:
        Path(args.out).parent.mkdir(exist_ok=True)
        Path(args.out).write_text(json.dumps({"meta": {"touches": ["scenes/a.json"]}, "actions": [
            {"type": "create_scene", "args": {"path": "scenes/a.json"}, "description": "d"}]}), encoding="utf-8")
        return 0

    monkeypatch.setattr(triage_command, "run_triage_command", triage)
    assert mesh_cli.main(["assist", "--world", "w.json"]) == 1
    assert applied == [] and "mesh assist can't apply fixes yet" in capsys.readouterr().out  # (owner, 2026-12-22)


@pytest.mark.fast
def test_a_preset_runs_its_steps_through_the_cli(applied: list[argparse.Namespace], monkeypatch: pytest.MonkeyPatch,
                                                 capsys: pytest.CaptureFixture[str]) -> None:
    def fails_second_step(argv: list[str]) -> str:
        with pytest.raises(SystemExit) as stopped:
            mesh_cli.main(argv)
        assert stopped.value.code == 1
        return capsys.readouterr().out

    out = fails_second_step(["run-preset", "two"])
    assert "Mesh Workflow Recipes" in out and "Invalid path: nowhere" in out

    monkeypatch.setattr("mesh_cli.pipeline._handle_apply_plan", lambda args: 0)
    monkeypatch.setattr("engine.tooling.validate_all.main", lambda argv: 0)
    assert mesh_cli.main(["pipeline", "p.json", "w.json", "--preset", "two"]) == 1
    out = capsys.readouterr().out
    assert "Mesh Workflow Recipes" in out and "[PIPELINE] preset -> FAILED" in out


@pytest.mark.integration  # (builds the whole command parser)
def test_snapshot_and_dist_describe_the_cli_parser(applied: list[argparse.Namespace], monkeypatch: pytest.MonkeyPatch) -> None:
    assert mesh_cli.main(["cli-snapshot", "--out", "snap.json"]) == 0
    assert {"dist", "cli-snapshot", "play"} <= json.loads(Path("snap.json").read_text(encoding="utf-8"))["subcommands"].keys()

    parsers: list[Any] = []
    monkeypatch.setattr(dist_command, "_build_dist", lambda args, version, stage, cli_parser: parsers.append(cli_parser) or 1)
    assert mesh_cli.main(["dist", "--profile", "dev", "--world", "w.json", "--out", "out"]) == 1
    assert parsers[0].parse_args(["play"]).command == "play"


@pytest.mark.integration  # (builds the whole command parser)
def test_docs_pages_documents_the_cli_parser(applied: list[argparse.Namespace], monkeypatch: pytest.MonkeyPatch,
                                             capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(sys, "argv", ["docs_pages", "--json"])
    with pytest.raises(SystemExit) as done:
        runpy.run_module("mesh_cli.docs_pages", run_name="__main__")
    assert done.value.code == 0
    assert "## `mesh cli-snapshot`" in json.loads(capsys.readouterr().out)["commands.md"]


@pytest.mark.fast
def test_without_the_cli_a_handler_says_what_it_needs(applied: list[argparse.Namespace]) -> None:
    with pytest.raises(ValueError, match="apply-plan handler"):
        plan_apply.apply_plan(plan_path="p.json")
    with pytest.raises(ValueError, match="'recipes' is a mesh command"):
        preset_commands.run_preset_command(argparse.Namespace(name="two"))
