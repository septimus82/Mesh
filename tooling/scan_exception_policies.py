"""Deterministic scanner for exception-handling policies.

Scans Python source files and reports:
- BLE001 suppression count  (``# noqa: BLE001  # REASON: documented example``)
- Broad-catch count          (``except Exception`` / ``BaseException`` / bare ``except:``, alone or in a tuple)
- Silent broad-catch count   (see "Silent" below)
- Swallow-helper-only count  (broad catches observable only through ``_log_swallow``, which counts every catch, logs
  a tag's first one at WARNING in one line and its traceback at DEBUG; reported, not gated, see TD0 C-02/C-03)

Silent: a broad catch whose body has no ``raise`` and no observable logging call. Observable means
``_log_swallow(...)``, ``logger.exception(...)``, a ``logger.<level>(..., exc_info=True)`` call on one line, or an
inline ``SWALLOW[`` tag, after every DEBUG-level log call has been cut out (``x.debug(...)``, ``debug(...)``,
``level=logging.DEBUG``/``DEBUG``/``10``/``"DEBUG"``, ``logger.log(<DEBUG>, ...)``): at the default INFO level those
reach no one. Other reporting does not count either: ``print`` to stderr, ``diag_add_exception``, appending to an
issues/errors list, or a return code. So these sites count as silent although they report something, for example
``engine/runtime_only/entry.py:90`` (``log_once`` at DEBUG), ``mesh_cli/stamps.py:150``, ``:176``, ``:328``
(``logger.debug``), ``mesh_cli/new_game.py:207`` (stderr ``print`` and return 1) and ``mesh_cli/bundle_verify.py:300``
(appends to the errors/warnings lists). Reclassifying such reporting is a semantics change for TD2 (C-02).

A file that does not parse fails the scan (``UnparseableSourceError``): skipping it would hide its catches.

Usage::

    python -m tooling.scan_exception_policies [--roots engine mesh_cli tooling] \\
        [--artifact artifacts/exception_policy_scan.json]

Exit codes:
    0  scan succeeded (artifact written)
    1  unexpected error
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
from collections import deque
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Regex helpers
# ---------------------------------------------------------------------------

_BLE001_RE = re.compile(r"#\s*noqa:.*\bBLE001\b")
_BLE001_WITH_REASON_RE = re.compile(r"#\s*noqa:.*\bBLE001\b.*#\s*REASON:")

_EXCEPT_PASS_RE = re.compile(
    r"^\s*except\s*(Exception|BaseException)?\s*"
    r"(\s+as\s+\w+)?\s*:\s*"
    r"(pass\s*$|pass\s*#)",
    re.MULTILINE,
)

# Matches ``except Exception``, ``except BaseException``, bare ``except:``
_BROAD_CATCH_RE = re.compile(
    r"^\s*except\s*(Exception|BaseException)?\s*(\s+as\s+\w+)?\s*:",
)

# Patterns that make a broad-catch "observable" (non-silent)
_SWALLOW_LOGGING_RE = re.compile(
    r"""(?x)
      _log_swallow\s*\(                        # helper call
    | logger\.\w+\s*\(.*exc_info\s*=\s*True    # logger.xxx(..., exc_info=True)
    | SWALLOW\[                                 # SWALLOW[TAG] inline
    | logger\.exception\s*\(                    # logger.exception(...)
    """,
)

class UnparseableSourceError(ValueError):
    """A scanned file does not parse, so its exception handlers can't be counted."""


_RAISE_RE = re.compile(r"^\s*raise\b")
_MISSING_BLE001_REASON_SITES_LIMIT = 25
_MISSING_BLE001_REASON_LOG_LIMIT = 5


# ---------------------------------------------------------------------------
# AST-based scanner
# ---------------------------------------------------------------------------

_BROAD_NAMES = ("Exception", "BaseException")


def _is_broad_type(expr: ast.expr) -> bool:
    if isinstance(expr, ast.Tuple):  # ``except (Exception, KeyError):`` is as broad as ``except Exception:``
        return any(_is_broad_type(item) for item in expr.elts)
    if isinstance(expr, ast.Attribute):  # ``builtins.Exception``
        return expr.attr in _BROAD_NAMES
    return isinstance(expr, ast.Name) and expr.id in _BROAD_NAMES


def _handler_is_broad(handler: ast.ExceptHandler) -> bool:
    """Return ``True`` if the handler is a broad catch.

    Broad means: bare ``except:``, or ``Exception`` / ``BaseException`` caught alone or in a tuple.
    """
    return handler.type is None or _is_broad_type(handler.type)


def _handler_kind(handler: ast.ExceptHandler) -> str:
    """Human label for the except clause."""
    if handler.type is None:
        return "bare-except"
    if isinstance(handler.type, ast.Name):
        return f"except-{handler.type.id}"
    return "except-other"


def _statements(root: ast.AST) -> Iterator[ast.AST]:
    """``ast.walk`` limited to statements, except handlers and match cases, in the same order. Handlers and ``raise``
    only occur there and expressions never contain statements, so skipping expressions (most of a tree) loses nothing."""
    todo: deque[ast.AST] = deque([root])
    while todo:
        node = todo.popleft()
        yield node
        todo.extend(child for child in ast.iter_child_nodes(node)
                    if isinstance(child, (ast.stmt, ast.ExceptHandler, ast.match_case)))


def _body_has_raise(body: list[ast.stmt]) -> bool:
    """Check whether the handler body contains a ``raise`` statement."""
    return any(isinstance(node, ast.Raise) for node in _statements(ast.Module(body=body, type_ignores=[])))


def _body_lines(source_lines: list[str], handler: ast.ExceptHandler) -> str:
    """Return the source text of the except-handler body."""
    start = handler.lineno  # 1-based; body starts after ``except ...:``
    end = handler.end_lineno or start
    return "\n".join(source_lines[start:end])  # start is already past the except line


def _call_name(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return call.func.id if isinstance(call.func, ast.Name) else None


def _is_debug_level(expr: ast.expr) -> bool:
    """``logging.DEBUG``, ``DEBUG`` (imported), ``10`` or ``"DEBUG"``."""
    if isinstance(expr, ast.Attribute):
        return expr.attr == "DEBUG"
    if isinstance(expr, ast.Name):
        return expr.id == "DEBUG"
    return isinstance(expr, ast.Constant) and expr.value in (10, "DEBUG") and not isinstance(expr.value, bool)


def _is_debug_log(node: ast.AST) -> bool:
    """``x.debug(...)`` or ``debug(...)``, or a call given a DEBUG level as ``level=`` (``log_once(...,
    level=logging.DEBUG)``) or as ``log``'s first argument (``logger.log(10, ...)``). At the default INFO level it
    reaches no one."""
    if not isinstance(node, ast.Call):
        return False
    name = _call_name(node)
    if name == "debug":
        return True
    levels = [kw.value for kw in node.keywords if kw.arg == "level"]
    if name == "log" and node.args:
        levels.append(node.args[0])
    return any(_is_debug_level(level) for level in levels)


def _observable_matches(handler: ast.ExceptHandler, source_lines: list[str]) -> list[str]:
    """The observable-handling patterns in the handler body, DEBUG-level log calls cut out first."""
    body_text = _body_lines(source_lines, handler)
    debug_calls = [node for node in ast.walk(ast.Module(body=handler.body, type_ignores=[])) if _is_debug_log(node)]
    if debug_calls:
        source = "\n".join(source_lines)
        for call in debug_calls:  # outer calls first, so a nested one is already gone
            body_text = body_text.replace(ast.get_source_segment(source, call) or "", "", 1)
    return [match.group(0) for match in _SWALLOW_LOGGING_RE.finditer(body_text)]


def _handler_is_silent(
    handler: ast.ExceptHandler,
    source_lines: list[str],
) -> bool:
    """A broad-catch is *silent* if it has no SWALLOW logging and no re-raise. DEBUG-level logs don't count."""
    if _body_has_raise(handler.body):
        return False
    return not _observable_matches(handler, source_lines)


def _handler_is_swallow_helper_only(handler: ast.ExceptHandler, source_lines: list[str]) -> bool:
    """Observable only through ``_log_swallow`` (a DEBUG log plus a counter): not silent, but not seen by default."""
    if _body_has_raise(handler.body):
        return False
    matches = _observable_matches(handler, source_lines)
    return bool(matches) and all(match.startswith("_log_swallow") for match in matches)


# ---------------------------------------------------------------------------
# File scanner
# ---------------------------------------------------------------------------

def _scan_file(
    filepath: Path,
    rel_root: Path,
    seen: Callable[[Path, str, ast.Module], None] | None = None,
) -> dict[str, Any]:
    """Scan a single Python file.  Returns per-file metrics."""
    rel = filepath.relative_to(rel_root).as_posix()
    try:
        raw = filepath.read_text(encoding="utf-8-sig", errors="replace")  # -sig: a BOM made ast.parse fail and hid the file
    except OSError:
        return {
            "file": rel,
            "ble001": 0,
            "ble001_missing_reason": 0,
            "ble001_missing_reason_lines": [],
            "broad": 0,
            "silent": [],
            "swallow_helper_only": 0,
        }

    lines = raw.splitlines()
    ble001_total = 0
    ble001_missing_reason = 0
    ble001_missing_reason_lines: list[int] = []
    for lineno, ln in enumerate(lines, start=1):
        if _BLE001_RE.search(ln):
            ble001_total += 1
            if not _BLE001_WITH_REASON_RE.search(ln):
                ble001_missing_reason += 1
                ble001_missing_reason_lines.append(lineno)

    except_pass_count = len(_EXCEPT_PASS_RE.findall(raw))

    broad_count = 0
    swallow_helper_only = 0
    silent_entries: list[dict[str, Any]] = []

    try:
        tree = ast.parse(raw, filename=str(filepath))
    except SyntaxError as exc:  # its catches can't be counted: a skipped file would hide them (TD1-S5)
        raise UnparseableSourceError(f"{rel}: cannot parse, so its exception handlers can't be counted: {exc}") from exc
    if seen is not None:
        seen(filepath, raw, tree)

    for node in _statements(tree):
        if not isinstance(node, ast.ExceptHandler):
            continue
        if not _handler_is_broad(node):
            continue
        broad_count += 1
        if _handler_is_silent(node, lines):
            silent_entries.append({
                "file": rel,
                "line": node.lineno,
                "kind": _handler_kind(node),
            })
        elif _handler_is_swallow_helper_only(node, lines):
            swallow_helper_only += 1

    return {
        "file": rel,
        "ble001": ble001_total,
        "ble001_missing_reason": ble001_missing_reason,
        "ble001_missing_reason_lines": ble001_missing_reason_lines,
        "except_pass": except_pass_count,
        "broad": broad_count,
        "silent": silent_entries,
        "swallow_helper_only": swallow_helper_only,
    }


def _build_missing_ble001_reason_summary(
    sites: list[tuple[str, int]],
    *,
    limit: int = _MISSING_BLE001_REASON_SITES_LIMIT,
) -> dict[str, Any]:
    ordered_sites = sorted(
        ((str(path), int(line)) for path, line in sites),
        key=lambda item: (item[0], item[1]),
    )
    return {
        "missing_ble001_reason_total": len(ordered_sites),
        "missing_ble001_reason_sites_first": [
            f"{path}:{line}" for path, line in ordered_sites[:limit]
        ],
        "missing_ble001_reason_sites_limit": int(limit),
    }


def _format_missing_ble001_reason_log(
    payload: dict[str, Any],
    *,
    limit: int = _MISSING_BLE001_REASON_LOG_LIMIT,
) -> str:
    total = int(
        payload.get(
            "missing_ble001_reason_total",
            payload.get("ble001_missing_reason_count", 0),
        )
    )
    raw_sites = payload.get("missing_ble001_reason_sites_first")
    sites = [
        str(site).strip()
        for site in raw_sites
        if isinstance(site, str) and str(site).strip()
    ] if isinstance(raw_sites, list) else []
    shown = ", ".join(sites[:limit]) if sites else "none"
    return (
        "[exception-policy-scan] "
        f"missing_ble001_reason_total={total} "
        f"missing_ble001_reason_sites_first[{int(limit)}]={shown}"
    )


# ---------------------------------------------------------------------------
# Aggregate scanner
# ---------------------------------------------------------------------------

def scan(
    roots: list[str],
    repo_root: Path | None = None,
    *,
    seen: Callable[[Path, str, ast.Module], None] | None = None,
) -> dict[str, Any]:
    """Run the full exception-policy scan and return the result dict. ``seen`` is given each file's path, text and tree:
    for a caller that reads them for something else too (parsing them is most of a scan)."""
    if repo_root is None:
        repo_root = Path(__file__).resolve().parents[1]

    all_files: list[Path] = []
    for root_name in sorted(roots):
        root_dir = repo_root / root_name
        if not root_dir.is_dir():
            continue
        for dirpath, _dirnames, filenames in os.walk(root_dir):
            dp = Path(dirpath)
            for fn in sorted(filenames):
                if fn.endswith(".py"):
                    all_files.append(dp / fn)

    # Deterministic order
    all_files.sort(key=lambda p: p.relative_to(repo_root).as_posix())

    total_ble001 = 0
    total_ble001_missing_reason = 0
    total_except_pass = 0
    total_broad = 0
    total_swallow_helper_only = 0
    all_silent: list[dict[str, Any]] = []
    all_ble001_missing_reason_sites: list[tuple[str, int]] = []
    ble001_per_file: dict[str, int] = {}
    ble001_missing_reason_per_file: dict[str, int] = {}
    silent_per_file: dict[str, int] = {}

    for fp in all_files:
        result = _scan_file(fp, repo_root, seen)
        total_ble001 += result["ble001"]
        total_ble001_missing_reason += result["ble001_missing_reason"]
        total_except_pass += result.get("except_pass", 0)
        total_broad += result["broad"]
        total_swallow_helper_only += result["swallow_helper_only"]
        all_silent.extend(result["silent"])
        all_ble001_missing_reason_sites.extend(
            (result["file"], int(line)) for line in result.get("ble001_missing_reason_lines", [])
        )
        if result["ble001"] > 0:
            ble001_per_file[result["file"]] = result["ble001"]
        if result["ble001_missing_reason"] > 0:
            ble001_missing_reason_per_file[result["file"]] = result["ble001_missing_reason"]
        if result["silent"]:
            silent_per_file[result["file"]] = len(result["silent"])

    # Top offenders sorted descending
    ble001_top = sorted(ble001_per_file.items(), key=lambda t: (-t[1], t[0]))
    ble001_missing_reason_top = sorted(ble001_missing_reason_per_file.items(), key=lambda t: (-t[1], t[0]))
    silent_top = sorted(silent_per_file.items(), key=lambda t: (-t[1], t[0]))
    missing_ble001_reason_summary = _build_missing_ble001_reason_summary(all_ble001_missing_reason_sites)

    return {
        "schema_version": 1,
        "ble001_count_total": total_ble001,
        "ble001_missing_reason_count": total_ble001_missing_reason,
        **missing_ble001_reason_summary,
        "except_pass_count_total": total_except_pass,
        "broad_catch_count_total": total_broad,
        "silent_broad_catch_count_total": len(all_silent),
        "swallow_helper_only_count_total": total_swallow_helper_only,
        "top_offenders": {
            "ble001": [{"file": f, "count": c} for f, c in ble001_top[:20]],
            "ble001_missing_reason": [{"file": f, "count": c} for f, c in ble001_missing_reason_top[:20]],
            "silent_broad_catch": [
                {"file": f, "count": c} for f, c in silent_top[:20]
            ],
        },
        "silent_broad_catches": all_silent,
        "files_scanned": len(all_files),
        "roots": sorted(roots),
    }


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Scan exception-handling policies across Python sources.",
    )
    parser.add_argument(
        "--roots",
        nargs="+",
        default=["engine", "mesh_cli", "tooling"],
        help="Top-level directories to scan",
    )
    parser.add_argument(
        "--artifact",
        default="artifacts/exception_policy_scan.json",
        help="Output artifact path",
    )
    args = parser.parse_args(argv)

    repo_root = Path(__file__).resolve().parents[1]
    result = scan(args.roots, repo_root=repo_root)

    artifact_path = repo_root / args.artifact
    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    artifact_path.write_text(
        json.dumps(result, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )

    print(f"[exception-policy-scan] BLE001 total: {result['ble001_count_total']}")
    print(f"[exception-policy-scan] BLE001 missing REASON: {result['ble001_missing_reason_count']}")
    print(f"[exception-policy-scan] broad catches: {result['broad_catch_count_total']}")
    print(
        f"[exception-policy-scan] silent broad catches: "
        f"{result['silent_broad_catch_count_total']}"
    )
    print(
        "[exception-policy-scan] observable only through _log_swallow (DEBUG + counter): "
        f"{result['swallow_helper_only_count_total']}"
    )
    print(f"[exception-policy-scan] artifact: {artifact_path.relative_to(repo_root).as_posix()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
