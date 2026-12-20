"""No silent except-pass, and no new unmarked ``except Exception`` envelope, in the verify pipeline, the 2D lighting
manager and the HUD.

The grandfathered handlers are named by where they are, not by line number (TD3-T3e): an envelope by the swallow tag it
logs (``_log_swallow("VSTP-001", ...)``), the function around it and, in the verify pipeline, the step whose row its try
reports; the one silent pass by its method and exception type. A handler may move lines (or, in
``mesh_cli/verify_steps/``, between the package's modules) and still be recognised; a new one, one more copy of a
grandfathered one, or a grandfathered tag logged from another function or step, fails. The counts are exact: a handler
removed must be removed from its baseline too, so the slack can't let the next broad catch in unreviewed (as the
exception-policy baseline, #886). A tag is an identity, not proof of origin: a new catch in the same step that reuses
its freed tag (the old catch narrowed) still passes, and is a review matter.
"""

import ast
from collections import Counter
from pathlib import Path

import pytest

pytestmark = [pytest.mark.fast]

_REPO_ROOT = Path(__file__).resolve().parents[1]
_VERIFY_STEPS = "mesh_cli/verify_steps/"  # the whole package: a step moved into a new module stays covered
_FILES = ("engine/lighting/__init__.py", "engine/ui_overlays/hud.py")
_APPROVED_LOG_HELPERS = {"_log_swallow", "_log_once_debug", "_log_once_error"}
# (method qualname, handler type) -> how many such silent passes the file may keep.
_BASELINE_SILENT_PASSES: dict[str, Counter[tuple[str, str]]] = {
    _VERIFY_STEPS: Counter(),
    "engine/lighting/__init__.py": Counter({("LightManager._draw_layer_safe", "TypeError"): 1}),
    "engine/ui_overlays/hud.py": Counter(),
}
# (swallow tag, function qualname, step) -> how many unmarked ``except Exception`` envelopes log it there. The verify
# pipeline's 31 are its step isolations, one per step but web-smoke (whose catch is narrow); VSTP-008 is logged by two
# steps, told apart by their step. hud.py has none: its old line pins (62, 156) named no handler.
_Envelope = tuple[str | None, str, str | None]
_PIPELINE_STEP_TAGS = (
    ("VSTP-001", "verify-demo"), ("VSTP-002", "verify-replays"), ("VSTP-003", "verify-strict"),
    ("VSTP-004", "mypy-gate"), ("VSTP-006", "mypy-baseline-guard"), ("VSTP-008", "ruff-gate"),
    ("VSTP-007", "mypy-island"), ("VSTP-008", "exception-budget-guard"), ("VSTP-044", "swallow-scan-gate"),
    ("VSTP-045", "exception-policy-scan"), ("VSTP-009", "pytest-fast"), ("VSTP-010", "pytest-fast-duration-guard"),
    ("VSTP-012", "runtime-player-smoke"), ("VSTP-013", "player-package-gate"), ("VSTP-014", "perf-baseline-compare"),
    ("VSTP-016", "world-progression-check"), ("VSTP-017", "spawn-placeholder-safety"), ("VSTP-021", "stamp-audit"),
    ("VSTP-025", "brush-audit"), ("VSTP-028", "macro-audit"), ("VSTP-032", "room-audit"),
    ("VSTP-033", "encounter-set-uniqueness"), ("VSTP-034", "encounter-set-variety"),
    ("VSTP-035", "prefab-lint-overrides"), ("VSTP-036", "encounter-coverage"), ("VSTP-037", "encounter-coverage-matrix"),
    ("VSTP-038", "doctor-assets"), ("VSTP-039", "content-audit"), ("VSTP-040", "encounter-audit"),
    ("VSTP-041", "list-scenes"), ("VSTP-042", "list-worlds"),
)
_LIGHTING_TAGS = (
    ("LGIN-003", "LightManager._end_frame"), ("LGIN-004", "LightManager._end_frame"),
    ("LGIN-005", "LightManager._end_frame"), ("LGIN-006", "LightManager._end_frame"),
    ("LGIN-007", "LightManager._end_frame"), ("LGIN-009", "LightManager._end_frame"),
    ("LGIN-010", "LightManager._end_frame"), ("LGIN-011", "LightManager._end_frame"),
    ("LGIN-018", "LightManager._create_layer"), ("LGIN-023", "LightManager._add_light"),
    ("LGIN-025", "LightManager._add_occluder"), ("LGIN-027", "LightManager._rebuild_layer"),
)
_BASELINE_EXCEPTION_ENVELOPES: dict[str, Counter[_Envelope]] = {
    _VERIFY_STEPS: Counter((tag, "run_verify_steps", step) for tag, step in _PIPELINE_STEP_TAGS),
    "engine/lighting/__init__.py": Counter((tag, qualname, None) for tag, qualname in _LIGHTING_TAGS),
    "engine/ui_overlays/hud.py": Counter(),
}


def _targets() -> dict[str, list[Path]]:
    """Baseline key -> the files it covers (read at call time, so a new module in the package is covered)."""
    targets = {_VERIFY_STEPS: sorted((_REPO_ROOT / _VERIFY_STEPS).glob("*.py"))}
    targets.update({rel: [_REPO_ROOT / rel] for rel in _FILES})
    return targets


def _handlers(tree: ast.AST) -> list[tuple[str, str | None, ast.ExceptHandler]]:
    """Every except handler, with the qualname of the function or class around it ("" at module level) and the step
    its try reports (see _reported_step)."""
    found: list[tuple[str, str | None, ast.ExceptHandler]] = []

    def walk(node: ast.AST, qualname: str) -> None:
        for _field, value in ast.iter_fields(node):
            block = value if isinstance(value, list) else [value]
            for index, child in enumerate(block):
                if not isinstance(child, ast.AST):
                    continue
                inner = qualname
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    inner = f"{qualname}.{child.name}" if qualname else child.name
                if isinstance(child, (ast.Try, ast.TryStar)):
                    step = _reported_step(block[index:])
                    found.extend((qualname, step, handler) for handler in child.handlers)
                walk(child, inner)

    walk(tree, "")
    return found


def _reported_step(statements: list[ast.AST]) -> str | None:
    """The step a try block reports: the first ``_add_step("<step>", ...)`` in the try, or after it in the same block
    (the verify pipeline's step blocks); None where there is none."""
    for statement in statements:
        for call in _iter_calls(statement):
            first = call.args[0] if call.args else None
            if _call_name(call) == "_add_step" and isinstance(first, ast.Constant) and isinstance(first.value, str):
                return first.value
    return None


def _iter_calls(node: ast.AST) -> list[ast.Call]:
    return [child for child in ast.walk(node) if isinstance(child, ast.Call)]


def _call_name(call: ast.Call) -> str | None:
    func = call.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _approved_log_calls(handler: ast.ExceptHandler) -> list[ast.Call]:
    return [call for stmt in handler.body for call in _iter_calls(stmt) if _call_name(call) in _APPROVED_LOG_HELPERS]


def _swallow_tag(handler: ast.ExceptHandler) -> str | None:
    """The constant tag of the handler's first approved log call; None without one (or with a computed tag)."""
    calls = _approved_log_calls(handler)
    if not calls or not calls[0].args:
        return None
    first = calls[0].args[0]
    return first.value if isinstance(first, ast.Constant) and isinstance(first.value, str) else None


def _matches_forbidden_silent_type(handler: ast.ExceptHandler) -> bool:
    if handler.type is None:
        return True
    if isinstance(handler.type, ast.Name):
        return handler.type.id in {"Exception", "TypeError", "ValueError"}
    if isinstance(handler.type, ast.Tuple):
        names = {elt.id for elt in handler.type.elts if isinstance(elt, ast.Name)}
        return bool(names & {"Exception", "TypeError", "ValueError"})
    return False


def _is_forbidden_silent_handler(handler: ast.ExceptHandler) -> bool:
    if not any(isinstance(stmt, ast.Pass) for stmt in handler.body):
        return False
    if not _matches_forbidden_silent_type(handler):
        return False
    return not _approved_log_calls(handler)


def _is_exception_envelope(handler: ast.ExceptHandler) -> bool:
    return isinstance(handler.type, ast.Name) and handler.type.id == "Exception"


def _has_envelope_marker(lines: list[str], lineno: int) -> bool:
    for candidate in (lineno - 1, lineno - 2):
        if 0 <= candidate < len(lines) and "EXC_ENVELOPE: runtime-dependent" in lines[candidate]:
            return True
    return False


def _compare(key: str, found: Counter, sites: dict, baseline: Counter, what: str) -> list[str]:
    """Each identity found more often than its baseline (new, or another copy) names its sites; each found less often
    asks for the baseline to be lowered."""
    failures: list[str] = []
    for identity in sorted(set(found) | set(baseline), key=repr):
        have, allowed = found[identity], baseline[identity]
        if have > allowed:
            failures.append(f"{key}: {what} {identity!r} x{have} (baseline {allowed}) at {', '.join(sites[identity])}")
        elif have < allowed:
            failures.append(f"{key}: {what} {identity!r} x{have}, baseline {allowed}: lower the baseline in this test")
    return failures


def test_pipeline_lighting_and_hud_have_no_except_pass_blocks() -> None:
    failures: list[str] = []

    for key, paths in _targets().items():
        found: Counter[tuple[str, str]] = Counter()
        sites: dict[tuple[str, str], list[str]] = {}
        for path in paths:
            rel = path.relative_to(_REPO_ROOT).as_posix()
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
            for qualname, _step, node in _handlers(tree):
                if _is_forbidden_silent_handler(node):
                    identity = (qualname, ast.unparse(node.type) if node.type is not None else "<bare>")
                    found[identity] += 1
                    sites.setdefault(identity, []).append(f"{rel}:{node.lineno}")
        failures += _compare(key, found, sites, _BASELINE_SILENT_PASSES[key], "except-pass block (forbidden)")

    assert not failures, "Silent except-pass contract violations:\n" + "\n".join(failures)


def test_pipeline_lighting_and_hud_new_exception_envelopes_require_marker() -> None:
    failures: list[str] = []

    for key, paths in _targets().items():
        found: Counter[_Envelope] = Counter()
        sites: dict[_Envelope, list[str]] = {}
        for path in paths:
            rel = path.relative_to(_REPO_ROOT).as_posix()
            lines = path.read_text(encoding="utf-8").splitlines()
            tree = ast.parse("\n".join(lines) + "\n", filename=rel)
            for qualname, step, node in _handlers(tree):
                if not _is_exception_envelope(node) or _has_envelope_marker(lines, node.lineno):
                    continue
                identity = (_swallow_tag(node), qualname, step)
                found[identity] += 1
                sites.setdefault(identity, []).append(f"{rel}:{node.lineno}")
        failures += _compare(key, found, sites, _BASELINE_EXCEPTION_ENVELOPES[key],
                             "unmarked except Exception (new ones need '# EXC_ENVELOPE: runtime-dependent'), (tag, function, step)")

    assert not failures, "Broad exception envelope ratchet violations:\n" + "\n".join(failures)
