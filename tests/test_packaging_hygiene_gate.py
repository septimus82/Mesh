"""Fast CI gate: fail if caches, venvs or build output could reach a commit or a package.

This test catches accidental packaging of caches, venv, or build artifacts. CI itself makes some of them before
the tests run (``pip install -e .`` writes ``*.egg-info``, ``compileall`` writes ``__pycache__``, the mypy cache is
restored), so one merely existing is not the hazard: one git would take in is (tracked, or present and not
ignored). Where git can't tell (no checkout, no git), existing at all fails, as before.

By default these tests are skipped unless:
- Running with pytest -m packaging_hygiene
- CI environment variable is set (CI=true, GITHUB_ACTIONS=true, etc.)
- --packaging-strict flag is passed

This allows local dev machines to have caches while still catching issues in CI.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

# Skip unless in CI or explicitly requested
_IN_CI = any(
    os.environ.get(var) in ("true", "1", "yes")
    for var in ("CI", "GITHUB_ACTIONS", "GITLAB_CI", "CIRCLECI", "TRAVIS")
)

_skip_unless_ci = pytest.mark.skipif(
    not _IN_CI,
    reason="Packaging hygiene checks skipped locally (run with CI=true or -m packaging_hygiene)",
)


# Forbidden directories that should never exist in a clean workspace tree
# during CI packaging. These may exist locally but should never be committed
# or packaged.
FORBIDDEN_WORKSPACE_DIRS: tuple[str, ...] = (
    ".venv",
    "venv",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "dist",
    "build",
    ".codex_tmp",
)

# Files that indicate packaging contamination
FORBIDDEN_ROOT_FILES: tuple[str, ...] = (
    "final.patch",
    "final.files.txt",
    "context.json",
)

# Suffixes that should never appear in tracked files
FORBIDDEN_SUFFIXES: tuple[str, ...] = (
    ".pyc",
    ".pyo",
    ".pyd",
    ".exe",
    ".dll",
    ".dylib",
    ".so",
)


def _get_repo_root() -> Path:
    """Return repo root (parent of tests/)."""
    return Path(__file__).resolve().parent.parent


def _git_would_take(repo_root: Path, rel_paths: list[str]) -> list[str]:
    """Those of ``rel_paths`` (existing, relative to the repo) git would commit: tracked, or not ignored.
    Where git can't tell (no checkout, no git), all of them. Two git calls for all paths (one pair per path cost ~2.5 s
    on a CI runner, where compileall leaves a __pycache__ in every package)."""
    if not rel_paths:
        return []
    try:
        # (git reads and writes paths as UTF-8, whatever the locale code page)
        tracked = subprocess.run(["git", "ls-files", "-z", "--", *rel_paths], cwd=repo_root, capture_output=True,
                                 encoding="utf-8")
        ignored = subprocess.run(["git", "check-ignore", "-z", "--stdin"], cwd=repo_root, capture_output=True,
                                 encoding="utf-8", input="".join(f"{rel}\0" for rel in rel_paths))
    except OSError:
        return list(rel_paths)
    if tracked.returncode != 0 or ignored.returncode not in (0, 1):  # not a git checkout
        return list(rel_paths)
    tracked_files = [f for f in tracked.stdout.split("\0") if f]
    ignored_paths = {p for p in ignored.stdout.split("\0") if p}
    return [rel for rel in rel_paths
            if any(f == rel or f.startswith(rel + "/") for f in tracked_files) or rel not in ignored_paths]


@pytest.mark.fast
@pytest.mark.packaging_hygiene
@_skip_unless_ci
def test_no_forbidden_directories_in_workspace() -> None:
    """Fail if forbidden cache/build directories exist in workspace.

    This prevents accidental packaging of .venv, __pycache__, dist, etc.
    """
    repo_root = _get_repo_root()
    found: list[str] = []

    for dirname in FORBIDDEN_WORKSPACE_DIRS:
        path = repo_root / dirname
        if path.exists():
            found.append(dirname)
    found = _git_would_take(repo_root, found)

    if found:
        msg = (
            "Forbidden directories exist in workspace (remove before packaging):\n"
            + "\n".join(f"  - {d}/" for d in sorted(found))
        )
        pytest.fail(msg)


@pytest.mark.fast
def test_no_forbidden_root_files_tracked() -> None:
    """Fail if packaging contamination files exist at repo root."""
    repo_root = _get_repo_root()
    found: list[str] = []

    for filename in FORBIDDEN_ROOT_FILES:
        path = repo_root / filename
        if path.exists():
            found.append(filename)

    if found:
        msg = (
            "Forbidden files exist at repo root (remove before packaging):\n"
            + "\n".join(f"  - {f}" for f in sorted(found))
        )
        pytest.fail(msg)


@pytest.mark.fast
@pytest.mark.packaging_hygiene
@_skip_unless_ci
def test_no_pycache_dirs_in_source_tree() -> None:
    """Fail if any __pycache__ directories exist in engine/ or mesh_cli/.

    These should be in .gitignore but this gate catches leaks.
    """
    repo_root = _get_repo_root()
    found: list[str] = []

    for search_dir in ("engine", "mesh_cli", "tooling"):
        base = repo_root / search_dir
        if not base.exists():
            continue
        for root, dirs, _files in os.walk(base):
            if "__pycache__" in dirs:
                rel_path = Path(root).relative_to(repo_root) / "__pycache__"
                found.append(rel_path.as_posix())
                # Don't recurse into __pycache__
                dirs.remove("__pycache__")
    found = _git_would_take(repo_root, found)

    # Limit output to first 10 to avoid huge failure messages
    if found:
        sample = found[:10]
        msg = (
            f"Found {len(found)} __pycache__ directories in source tree "
            "(should be in .gitignore):\n"
            + "\n".join(f"  - {p}/" for p in sample)
        )
        if len(found) > 10:
            msg += f"\n  ... and {len(found) - 10} more"
        pytest.fail(msg)


@pytest.mark.fast
@pytest.mark.packaging_hygiene
@_skip_unless_ci
def test_no_egg_info_directories() -> None:
    """Fail if *.egg-info directories exist at repo root."""
    repo_root = _get_repo_root()
    found: list[str] = []

    for item in repo_root.iterdir():
        if item.is_dir() and item.name.endswith(".egg-info"):
            found.append(item.name)
    found = _git_would_take(repo_root, found)

    if found:
        msg = (
            "Found .egg-info directories (remove before packaging):\n"
            + "\n".join(f"  - {d}/" for d in sorted(found))
        )
        pytest.fail(msg)



@pytest.mark.integration
def test_git_would_take_tells_tracked_ignored_and_untracked_apart(tmp_path: Path) -> None:
    """_git_would_take's verdict per path (it asks git once for all of them): a tracked __pycache__ (even an ignored
    one, also under a non-ASCII folder name) and one present but not ignored are taken; an ignored untracked one is
    not; outside a checkout, every path is."""
    def git(*args: str) -> None:
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=tmp_path, check=True,
                       capture_output=True)

    git("init", "-q")
    (tmp_path / ".gitignore").write_text("__pycache__/\n!untracked/__pycache__/\n", encoding="utf-8")
    for folder in ("ignored", "tracked", "untracked", "caf\u00e9"):
        (tmp_path / folder / "__pycache__").mkdir(parents=True)
        (tmp_path / folder / "__pycache__" / "m.pyc").write_bytes(b"x")
    git("add", ".gitignore")
    git("add", "-f", "tracked/__pycache__/m.pyc", "caf\u00e9/__pycache__/m.pyc")
    git("commit", "-q", "-m", "fixture")
    paths = ["ignored/__pycache__", "tracked/__pycache__", "untracked/__pycache__", "caf\u00e9/__pycache__"]
    assert _git_would_take(tmp_path, paths) == ["tracked/__pycache__", "untracked/__pycache__", "caf\u00e9/__pycache__"]
    assert _git_would_take(tmp_path, paths[:1]) == []
    assert _git_would_take(tmp_path, []) == []
    (tmp_path / ".git").rename(tmp_path / "not-git")
    assert _git_would_take(tmp_path, paths) == paths
