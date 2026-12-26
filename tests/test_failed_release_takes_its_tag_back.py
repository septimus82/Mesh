"""A `mesh release rc`, `promote` or `ship` that doesn't finish (a step fails, it crashes, or Ctrl+C) takes back the git
tag it made, wherever it stopped after making it. In a throwaway git repository: the commands tag the one they run in."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

import mesh_cli
from mesh_cli import release

pytestmark = pytest.mark.integration
OK = {"ok": True, "counts": {}, "sealed_manifest_verified": True}
BAD = {"ok": False, "errors": ["bad"], "counts": {}}
BEFORE, MADE = "v1.0.0", "v1.0.0\nv9.9.9"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "tester")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "tester@example.com")
    for name in ("GIT_DIR", "GIT_WORK_TREE"):
        monkeypatch.delenv(name, raising=False)
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "commit", "-q", "--allow-empty", "-m", "first")
    _git(root, "tag", "v1.0.0")
    monkeypatch.chdir(root)
    assert Path(_git(Path.cwd(), "rev-parse", "--show-toplevel")).resolve() == root.resolve(), "never tag Mesh's own"
    return root


class _Steps:
    """The slow steps, standing in; ``at`` names the one that ends the run, ``how``: by failing, crashing or Ctrl+C."""

    ORDER = {"rc": ["bundle", "inspect", "verify 1", "report"],
             "promote": ["extract", "rebuild 1", "verify 2", "rebuild 2", "verify 3", "report"],
             "ship": ["extract", "rebuild 1", "verify 2", "rebuild 2", "verify 3", "promote's report", "verify 4", "verify 5", "report"]}

    def __init__(self, repo: Path, monkeypatch: pytest.MonkeyPatch, command: str) -> None:
        self.repo, self.command = repo, command
        self.at, self.how, self.seen = "", "", ""
        self.meanwhile: Callable[[], object] = lambda: None
        self.count: dict[str, int] = {}
        patch = monkeypatch.setattr
        patch("mesh_cli.release.get_provenance", lambda **_k: None)  # (these ask git ten things and have no part in this)
        patch("mesh_cli.release.provenance_to_dict", lambda _p: {})
        patch("mesh_cli.release_bundle.handle", self._bundle)
        patch("mesh_cli.release._inspect_rc_bundle_notes_manifest", lambda *_a, **_k: self._step("inspect"))
        patch("mesh_cli.release._extract_zip_to_work_dir", lambda *_a: self._step("extract"))
        patch("mesh_cli.release._rebuild_promoted_zip_with_report", self._rebuild)
        patch("mesh_cli.bundle_verify.verify_zip", self._verify)
        for name in ("rc", "promote", "ship"):
            real = getattr(release, f"_write_{name}_reports")
            patch(f"mesh_cli.release._write_{name}_reports", lambda *a, _real=real, _name=name: self._report(_name, _real, *a))
        if command == "ship":
            patch("mesh_cli.release._handle_rc", lambda args: Path(args.out).write_bytes(b"rc") and 0)

    def _step(self, name: str) -> bool:
        """Whether the step called ``name`` succeeds."""
        if name != self.at:
            return True
        self.seen = _git(self.repo, "tag")
        self.meanwhile()
        if self.how == "Ctrl+C":
            raise KeyboardInterrupt
        if self.how == "crash":
            raise RuntimeError("crash")
        return False

    def _nth(self, name: str) -> str:
        self.count[name] = self.count.get(name, 0) + 1
        return f"{name} {self.count[name]}"

    def _bundle(self, args: Any) -> int:
        Path(args.out).write_bytes(b"rc")
        return 0 if self._step("bundle") else 1

    def _rebuild(self, **kwargs: Any) -> None:
        kwargs["out_zip_path"].write_bytes(b"final")
        if not self._step(self._nth("rebuild")):
            raise ValueError("can't be rebuilt")

    def _verify(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return OK if self._step(self._nth("verify")) else BAD

    def _report(self, name: str, real: Callable[..., None], *args: Any) -> None:
        self._step("report" if name == self.command else "promote's report")
        real(*args)

    def run(self, at: str = "", how: str = "") -> int | None:
        """The command's exit code; None when it crashed or was stopped."""
        self.at, self.how, self.seen, self.count = at, how, "", {}
        out = self.repo.parent / "out"
        out.mkdir(exist_ok=True)
        rest = {"rc": ["--version", "9.9.9", "--out", str(out / "rc.zip")],
                "promote": ["--tag", "--version", "9.9.9", "--rc", str(out / "rc.zip"), "--out", str(out / "f.zip")],
                "ship": ["--tag", "--out-dir", str(out)]}[self.command]
        try:
            return int(mesh_cli.main(["release", self.command, "--quiet", *rest]))
        except (KeyboardInterrupt, RuntimeError):
            return None


@pytest.fixture
def steps(repo: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[str], _Steps]:
    monkeypatch.setattr("mesh_cli.release.get_tool_version", lambda: "9.9.9")
    return lambda command: _Steps(repo, monkeypatch, command)


@pytest.mark.parametrize(("command", "at"), [(command, at) for command, order in _Steps.ORDER.items() for at in order])
def test_wherever_it_stops_after_making_the_tag_the_tag_is_taken_back(repo: Path, steps: Callable[[str], _Steps],
                                                                      command: str, at: str) -> None:
    run = steps(command)
    assert run.run(at, "Ctrl+C") is None and run.seen == MADE and _git(repo, "tag") == BEFORE


@pytest.mark.parametrize("command", ["rc", "promote", "ship"])
def test_failing_and_crashing_too_and_a_release_that_succeeds_keeps_it(repo: Path, steps: Callable[[str], _Steps],
                                                                       command: str) -> None:
    run, last = steps(command), _Steps.ORDER[command][-2]
    assert run.run(last, "failure") == 1 and run.seen == MADE and _git(repo, "tag") == BEFORE
    assert run.run(last, "crash") is None and run.seen == MADE and _git(repo, "tag") == BEFORE
    assert run.run() == 0 and _git(repo, "tag") == MADE
    assert run.run(last, "failure") == 1 and run.seen == "" and _git(repo, "tag") == MADE  # (stops on it: not its own)


@pytest.mark.parametrize("how", ["made", "not made"])
def test_ctrl_c_while_git_makes_the_tag(repo: Path, steps: Callable[[str], _Steps], monkeypatch: pytest.MonkeyPatch, how: str) -> None:
    real = release._create_local_tag

    def stopped(**kwargs: str) -> Any:
        if how == "made":
            real(**kwargs)
        raise KeyboardInterrupt

    monkeypatch.setattr("mesh_cli.release._create_local_tag", stopped)
    assert steps("rc").run() is None and _git(repo, "tag") == BEFORE


def test_a_tag_that_was_there_or_was_changed_since_is_not_its_own(repo: Path, steps: Callable[[str], _Steps],
                                                                  capfd: pytest.CaptureFixture[str]) -> None:
    run = steps("rc")
    run.meanwhile = lambda: _git(repo, "tag", "-f", "-a", "v9.9.9", "-m", "mine")
    assert run.run("bundle", "failure") == 1
    assert _git(repo, "for-each-ref", "--format=%(contents)", "refs/tags/v9.9.9") == "mine"
    assert "is left: git couldn't remove it, or it was changed meanwhile" in capfd.readouterr().err
    run.meanwhile = lambda: None
    assert run.run("bundle", "failure") == 1 and run.seen == ""  # (stops on it before it builds)
    assert _git(repo, "for-each-ref", "--format=%(contents)", "refs/tags/v9.9.9") == "mine"


@pytest.mark.parametrize("command", ["rc", "promote", "ship"])
def test_a_tag_a_remote_has_or_may_have_is_left_and_said(repo: Path, tmp_path: Path, steps: Callable[[str], _Steps],
                                                         capfd: pytest.CaptureFixture[str], command: str) -> None:
    _git(tmp_path, "init", "-q", "--bare", "shared.git")
    _git(repo, "remote", "add", "origin", str(tmp_path / "shared.git"))
    run, at = steps(command), _Steps.ORDER[command][2]
    assert run.run(at, "Ctrl+C") is None and _git(repo, "tag") == BEFORE  # (it hasn't)
    assert "its local tag v9.9.9 is removed again" in capfd.readouterr().err
    run.meanwhile = lambda: _git(repo, "push", "-q", "origin", "v9.9.9")
    assert run.run(at, "Ctrl+C") is None and _git(repo, "tag") == MADE
    err = capfd.readouterr().err
    assert "its local tag v9.9.9 is left: origin has the tag already. To remove it here: git tag -d v9.9.9" in err
    _git(repo, "tag", "-d", "v9.9.9")
    _git(repo, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    run.meanwhile = lambda: None
    assert run.run(at, "crash") is None and _git(repo, "tag") == MADE
    assert "is left: origin couldn't be asked whether it has the tag" in capfd.readouterr().err


def test_the_report_says_what_became_of_it(repo: Path, tmp_path: Path, steps: Callable[[str], _Steps]) -> None:
    for command, file in (("rc", "rc.zip.rc_report.json"), ("promote", "f.zip.promote_report.json")):
        assert steps(command).run(_Steps.ORDER[command][2], "failure") == 1
        tag = json.loads((tmp_path / "out" / file).read_text(encoding="utf-8"))["tag"]
        assert tag == {"name": "v9.9.9", "status": "removed", "reason": "the release failed"}
