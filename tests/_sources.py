"""The repository's Python files and their texts, each listed and read once a session. Some fifteen checks look for
something in all of tests/ (about 1,900 files) or engine/ (about 1,100), and each listed and read them for itself. What
they get is a tuple and strings: no test can change them for the next. Not for a file a test writes."""

from __future__ import annotations

import functools
from pathlib import Path


@functools.cache
def python_files(folder: Path) -> tuple[Path, ...]:
    """``sorted(folder.rglob("*.py"))``."""
    return tuple(sorted(folder.rglob("*.py")))


@functools.cache
def text(path: Path) -> str:
    """The file's text, without a byte order mark."""
    return path.read_text(encoding="utf-8-sig")
