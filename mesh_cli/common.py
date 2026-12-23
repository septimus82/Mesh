"""How CLI commands print JSON: one-line errors, repo-relative paths and LF newlines on stdout."""

from __future__ import annotations

import sys

from engine.log_utils import single_line_error as _single_line_error
from engine.path_norm import normalize_path_for_json as _normalize_path_for_json
from engine.swallowed_exceptions import _log_swallow

__all__ = ["_configure_stdout_newline_for_json", "_normalize_path_for_json", "_parse_bool", "_single_line_error"]


def _configure_stdout_newline_for_json() -> None:
    """Force LF newlines on stdout for byte-stable JSON output across platforms."""
    try:
        reconfigure = getattr(sys.stdout, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(newline="\n")
    except Exception:
        _log_swallow("CLIC-001", "stdout can't be switched to LF newlines")
        return


def _parse_bool(value: object, *, default: bool | None = None) -> bool | None:
    """A yes/no option's value ("yes", "off", "1", ...). None or an unknown word: ``default``."""
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    return default
