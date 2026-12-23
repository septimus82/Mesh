from __future__ import annotations

from pathlib import Path

from engine.swallowed_exceptions import _log_swallow


def normalize_scene_path(value: str) -> str:
    """Normalize scene-path strings for presentation/reporting.

    - Always uses forward slashes.
    - Strips redundant leading "./" segments.
    - Does not perform any filesystem resolution.
    """
    text = str(value or "").strip()
    if not text:
        return text
    text = text.replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return text


def normalize_path_for_json(path: Path | str, *, repo_root: Path | None = None) -> str:
    """``path`` as reports print it: with "/", and relative to ``repo_root`` when it is inside it."""
    p = Path(path)
    if repo_root is not None and not p.is_absolute():
        p = repo_root / p
    try:
        p = p.resolve()
        root = repo_root.resolve() if repo_root is not None else None
    except (OSError, RuntimeError, ValueError):  # (a link loop, a name the system can't have: as it was given)
        _log_swallow("PNRM-001", f"can't resolve {p}")
        root = repo_root
    if root is not None:
        try:
            return p.relative_to(root).as_posix()
        except ValueError:
            _log_swallow("PNRM-002", f"{p} is outside {root}")
    return p.as_posix()
