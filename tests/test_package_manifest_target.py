"""``mesh package-player --manifest PATH`` never replaces a file that isn't an earlier package-player manifest, and
writes the manifest only after the package is published. Disposable folders only (``tmp_path``)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from engine.runtime_only import DEFAULT_SMOKE_SCENE
from engine.tooling import export_bundle as eb
from mesh_cli import player_package as pp
from mesh_cli.main import main

pytestmark = [pytest.mark.integration]


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "work" / "repo"
    for rel, text in {"engine/__init__.py": "", "engine/runtime.py": "A = 1\n", "engine/editor/tool.py": "",
                      "mesh_cli/__init__.py": "", DEFAULT_SMOKE_SCENE: "{}\n"}.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    monkeypatch.chdir(root)
    monkeypatch.setattr(pp, "_resolve_repo_root", lambda start: root)
    return root


def _package(out: Path, manifest: Path | None = None) -> int:
    return int(main(["package-player", "--out", str(out)] + (["--manifest", str(manifest)] if manifest else [])))


def test_an_unrelated_file_at_the_manifest_path_is_refused_and_untouched(
        project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    important = tmp_path / "neighbour" / "important.json"
    important.parent.mkdir()
    important.write_bytes(b'{"user": "data"}\n')
    out = tmp_path / "out" / "pkg"
    assert _package(out, important) == 1
    assert important.read_bytes() == b'{"user": "data"}\n'
    assert not out.exists()
    assert "not an earlier manifest of this package" in capsys.readouterr().out


def test_a_manifest_path_that_is_a_folder_or_not_json_is_refused(project: Path, tmp_path: Path) -> None:
    junk = tmp_path / "junk.json"
    junk.write_bytes(b"not json")
    folder = tmp_path / "folder"
    folder.mkdir()
    assert _package(tmp_path / "o1", junk) == 1 and junk.read_bytes() == b"not json"
    assert _package(tmp_path / "o2", folder) == 1 and folder.is_dir()


def _own_manifest(out: Path) -> dict[str, Any]:
    """A manifest exactly as this package's first build writes it (read back, then edited by the tests)."""
    assert _package(out, out.parent / "first.json") == 0
    manifest: dict[str, Any] = json.loads((out.parent / "first.json").read_text(encoding="utf-8"))
    return manifest


def _mutations(good: dict[str, Any]) -> dict[str, dict[str, Any]]:
    checks = dict(good["checks"])
    return {
        "extra_key": {**good, "extra": 1},
        "missing_key": {k: v for k, v in good.items() if k != "runtime_entry"},
        "extra_check": {**good, "checks": {**checks, "x": 1}},
        "schema_2": {**good, "schema_version": 2},
        "schema_true": {**good, "schema_version": True},
        "root_not_str": {**good, "package_root": 5},
        "files_not_str": {**good, "included_files": [1], "checks": {**checks, "file_count": 1}},
        "count_bool": {**good, "checks": {**checks, "file_count": True}},
        "count_negative": {**good, "checks": {**checks, "total_bytes": -1}},
        "count_mismatch": {**good, "checks": {**checks, "file_count": 999}},
        "another_package": {**good, "package_root": "somewhere/else"},
        "unrelated_json_with_marker": {"created_by": "mesh_cli package-player", "my": "notes"},
    }


@pytest.mark.parametrize("name", sorted(_mutations({"checks": {}})))
def test_anything_but_this_packages_own_manifest_is_refused_byte_identical(
        name: str, project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    good = _own_manifest(tmp_path / "out" / "pkg")
    target = tmp_path / "neighbour" / "m.json"
    target.parent.mkdir()
    target.write_bytes(json.dumps(_mutations(good)[name]).encode())
    before = target.read_bytes()
    assert _package(tmp_path / "out" / "pkg", target) == 1
    assert target.read_bytes() == before
    assert "nothing was changed" in capsys.readouterr().out


def test_an_oversized_target_is_refused_unread(project: Path, tmp_path: Path) -> None:
    target = tmp_path / "big.json"
    target.write_bytes(b" " * (4 * 1024 * 1024 + 1))
    assert _package(tmp_path / "pkg", target) == 1
    assert target.stat().st_size == 4 * 1024 * 1024 + 1


def test_an_earlier_manifest_is_replaced_and_the_paths_are_printed(
        project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "out" / "pkg"
    old = _own_manifest(out)
    old["included_files"] = ["engine/old.py"]
    old["checks"] = {**old["checks"], "file_count": 1}
    manifest = tmp_path / "neighbour" / "m.json"
    manifest.parent.mkdir()
    manifest.write_text(json.dumps(old), encoding="utf-8")
    assert _package(out, manifest) == 0
    written = json.loads(manifest.read_text(encoding="utf-8"))
    assert "engine/old.py" not in written["included_files"] and "engine/runtime.py" in written["included_files"]
    shown = capsys.readouterr().out
    assert str(manifest) in shown and str(out) in shown


def test_a_manifest_parent_that_is_a_file_is_refused_before_publishing(
        project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    afile = tmp_path / "README.md"
    afile.write_bytes(b"readme")
    out = tmp_path / "out" / "pkg"
    assert _package(out, afile / "m.json") == 1
    assert afile.read_bytes() == b"readme" and not out.exists()
    assert "is not a folder" in capsys.readouterr().out


def test_a_manifest_write_failing_after_publishing_says_so_without_a_traceback(
        project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    def failing(*args: object, **kwargs: object) -> None:
        raise OSError("disk full (injected)")

    real = pp.write_json_atomic
    monkeypatch.setattr(pp, "write_json_atomic",
                        lambda path, *a, **k: failing() if Path(path) == tmp_path / "m.json" else real(path, *a, **k))
    out = tmp_path / "out" / "pkg"
    assert _package(out, tmp_path / "m.json") == 1
    shown = capsys.readouterr().out
    assert "the package was built in" in shown and "manifest was not written" in shown
    assert (out / "bundle_manifest.json").exists() and not (tmp_path / "m.json").exists()


def test_a_target_that_changes_during_the_build_is_refused_and_says_the_package_was_built(
        project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    target = tmp_path / "neighbour" / "m.json"
    target.parent.mkdir()
    real = eb.seal_bundle

    def seal_then_user_writes(*args: Any, **kwargs: Any) -> object:
        target.write_bytes(b"made meanwhile")
        return real(*args, **kwargs)

    monkeypatch.setattr(eb, "seal_bundle", seal_then_user_writes)
    out = tmp_path / "out" / "pkg"
    assert _package(out, target) == 1
    assert target.read_bytes() == b"made meanwhile"
    assert "the package was built in" in capsys.readouterr().out and out.is_dir()


def test_a_manifest_reaching_the_output_through_a_link_goes_into_the_package(project: Path, tmp_path: Path) -> None:
    out = tmp_path / "out" / "pkg"
    assert _package(out) == 0  # (so the link target exists)
    link = tmp_path / "via"
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(out), str(link))
    else:
        link.symlink_to(out, target_is_directory=True)
    assert _package(out, link / "manifest.json") == 0
    from engine.tooling import export_bundle as _eb

    assert _eb._bundle_problems(out) == []  # still a sealed, unmodified bundle


def test_a_manifest_inside_the_output_still_works(project: Path, tmp_path: Path) -> None:
    out = tmp_path / "out" / "pkg"
    assert _package(out, out / "manifest.json") == 0
    assert json.loads((out / "manifest.json").read_text(encoding="utf-8"))["schema_version"] == 1


def test_a_failed_build_writes_no_manifest_and_keeps_the_old_one(
        project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manifest = tmp_path / "neighbour" / "m.json"
    previous = _own_manifest(tmp_path / "pkg")  # (this package's own, then made different from what a build writes)
    previous["included_files"] = ["engine/old.py"]
    previous["checks"] = {**previous["checks"], "file_count": 1}
    manifest.parent.mkdir()
    manifest.write_text(json.dumps(previous), encoding="utf-8")
    old = manifest.read_bytes()

    def failing(*args: object, **kwargs: object) -> object:
        raise OSError("disk full (injected)")

    monkeypatch.setattr(eb, "seal_bundle", failing)  # (fails after the build wrote its manifest)
    assert _package(tmp_path / "pkg", manifest) == 1
    assert manifest.read_bytes() == old
    fresh = tmp_path / "neighbour" / "fresh.json"
    assert _package(tmp_path / "pkg2", fresh) == 1
    assert not fresh.exists()


def test_the_default_manifest_is_still_written_into_the_package(project: Path, tmp_path: Path) -> None:
    out = tmp_path / "out" / "pkg"
    assert _package(out) == 0
    assert json.loads((out / "manifest.json").read_text(encoding="utf-8"))["created_by"] == "mesh_cli package-player"


def _repo(root: Path) -> Path:
    for rel, text in {"engine/__init__.py": "", "engine/runtime.py": "A = 1\n", "engine/editor/tool.py": "",
                      "mesh_cli/__init__.py": "", DEFAULT_SMOKE_SCENE: "{}\n"}.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    return root


def test_another_repos_in_package_manifest_is_refused_and_stays_sealed(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repos = {name: _repo(tmp_path / name) for name in ("a", "b")}
    roots = {"current": repos["b"]}
    monkeypatch.setattr(pp, "_resolve_repo_root", lambda start: roots["current"])
    monkeypatch.chdir(repos["b"])
    assert int(main(["package-player", "--out", "dist/pkg"])) == 0
    theirs = repos["b"] / "dist" / "pkg" / "manifest.json"
    before = theirs.read_bytes()
    roots["current"] = repos["a"]
    monkeypatch.chdir(repos["a"])
    assert int(main(["package-player", "--out", "dist/pkg", "--manifest", str(theirs)])) == 1
    assert theirs.read_bytes() == before and "sealed package" in capsys.readouterr().out
    roots["current"] = repos["b"]
    monkeypatch.chdir(repos["b"])
    assert int(main(["package-player", "--out", "dist/pkg"])) == 0  # (still a sealed bundle: the rebuild replaces it)


@pytest.mark.parametrize("name", [".pkg~new/x/m.json", ".pkg~old/m.json", ".pkg~export.json", ".pkg~export.json.tmp"])
def test_a_manifest_inside_this_runs_working_files_is_refused_up_front(
        name: str, project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "out" / "pkg"
    out.parent.mkdir()
    target = out.parent / name
    assert _package(out, target) == 1
    assert not target.exists() and not out.exists()
    assert "working files" in capsys.readouterr().out


def test_deeply_nested_json_is_refused_without_a_traceback(project: Path, tmp_path: Path) -> None:
    target = tmp_path / "deep.json"
    target.write_bytes(b"[" * (1024 * 1024))
    assert _package(tmp_path / "pkg", target) == 1
    assert target.read_bytes() == b"[" * (1024 * 1024) and not (tmp_path / "pkg").exists()


def _sealed_b_then_a_targets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_target: Any) -> tuple[Path, Path, int]:
    """Repo B packages into dist/pkg; repo A is then run with --manifest ``make_target(B's package)``. Returns
    (B's package, the target, A's exit code)."""
    repos = {name: _repo(tmp_path / name) for name in ("a", "b")}
    current = {"root": repos["b"]}
    monkeypatch.setattr(pp, "_resolve_repo_root", lambda start: current["root"])
    monkeypatch.chdir(repos["b"])
    assert int(main(["package-player", "--out", "dist/pkg"])) == 0
    pkg = repos["b"] / "dist" / "pkg"
    target = make_target(pkg)
    current["root"] = repos["a"]
    monkeypatch.chdir(repos["a"])
    return pkg, target, int(main(["package-player", "--out", "dist/pkg", "--manifest", str(target)]))


def _assert_b_untouched_and_rebuilds(pkg: Path, before: dict[str, bytes], monkeypatch: pytest.MonkeyPatch) -> None:
    assert {p.relative_to(pkg).as_posix(): p.read_bytes() for p in pkg.rglob("*") if p.is_file()} == before
    monkeypatch.chdir(pkg.parents[1])
    monkeypatch.setattr(pp, "_resolve_repo_root", lambda start: pkg.parents[1])
    assert int(main(["package-player", "--out", "dist/pkg"])) == 0  # (still sealed: replaced, not refused)


@pytest.mark.parametrize("sub", ["engine/m.json", "newdir/m.json", "scenes/a/b/m.json"])
def test_a_manifest_deeper_inside_another_sealed_package_is_refused(
        sub: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    def snapshot(pkg: Path) -> Path:
        snapshots.append({p.relative_to(pkg).as_posix(): p.read_bytes() for p in pkg.rglob("*") if p.is_file()})
        return pkg / sub

    snapshots: list[dict[str, bytes]] = []
    pkg, target, rc = _sealed_b_then_a_targets(tmp_path, monkeypatch, snapshot)
    assert rc == 1 and not target.exists() and "sealed package" in capsys.readouterr().out
    _assert_b_untouched_and_rebuilds(pkg, snapshots[0], monkeypatch)


def test_a_junction_into_another_sealed_packages_subfolder_is_refused(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    snapshots: list[dict[str, bytes]] = []

    def via_link(pkg: Path) -> Path:
        snapshots.append({p.relative_to(pkg).as_posix(): p.read_bytes() for p in pkg.rglob("*") if p.is_file()})
        link = tmp_path / "elsewhere"
        if sys.platform == "win32":
            import _winapi

            _winapi.CreateJunction(str(pkg / "engine"), str(link))
        else:
            link.symlink_to(pkg / "engine", target_is_directory=True)
        return link / "m.json"

    pkg, target, rc = _sealed_b_then_a_targets(tmp_path, monkeypatch, via_link)
    assert rc == 1 and "sealed package" in capsys.readouterr().out
    _assert_b_untouched_and_rebuilds(pkg, snapshots[0], monkeypatch)


SNAPSHOT = {"schema_version": 1, "ok": True, "counts": {"errors": 0, "warnings": 0, "info": 0}, "diagnostics": [],
            "context": {}}


@pytest.fixture
def smoke_runs(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """The smoke run, standing in: like the real one (engine.runtime_only) it writes over whatever is at the path."""
    written: list[Path] = []

    def run(package_dir: Path, *, diagnostics_artifact: str | None) -> tuple[bool, int]:
        written.append(package_dir / (diagnostics_artifact or "runtime_diagnostics_snapshot.json"))
        written[-1].write_text(json.dumps(SNAPSHOT), encoding="utf-8")
        return True, 0

    monkeypatch.setattr(pp, "_run_packaged_runtime_smoke", run)
    return written


def _smoke(out: Path, artifact: Path | str) -> int:
    return int(main(["package-player", "--out", str(out), "--smoke", "--diagnostics-artifact", str(artifact)]))


@pytest.mark.parametrize("theirs", [b'{"user": "data"}\n', b"not json", json.dumps({**SNAPSHOT, "note": "mine"}).encode()])
def test_diagnostics_never_go_over_a_file_that_isnt_an_earlier_snapshot(
        project: Path, tmp_path: Path, smoke_runs: list[Path], capsys: pytest.CaptureFixture[str], theirs: bytes) -> None:
    """#856: the smoke run wrote over it, during the build, whatever became of the build."""
    important = tmp_path / "important.json"
    important.write_bytes(theirs)
    out = tmp_path / "out" / "pkg"
    assert _smoke(out, important) == 1
    assert important.read_bytes() == theirs and smoke_runs == [] and not out.parent.exists()
    assert "nothing was changed" in capsys.readouterr().out


def test_diagnostics_go_to_a_new_file_over_an_earlier_snapshot_or_into_the_package(
        project: Path, tmp_path: Path, smoke_runs: list[Path]) -> None:
    out, outside = tmp_path / "out" / "pkg", tmp_path / "snapshot.json"
    assert _smoke(out, outside) == _smoke(out, outside) == 0 and json.loads(outside.read_text(encoding="utf-8")) == SNAPSHOT
    for inside in (str(out / "d.json"), "e.json"):
        assert _smoke(out, inside) == 0 and (out / Path(inside).name).is_file()


def test_diagnostics_never_leave_the_package_by_a_relative_path_or_enter_another(
        project: Path, tmp_path: Path, smoke_runs: list[Path]) -> None:
    out, other = tmp_path / "out" / "pkg", tmp_path / "other"
    assert _package(other) == 0
    before = sorted(p.name for p in other.iterdir())
    assert _smoke(out, "../../e.json") == _smoke(out, other / "d.json") == 1
    assert sorted(p.name for p in other.iterdir()) == before and smoke_runs == [] and not out.exists()


def test_a_file_that_appears_during_the_build_is_kept(project: Path, tmp_path: Path, smoke_runs: list[Path],
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    out, late = tmp_path / "out" / "pkg", tmp_path / "late.json"
    payload = pp.build_manifest_payload

    def slow(**kwargs: Any) -> dict[str, Any]:
        late.write_bytes(b"theirs")
        return payload(**kwargs)

    monkeypatch.setattr(pp, "build_manifest_payload", slow)
    assert _smoke(out, late) == 1 and late.read_bytes() == b"theirs" and smoke_runs == [] and not out.exists()
