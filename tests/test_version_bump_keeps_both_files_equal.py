"""engine/version.py and pyproject.toml state one version: every command that writes it changes both, and one that fails
puts both back (`mesh version bump` changed the first only, `mesh version-bump --to` the second)."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

import pytest

import mesh_cli
from mesh_cli import version_bump

pytestmark = pytest.mark.fast
LINE_ENDS = pytest.mark.parametrize("line_end", [b"\n", b"\r\n"], ids=["LF", "CRLF"])


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "engine").mkdir()
    (tmp_path / "engine" / "version.py").write_text('ENGINE_VERSION = "1.2.3"\n', encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "mesh-engine"\nversion = "1.2.3"\n', encoding="utf-8")
    monkeypatch.setattr(version_bump, "get_version_file_path", lambda: tmp_path / "engine" / "version.py")
    monkeypatch.setattr("engine.version_info.get_version_file_path", lambda: tmp_path / "engine" / "version.py")
    monkeypatch.setattr(version_bump, "_repo_root_from_module", lambda: tmp_path)
    monkeypatch.setattr(version_bump, "_run_cmd", lambda args, **_kw: subprocess.CompletedProcess(args, 0, "", ""))
    # A release also asks git about the real checkout, for its notes and its reports (8 processes a release): not asked for.
    monkeypatch.setattr("mesh_cli.release_notes._run_git", lambda _args: None)
    monkeypatch.setattr("engine.version_info.run_git", lambda *_args: None)
    return tmp_path


def _bytes(root: Path) -> list[bytes]:
    return [(root / name).read_bytes() for name in ("engine/version.py", "pyproject.toml")]


def _with_line_ends(root: Path, line_end: bytes) -> list[bytes]:
    for name in ("engine/version.py", "pyproject.toml"):
        path = root / name
        path.write_bytes(line_end.join(path.read_bytes().splitlines()) + line_end)
    return _bytes(root)


def _stated(root: Path) -> tuple[str, ...]:
    return tuple(re.findall(r'"(\d+\.\d+\.\d+)"', (root / name).read_text(encoding="utf-8"))[0]
                 for name in ("engine/version.py", "pyproject.toml"))


@pytest.mark.parametrize(("argv", "expected"), [
    (["version", "bump", "minor"], "1.3.0"),
    (["version", "bump", "minor", "--dry-run"], "1.2.3"),
    (["version-bump", "--to", "1.9.0"], "1.9.0"),
    (["version-bump", "--to", "1.9.0", "--dry-run"], "1.2.3"),
])
def test_both_files_state_the_new_version(checkout: Path, argv: list[str], expected: str) -> None:
    assert mesh_cli.main(argv) == 0
    assert _stated(checkout) == (expected, expected)


def test_a_pyproject_it_cannot_change_leaves_both_alone(checkout: Path) -> None:
    (checkout / "pyproject.toml").write_text('[project]\nname = "mesh-engine"\n[tool]\nversion = "1.2.3"\n', encoding="utf-8")
    assert mesh_cli.main(["version", "bump", "patch"]) == 1
    assert _stated(checkout) == ("1.2.3", "1.2.3")


@LINE_ENDS
@pytest.mark.parametrize(("argv", "locked", "code"), [
    (["version", "bump", "patch"], "pyproject.toml", 1),
    (["version-bump", "--to", "1.9.0"], "engine/version.py", 2),
])
def test_a_second_file_it_cannot_write_puts_the_first_back(checkout: Path, monkeypatch: pytest.MonkeyPatch,
                                                           argv: list[str], locked: str, code: int,
                                                           line_end: bytes) -> None:
    """The disk is full after a part of the second file's new text: both files are as they were, byte for byte."""
    before = _with_line_ends(checkout, line_end)
    opened = Path.open

    def fills_up(self: Path, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        handle = opened(self, mode, *args, **kwargs)
        if Path(locked).name in self.name and handle.writable():
            write = handle.write

            def part(text: str) -> int:
                write(text[: len(text) // 3])
                raise OSError(28, "No space left on device")

            handle.write = part
        return handle

    monkeypatch.setattr(Path, "open", fills_up)
    assert mesh_cli.main(argv) == code
    assert _bytes(checkout) == before
    assert not list(checkout.rglob("*.tmp"))


@LINE_ENDS
@pytest.mark.parametrize("argv", [["version", "bump", "minor"], ["version-bump", "--to", "1.3.0"]], ids=["bump", "to"])
def test_each_file_keeps_its_line_ends(checkout: Path, argv: list[str], line_end: bytes) -> None:
    before = _with_line_ends(checkout, line_end)
    assert mesh_cli.main(argv) == 0
    assert _bytes(checkout) == [text.replace(b"1.2.3", b"1.3.0") for text in before]


def test_a_games_own_pyproject_beside_a_copied_engine_is_left_alone(checkout: Path) -> None:
    (checkout / "pyproject.toml").write_text('[project]\nname = "my-game"\nversion = "7.0.0"\n', encoding="utf-8")
    assert mesh_cli.main(["version", "bump", "patch"]) == 0
    assert _stated(checkout) == ("1.2.4", "7.0.0")


@LINE_ENDS
@pytest.mark.parametrize("command", ["rc", "ship"])
def test_a_failed_release_puts_both_back(checkout: Path, monkeypatch: pytest.MonkeyPatch, command: str,
                                         line_end: bytes) -> None:
    before = _with_line_ends(checkout, line_end)
    during: list[tuple[str, ...]] = []

    def fails(*_args: object, **_kwargs: object) -> int:
        during.append(_stated(checkout))
        return 1

    monkeypatch.setattr("mesh_cli.release._git_available", lambda: False)  # (rc tags the real repository otherwise)
    monkeypatch.setattr("mesh_cli.release._create_local_tag", lambda **_kw: pytest.fail("a test made a real tag"))
    monkeypatch.setattr("mesh_cli.release_bundle.handle", fails)
    out = ["--out", str(checkout / "rc.zip")] if command == "rc" else ["--out-dir", str(checkout / "out")]
    assert mesh_cli.main(["release", command, "--bump", "patch", *out]) == 1
    assert during == [("1.2.4", "1.2.4")]
    assert _bytes(checkout) == before


@pytest.mark.parametrize("how", ["failure", "Ctrl+C"])
@pytest.mark.parametrize("command", ["rc", "ship"])
def test_what_a_person_typed_meanwhile_is_kept(checkout: Path, monkeypatch: pytest.MonkeyPatch, command: str, how: str,
                                               capfd: pytest.CaptureFixture[str]) -> None:
    """Both files were put back whole, over a line added while the bundle was built."""
    pyproject, version = checkout / "pyproject.toml", checkout / "engine" / "version.py"
    version.write_bytes(b'# mine, from before\r\nENGINE_VERSION = "1.2.3"\r\n')
    before = version.read_bytes()

    def stops(*_args: object, **_kwargs: object) -> int:
        with pyproject.open("ab") as f:
            f.write(b"# mine\n")
        if how == "Ctrl+C":
            raise KeyboardInterrupt
        return 1

    monkeypatch.setattr("mesh_cli.release._git_available", lambda: False)  # (rc tags the real repository otherwise)
    monkeypatch.setattr("mesh_cli.release._create_local_tag", lambda **_kw: pytest.fail("a test made a real tag"))
    monkeypatch.setattr("mesh_cli.release_bundle.handle", stops)
    out = ["--out", str(checkout / "rc.zip")] if command == "rc" else ["--out-dir", str(checkout / "out")]
    argv = ["release", command, "--bump", "patch", *out]
    if how == "Ctrl+C":
        with pytest.raises(KeyboardInterrupt):
            mesh_cli.main(argv)
    else:
        assert mesh_cli.main(argv) == 1
    assert version.read_bytes() == before
    assert b'version = "1.2.4"' in pyproject.read_bytes() and pyproject.read_bytes().endswith(b"# mine\n")
    assert f"{pyproject} was changed while the release ran, so it is left as it is: check the version in it" in capfd.readouterr().err


def test_the_files_go_back_before_the_tag(checkout: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """(so a second Ctrl+C leaves as little as can be) A ship that fails after its rc succeeded puts both back too."""
    from mesh_cli import release

    order: list[str] = []
    write = release.write_text_atomic
    monkeypatch.setattr(release, "write_text_atomic", lambda path, *a, **k: (order.append(Path(path).name), write(path, *a, **k)))
    monkeypatch.setattr(release, "_git_run", lambda _args: subprocess.CompletedProcess([], 0, "", ""))
    monkeypatch.setattr(release, "_take_back_tag", lambda run, tag: (order.append(str(tag["name"])), run.tags.pop(tag["name"], None)))
    before = _bytes(checkout)

    def rc(args: Any) -> int:
        args.run.files = version_bump.bump_changes("patch")
        version_bump.bump_version_file(kind="patch")
        args.run.tags["v1.2.4"] = "id"
        raise KeyboardInterrupt

    monkeypatch.setattr(release, "_handle_rc", rc)
    with pytest.raises(KeyboardInterrupt):
        mesh_cli.main(["release", "ship", "--bump", "patch", "--out-dir", str(checkout / "out")])
    assert order[-3:] == ["version.py", "pyproject.toml", "v1.2.4"] and _bytes(checkout) == before
