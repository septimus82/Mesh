"""A `mesh release rc`, `promote` or `ship` that fails takes back the git tag it made. In a throwaway git repository: the
commands tag the one they are run in."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

import mesh_cli

pytestmark = pytest.mark.integration
OK = {"ok": True, "counts": {}, "sealed_manifest_verified": True}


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


def _report(path: Path) -> dict[str, Any]:
    report: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return report


def test_rc(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    during: list[str] = []

    def fails(_args: object) -> int:
        during.append(_git(repo, "tag"))
        return 1

    def stopped(_args: object) -> int:
        during.append(_git(repo, "tag"))
        raise KeyboardInterrupt

    out = tmp_path / "out" / "rc.zip"
    rc = ["release", "rc", "--quiet", "--out", str(out), "--version"]
    monkeypatch.setattr("mesh_cli.release_bundle.handle", fails)
    assert mesh_cli.main([*rc, "9.9.9"]) == 1
    assert _report(out.with_name("rc.zip.rc_report.json"))["tag"] == {
        "name": "v9.9.9", "status": "removed", "reason": "the release failed"}
    monkeypatch.setattr("mesh_cli.release_bundle.handle", stopped)
    with pytest.raises(KeyboardInterrupt):
        mesh_cli.main([*rc, "9.9.9"])
    assert during == ["v1.0.0\nv9.9.9"] * 2 and _git(repo, "tag") == "v1.0.0"
    assert mesh_cli.main([*rc, "1.0.0"]) == 1  # (a tag that was there before is not its own)
    assert len(during) == 2 and _git(repo, "tag") == "v1.0.0"


def test_promote_and_ship(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    during: list[str] = []

    def rc(args: Any) -> int:
        Path(args.out).write_bytes(b"rc")
        return 0

    def rebuild(**kwargs: Any) -> None:
        during.append(_git(repo, "tag"))
        kwargs["out_zip_path"].write_bytes(b"final")

    monkeypatch.setattr("mesh_cli.release._handle_rc", rc)
    monkeypatch.setattr("mesh_cli.release._extract_zip_to_work_dir", lambda *_args: None)
    monkeypatch.setattr("mesh_cli.release._rebuild_promoted_zip_with_report", rebuild)
    answers: list[dict[str, Any]] = []
    monkeypatch.setattr("mesh_cli.bundle_verify.verify_zip", lambda *_args, **_kwargs: answers.pop(0))
    bad = {"ok": False, "errors": ["bad"], "counts": {}}

    out = tmp_path / "out"
    out.mkdir()
    answers[:] = [OK, bad]
    promote = ["release", "promote", "--quiet", "--tag", "--version", "9.9.9", "--rc", str(out / "rc.zip"), "--out", str(out / "f.zip")]
    assert mesh_cli.main(promote) == 1
    assert during == ["v1.0.0\nv9.9.9"] and _git(repo, "tag") == "v1.0.0"

    during.clear()
    answers[:] = [OK, OK, OK, OK, bad]  # (promote's own three, then ship's look at both files)
    assert mesh_cli.main(["release", "ship", "--quiet", "--tag", "--out-dir", str(out)]) == 1
    assert len(during) == 2 and "\n" in during[0] and _git(repo, "tag") == "v1.0.0"

    answers[:] = [OK, OK, OK]
    assert mesh_cli.main(promote) == 0 and _git(repo, "tag") == "v1.0.0\nv9.9.9"  # (one that succeeds keeps it)
