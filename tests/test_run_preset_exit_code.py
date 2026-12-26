"""#960: `mesh run-preset` exits with an error when the preset is missing, asks for an unknown action, or fails."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import mesh_cli
from engine.tooling import check, preset_commands

pytestmark = pytest.mark.fast

PRESETS = {"typo": {"action": "chek"}, "gate": {"action": "check"}, "demo": {"action": "build-demo", "args": {"out": "x"}},
           "no_out": {"action": "build-demo"}, "rel": {"action": "release-check"}}


@pytest.mark.parametrize(("name", "said"), [
    ("nowhere", "Preset 'nowhere' not found"),
    ("typo", "Unknown action 'chek'"),
    ("no_out", "must specify 'out'"),
    ("gate", "Preset 'gate' failed with code 1"),
    ("demo", "Preset 'demo' failed with code 1"),
])
def test_a_preset_that_fails_says_so_in_its_exit_code(name: str, said: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                      capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "config.json").write_text(json.dumps({"presets": PRESETS}), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(preset_commands, "build_preset_lint_stage_result", lambda _config: {"ok": True})
    monkeypatch.setattr(check, "run_check", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(preset_commands.build_demo_command, "handle_build_demo", lambda _args: 1)
    with pytest.raises(SystemExit) as stopped:
        mesh_cli.main(["run-preset", name])
    assert stopped.value.code == 1 and said in capsys.readouterr().out


def test_a_preset_that_passes_still_exits_0(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "config.json").write_text(json.dumps({"presets": PRESETS}), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(preset_commands, "build_preset_lint_stage_result", lambda _config: {"ok": True})
    monkeypatch.setattr(check, "run_check", lambda *_args, **_kwargs: True)
    asked: list[object] = []  # (release-check crashed on the option the preset didn't set, after everything had passed)
    monkeypatch.setattr(preset_commands.release_command, "release_check_command", lambda a: asked.append(a.require_golden_replays))
    assert mesh_cli.main(["run-preset", "gate"]) == mesh_cli.main(["run-preset", "rel"]) == 0 and asked == [None]
