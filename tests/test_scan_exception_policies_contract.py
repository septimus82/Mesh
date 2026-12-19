"""Contract test for tooling/scan_exception_policies.py.

Verifies:
1. Artifact schema shape   – all expected keys present with correct types.
2. Determinism             – two scans produce identical output.
3. Baseline ratchet fidelity – the baseline file equals the running totals (exact: no slack, TD1-S5).
4. What counts       – tuple catches are broad; a DEBUG-only log is silent; ``_log_swallow`` alone is reported.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytestmark = [pytest.mark.fast]

_REPO_ROOT = Path(__file__).resolve().parent.parent


# ------------------------------------------------------------------
# 1. Schema shape
# ------------------------------------------------------------------

_EXPECTED_KEYS = {
    "schema_version",
    "ble001_count_total",
    "except_pass_count_total",
    "broad_catch_count_total",
    "silent_broad_catch_count_total",
    "swallow_helper_only_count_total",
    "top_offenders",
    "silent_broad_catches",
    "files_scanned",
    "roots",
}


def test_schema_shape(exception_policy_scan: dict) -> None:
    result = exception_policy_scan
    missing = _EXPECTED_KEYS - set(result)
    assert not missing, f"Missing keys in scan result: {sorted(missing)}"

    # Type spot-checks
    assert isinstance(result["schema_version"], int)
    assert isinstance(result["ble001_count_total"], int)
    assert isinstance(result["silent_broad_catch_count_total"], int)
    assert isinstance(result["broad_catch_count_total"], int)
    assert isinstance(result["except_pass_count_total"], int)
    assert isinstance(result["files_scanned"], int)
    assert isinstance(result["roots"], list)
    assert isinstance(result["top_offenders"], dict)
    assert "ble001" in result["top_offenders"]
    assert "silent_broad_catch" in result["top_offenders"]
    assert isinstance(result["silent_broad_catches"], list)

    # Each silent_broad_catch entry has {file, line, kind}
    if result["silent_broad_catches"]:
        entry = result["silent_broad_catches"][0]
        assert "file" in entry
        assert "line" in entry
        assert "kind" in entry


# ------------------------------------------------------------------
# 2. Determinism
# ------------------------------------------------------------------


def test_determinism() -> None:
    # Two independent scans of one package (mesh_cli: nested folders, BLE001 and silent catches): ordering determinism
    # needs no second scan of the whole tree, which costs ~7 s. The whole tree is still scanned in every run, by the
    # session fixture exception_policy_scan (tests/conftest.py; test_schema_shape and test_baseline_matches_scan read
    # it) and by verify-all's exception-policy-scan step (mesh_cli/verify_steps/pipeline.py).
    from tooling.scan_exception_policies import scan

    a = scan(["mesh_cli"], repo_root=_REPO_ROOT)
    b = scan(["mesh_cli"], repo_root=_REPO_ROOT)
    assert a["silent_broad_catches"] and a["top_offenders"]["silent_broad_catch"], "nothing to order"
    # Compare the serialised form to catch ordering differences
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


# ------------------------------------------------------------------
# 3. Baseline fidelity
# ------------------------------------------------------------------

_BASELINE_PATH = _REPO_ROOT / "tooling" / "exception_policy_baseline.json"


def test_baseline_matches_scan(exception_policy_scan: dict) -> None:
    assert _BASELINE_PATH.exists(), "Baseline file missing"
    baseline = json.loads(_BASELINE_PATH.read_text(encoding="utf-8"))
    result = exception_policy_scan

    # Baseline must have the keys we compare against
    assert "ble001_count_total" in baseline
    assert "silent_broad_catch_count_total" in baseline
    assert "silent_broad_catch_max" in baseline, "baseline missing silent_broad_catch_max"

    # silent_broad_catch_max must be >= silent_broad_catch_count_total
    assert baseline["silent_broad_catch_max"] >= baseline["silent_broad_catch_count_total"], (
        "silent_broad_catch_max must be >= silent_broad_catch_count_total"
    )

    # Current scan must equal the baseline: above it is growth, below it is slack the next catch would spend.
    for key, current in (
        ("ble001_count_total", result["ble001_count_total"]),
        ("broad_catch_count_total", result["broad_catch_count_total"]),
        ("silent_broad_catch_count_total", result["silent_broad_catch_count_total"]),
        ("silent_broad_catch_max", result["silent_broad_catch_count_total"]),
    ):
        assert current <= baseline[key], f"{key}: {current} exceeds baseline {baseline[key]}"
        assert current == baseline[key], (
            f"{key}: {current} is below baseline {baseline[key]}: lower the baseline to {current} in "
            "tooling/exception_policy_baseline.json"
        )


def _scan_source(tmp_path: Path, source: str) -> dict:
    from tooling.scan_exception_policies import scan

    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "mod.py").write_text(source, encoding="utf-8")
    return scan(["pkg"], repo_root=tmp_path)


def _handler(clause: str, body: str) -> str:
    return "try:\n    pass\nexcept " + clause + ":\n    " + body + "\n"


@pytest.mark.parametrize("clause", ["(Exception, KeyError)", "(KeyError, BaseException)", "builtins.Exception"])
def test_a_tuple_or_qualified_broad_catch_counts_as_broad_and_silent(tmp_path: Path, clause: str) -> None:
    result = _scan_source(tmp_path, _handler(clause, "pass"))

    assert (result["broad_catch_count_total"], result["silent_broad_catch_count_total"]) == (1, 1)


def test_a_narrow_tuple_is_not_broad(tmp_path: Path) -> None:
    assert _scan_source(tmp_path, _handler("(KeyError, ValueError)", "pass"))["broad_catch_count_total"] == 0


def test_a_file_that_does_not_parse_fails_the_scan(tmp_path: Path) -> None:
    from tooling.scan_exception_policies import UnparseableSourceError

    with pytest.raises(UnparseableSourceError, match=r"pkg/mod\.py: cannot parse"):
        _scan_source(tmp_path, _handler("Exception", "pass") + "def broken(:\n")


def test_a_byte_order_mark_does_not_hide_a_file(tmp_path: Path) -> None:
    assert _scan_source(tmp_path, "﻿" + _handler("Exception", "pass"))["broad_catch_count_total"] == 1


@pytest.mark.parametrize("log", [
    'logger.debug("lost", exc_info=True)',
    'logger.debug(\n        "SWALLOW[%s] %s", "TAG-1", "lost",\n        exc_info=True,\n    )',
    'log_once("k", "SWALLOW[TAG-2] lost", logger=logger, level=logging.DEBUG)',
    'logger.log(logging.DEBUG, "lost", exc_info=True)',
    # spellings no repository site uses today (review of #886)
    'debug("SWALLOW[TAG-3] lost")',
    'log_once("k", "SWALLOW[TAG-4] lost", logger=logger, level=DEBUG)',
    'logger.log(10, "lost", exc_info=True)',
    'log_once("k", "SWALLOW[TAG-5] lost", logger=logger, level="DEBUG")',
])
def test_a_debug_only_log_is_silent(tmp_path: Path, log: str) -> None:
    assert _scan_source(tmp_path, _handler("Exception", log))["silent_broad_catch_count_total"] == 1


@pytest.mark.parametrize("log", [
    'logger.warning("seen", exc_info=True)',
    'logger.exception("seen")',
    'logger.debug("detail", exc_info=True)\n    logger.error("seen", exc_info=True)',
])
def test_a_log_above_debug_is_observable(tmp_path: Path, log: str) -> None:
    result = _scan_source(tmp_path, _handler("Exception", log))

    assert (result["silent_broad_catch_count_total"], result["swallow_helper_only_count_total"]) == (0, 0)


def test_log_swallow_alone_is_not_silent_but_is_counted_apart(tmp_path: Path) -> None:
    result = _scan_source(tmp_path, _handler("Exception", '_log_swallow("T-1", "x")\n    pass'))

    assert (result["silent_broad_catch_count_total"], result["swallow_helper_only_count_total"]) == (0, 1)


def test_statement_walk_finds_every_handler_in_ast_walk_order() -> None:
    import ast
    import textwrap

    from tooling.scan_exception_policies import _statements

    source = textwrap.dedent(
        """
        try:
            x = [lambda: 1 for _ in range(2)]
        except Exception:
            pass
        def f():
            match x:
                case [1, *rest] if rest:
                    try:
                        pass
                    except (ValueError, TypeError):
                        raise
                case _:
                    class C:
                        def g(self):
                            try:
                                pass
                            except* OSError:
                                pass
        try:
            pass
        finally:
            try:
                pass
            except BaseException:
                pass
        """
    )
    tree = ast.parse(source)
    walked = [n.lineno for n in ast.walk(tree) if isinstance(n, (ast.ExceptHandler, ast.Raise))]
    assert len(walked) == 5
    assert [n.lineno for n in _statements(tree) if isinstance(n, (ast.ExceptHandler, ast.Raise))] == walked
