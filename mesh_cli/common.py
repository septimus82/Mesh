"""How CLI commands print JSON: one-line errors, repo-relative paths and LF newlines on stdout."""

from __future__ import annotations

import sys
from pathlib import Path

from engine.swallowed_exceptions import _log_swallow


def _configure_stdout_newline_for_json() -> None:
    """Force LF newlines on stdout for byte-stable JSON output across platforms."""
    try:
        reconfigure = getattr(sys.stdout, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(newline="\n")
    except Exception:
        _log_swallow("LEGI-001", "mesh_cli.legacy_impl blanket exception fallback")
        return


def _single_line_error(text: str) -> str:
    raw = str(text or "")
    raw = raw.replace("\r\n", "\n").replace("\r", "\n")
    raw = " ".join(raw.split())
    return raw


def _normalize_path_for_json(path: Path | str, *, repo_root: Path | None = None) -> str:
    p = Path(path) if not isinstance(path, Path) else path
    if repo_root is not None and not p.is_absolute():
        p = Path(repo_root) / p
    try:
        p = p.resolve()
    except Exception:
        _log_swallow("LEGI-002", "mesh_cli.legacy_impl blanket exception fallback")
        pass

    root = repo_root
    if root is not None:
        try:
            root = Path(root).resolve()
        except Exception:
            _log_swallow("LEGI-003", "mesh_cli.legacy_impl blanket exception fallback")
            root = Path(root)
        try:
            return p.relative_to(root).as_posix()
        except Exception:
            _log_swallow("LEGI-004", "mesh_cli.legacy_impl blanket exception fallback")
            pass
    return p.as_posix()
