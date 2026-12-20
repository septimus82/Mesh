"""What every verify-all step promises, pinned on the real pipeline before it is split up (TD3-T3e).

Each case runs ``mesh_cli.main(["verify-all", ...])`` on the synthetic repo of test_cli_verify_all_tooling_unavailable
(the heavy gates stubbed to pass) and breaks one thing a step calls, never the pipeline itself:

- isolation: a step whose work raises fails alone (code 1, the error as ``Type: message``, its swallow tag counted in
  swallowed_exceptions.json), the run exits 1, every step before it passed and every step after it is skipped
  (with 0 ms in verify_step_durations.json);
- exit codes: a code 2 from steps 1-16 and prefab-lint-overrides is the run's exit code 2, any other failure exits 1;
- encounter-coverage-matrix still runs, and writes its artifact, when only encounter-coverage failed;
- doctor-assets writes its fallback report when the doctor raises.
"""

from __future__ import annotations

import importlib
import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

import pytest

from tests._verify_skips import allow_synthetic_repo_skips
from tests.test_cli_verify_all_tooling_unavailable import _run, _synthetic_repo

pytestmark = [pytest.mark.integration]


class _Boom(Exception):
    """Raised by a step's work; only the step's own broad catch can turn it into a row."""


def _raiser(exc: Exception) -> Callable[..., Any]:
    def _raise(*_args: Any, **_kwargs: Any) -> Any:
        raise exc
    return _raise


def _patch(monkeypatch: pytest.MonkeyPatch, dotted: str, value: Any) -> None:
    """Set ``dotted``'s last name on the object before it (a module, or a module's attribute: mesh_cli.validate_all
    is engine.tooling.validate_all)."""
    owner_path, _, attr = dotted.rpartition(".")
    first, *rest = owner_path.split(".")
    owner: Any = importlib.import_module(first)
    for index, name in enumerate(rest, start=2):
        owner = getattr(owner, name, None) or importlib.import_module(".".join(owner_path.split(".")[:index]))
    monkeypatch.setattr(owner, attr, value)


def _fails(dotted: str) -> Callable[[pytest.MonkeyPatch, Path, Exception], None]:
    return lambda monkeypatch, _repo, exc: _patch(monkeypatch, dotted, _raiser(exc))


def _write_fails(name: str) -> Callable[[pytest.MonkeyPatch, Path, Exception], None]:
    """Writing the artifact ``name`` raises (the audits find no cases in the synthetic repo: their write still runs)."""
    def _setup(monkeypatch: pytest.MonkeyPatch, _repo: Path, exc: Exception) -> None:
        import engine.persistence_io as persistence_io

        original = persistence_io.write_json_atomic

        def _write(path: Any, *args: Any, **kwargs: Any) -> Any:
            if Path(path).name == name:
                raise exc
            return original(path, *args, **kwargs)

        monkeypatch.setattr(persistence_io, "write_json_atomic", _write)
    return _setup


def _subprocesses(monkeypatch: pytest.MonkeyPatch, outcomes: dict[str, Exception | int]) -> None:
    """A command naming a key of ``outcomes`` raises that exception or exits with that code; nothing else runs."""
    def _run_stub(cmd: Any, *_args: Any, **_kwargs: Any) -> Any:
        for key, outcome in outcomes.items():
            if key in cmd:
                if isinstance(outcome, Exception):
                    raise outcome
                return subprocess.CompletedProcess(cmd, outcome, stdout="", stderr="")
        raise AssertionError(f"unexpected subprocess: {cmd}")

    monkeypatch.setattr(subprocess, "run", _run_stub)


def _smoke_scene(repo: Path) -> None:
    (repo / "scenes").mkdir(exist_ok=True)
    (repo / "scenes" / "runtime_smoke_scene.json").write_text("{}", encoding="utf-8")


def _verify_demo(monkeypatch: pytest.MonkeyPatch, _repo: Path, exc: Exception) -> None:
    import engine.optional_arcade as optional_arcade

    monkeypatch.setattr(optional_arcade, "arcade", SimpleNamespace())  # an installed arcade: the demo runs
    _patch(monkeypatch, "mesh_cli.verify_demo.run_verify_demo", _raiser(exc))


def _baseline_guard(monkeypatch: pytest.MonkeyPatch, _repo: Path, exc: Exception) -> None:
    monkeypatch.setenv("MESH_BASELINE_BASE", "origin/base")
    _patch(monkeypatch, "tooling.baseline_growth.check", _raiser(exc))


def _pytest_fast(monkeypatch: pytest.MonkeyPatch, _repo: Path, exc: Exception) -> None:
    monkeypatch.delenv("MESH_VERIFY_IN_TEST_SUITE")  # as outside the suite: the fast tier runs
    _subprocesses(monkeypatch, {"tooling.pytest_fast": exc})


def _duration_guard(monkeypatch: pytest.MonkeyPatch, _repo: Path, exc: Exception) -> None:
    monkeypatch.delenv("MESH_VERIFY_IN_TEST_SUITE")
    _subprocesses(monkeypatch, {"tooling.pytest_fast": 0})
    _patch(monkeypatch, "mesh_cli.verify._evaluate_pytest_fast_duration_guard", _raiser(exc))


def _runtime_smoke(monkeypatch: pytest.MonkeyPatch, repo: Path, exc: Exception | int) -> None:
    _smoke_scene(repo)
    _subprocesses(monkeypatch, {"play-runtime": exc})


def _package_gate(monkeypatch: pytest.MonkeyPatch, repo: Path, exc: Exception | int) -> None:
    _smoke_scene(repo)
    (repo / "engine").mkdir()
    (repo / "mesh_cli").mkdir()
    _subprocesses(monkeypatch, {"play-runtime": 0, "package-player": exc})


def _web_smoke(monkeypatch: pytest.MonkeyPatch, repo: Path, exc: Exception | int) -> None:
    (repo / "web_main.py").write_text("", encoding="utf-8")
    (repo / "pygbag.toml").write_text("", encoding="utf-8")
    _subprocesses(monkeypatch, {"build-web": exc})


def _perf(monkeypatch: pytest.MonkeyPatch, repo: Path, exc: Exception) -> None:
    (repo / "tooling" / "perf_baselines").mkdir(parents=True)
    for name in ("scenes.json", "baselines.json"):
        (repo / "tooling" / "perf_baselines" / name).write_text("{}", encoding="utf-8")
    _patch(monkeypatch, "engine.tooling.perf_baselines.run_perf_scene_capture", _raiser(exc))


@dataclass(frozen=True)
class _Case:
    step: str
    tag: str  # the swallow tag its broad catch logs
    setup: Callable[[pytest.MonkeyPatch, Path, Exception], None]
    exc_type: type[Exception] = _Boom


_CASES = (
    _Case("verify-demo", "VSTP-001", _verify_demo),
    _Case("verify-replays", "VSTP-002", _fails("mesh_cli.replay_suite.run_replay_suite")),
    _Case("verify-strict", "VSTP-003", _fails("mesh_cli.validate_all.main")),
    _Case("mypy-gate", "VSTP-004", _fails("tooling.mypy_gate.main")),
    _Case("mypy-baseline-guard", "VSTP-006", _baseline_guard),
    _Case("ruff-gate", "VSTP-008", _fails("tooling.ruff_gate.main")),
    _Case("mypy-island", "VSTP-007", _fails("tooling.mypy_island.main")),
    _Case("exception-budget-guard", "VSTP-008", _fails("mesh_cli.verify._evaluate_exception_budget_guard")),
    _Case("swallow-scan-gate", "VSTP-044", _fails("tooling.find_blanket_swallow.main")),
    _Case("exception-policy-scan", "VSTP-045", _fails("tooling.scan_exception_policies.scan")),
    _Case("pytest-fast", "VSTP-009", _pytest_fast),
    _Case("pytest-fast-duration-guard", "VSTP-010", _duration_guard),
    _Case("runtime-player-smoke", "VSTP-012", _runtime_smoke),
    _Case("player-package-gate", "VSTP-013", _package_gate),
    # web-smoke's catch is narrow (_VERIFY_WEB_GATE_EXCEPTIONS): a RuntimeError is one of its build failures.
    _Case("web-smoke", "VSTP-046", _web_smoke, RuntimeError),
    _Case("perf-baseline-compare", "VSTP-014", _perf),
    _Case("world-progression-check", "VSTP-016", _fails("engine.tooling.world_progression.check_world_progression")),
    _Case("spawn-placeholder-safety", "VSTP-017",
          _fails("engine.validators.spawn_placeholder_safety_validator.validate_spawn_placeholder_safety")),
    _Case("stamp-audit", "VSTP-021", _write_fails("stamp_audit.json")),
    _Case("brush-audit", "VSTP-025", _write_fails("brush_audit.json")),
    _Case("macro-audit", "VSTP-028", _write_fails("macro_audit.json")),
    _Case("room-audit", "VSTP-032", _write_fails("room_audit.json")),
    _Case("encounter-set-uniqueness", "VSTP-033",
          _fails("engine.validators.encounter_set_uniqueness_validator.validate_encounter_set_uniqueness")),
    _Case("encounter-set-variety", "VSTP-034",
          _fails("engine.validators.encounter_set_variety_validator.validate_encounter_set_variety")),
    _Case("prefab-lint-overrides", "VSTP-035", _fails("engine.tooling.prefab_cli.compute_lint_overrides")),
    _Case("encounter-coverage", "VSTP-036",
          _fails("engine.validators.encounter_coverage_validator.validate_encounter_coverage")),
    _Case("encounter-coverage-matrix", "VSTP-037",
          _fails("engine.validators.encounter_coverage_validator.encounter_coverage_rows_to_payload")),
    _Case("doctor-assets", "VSTP-038", _fails("engine.tooling.asset_doctor.doctor_assets")),
    _Case("content-audit", "VSTP-039", _fails("mesh_cli.content_integrity.has_required_content_roots")),
    _Case("encounter-audit", "VSTP-040", _fails("mesh_cli.legacy_impl.generate_encounter_report")),
    _Case("list-scenes", "VSTP-041", _fails("mesh_cli.legacy_impl._inventory_list_scenes")),
    _Case("list-worlds", "VSTP-042", _fails("mesh_cli.legacy_impl._inventory_list_worlds")),
)
SKIPPED = "skipped: previous step failed"


def _verify_all(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str],
                setup: Callable[[pytest.MonkeyPatch, Path], None]) -> tuple[int, list[dict[str, Any]], Path]:
    repo = _synthetic_repo(monkeypatch, tmp_path)
    allow_synthetic_repo_skips(monkeypatch)
    setup(monkeypatch, repo)
    code, _by_name, payload = _run(capsys, "--artifacts", str(repo / "artifacts"))
    return code, payload["steps"], repo / "artifacts"


def test_every_step_has_an_isolation_case() -> None:
    from mesh_cli.verify_steps import STEP_ORDER

    assert [case.step for case in _CASES] == list(STEP_ORDER)


@pytest.mark.parametrize("case", _CASES, ids=lambda case: case.step)
def test_a_step_that_raises_fails_alone_and_stops_the_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str], case: _Case
) -> None:
    from engine.swallowed_exceptions import read_counts
    from mesh_cli.verify_steps import STEP_ORDER

    tag_count_before = read_counts().get(case.tag, 0)
    code, steps, artifacts = _verify_all(monkeypatch, tmp_path, capsys,
                                         lambda mp, repo: case.setup(mp, repo, case.exc_type("boom")))

    assert code == 1
    assert [step["name"] for step in steps] == list(STEP_ORDER)
    index = STEP_ORDER.index(case.step)
    row = steps[index]
    assert (row["ok"], row["code"], row["error"]) == (False, 1, f"{case.exc_type.__name__}: boom")
    if case.step != "doctor-assets":  # (doctor-assets still writes its fallback report: the test below)
        assert row["artifact"] is None
    assert [(s["name"], s["ok"]) for s in steps[:index] if not s["ok"]] == []
    expected_after = [(name, 2, SKIPPED) for name in STEP_ORDER[index + 1:]]
    if case.step == "encounter-coverage":  # the matrix still runs after a coverage failure alone
        expected_after[0] = ("encounter-coverage-matrix", 0, "")
    assert [(s["name"], s["code"], s["error"]) for s in steps[index + 1:]] == expected_after
    durations = json.loads((artifacts / "verify_step_durations.json").read_text(encoding="utf-8"))["steps"]
    skipped = {name for name, _code, error in expected_after if error == SKIPPED}
    assert [(row["ok"], row["ms"]) for row in durations if row["name"] in skipped] == [(True, 0)] * len(skipped)
    swallowed = json.loads((artifacts / "swallowed_exceptions.json").read_text(encoding="utf-8"))
    counts = {row["site"]: row["count"] for row in swallowed["per_site"]}
    assert counts.get(case.tag) == tag_count_before + 1


def _returns(dotted: str, value: Any) -> Callable[[pytest.MonkeyPatch, Path], None]:
    return lambda monkeypatch, _repo: _patch(monkeypatch, dotted, lambda *_a, **_k: value)


def _pytest_fast_exits(code: int) -> Callable[[pytest.MonkeyPatch, Path], None]:
    def _setup(monkeypatch: pytest.MonkeyPatch, _repo: Path) -> None:
        monkeypatch.delenv("MESH_VERIFY_IN_TEST_SUITE")
        _subprocesses(monkeypatch, {"tooling.pytest_fast": code})
    return _setup


def _duration_guard_returns(code: int) -> Callable[[pytest.MonkeyPatch, Path], None]:
    def _setup(monkeypatch: pytest.MonkeyPatch, _repo: Path) -> None:
        monkeypatch.delenv("MESH_VERIFY_IN_TEST_SUITE")
        _subprocesses(monkeypatch, {"tooling.pytest_fast": 0})
        _patch(monkeypatch, "mesh_cli.verify._evaluate_pytest_fast_duration_guard",
               lambda *_a, **_k: (code, "slowest entries grew", {"ok": False}))
    return _setup


def _perf_skip_not_allowed(monkeypatch: pytest.MonkeyPatch, _repo: Path) -> None:
    import mesh_cli.verify_steps.pipeline as pipeline

    monkeypatch.setattr(pipeline, "ALLOWED_SKIPS", {
        key: why for key, why in pipeline.ALLOWED_SKIPS.items() if key[0] != "perf-baseline-compare"})


def _report_error(step: str, name: str) -> Callable[[pytest.MonkeyPatch, Path], None]:
    """The audit's own error type, with exit code 2: its row keeps the 2, the run exits 1."""
    def _setup(monkeypatch: pytest.MonkeyPatch, repo: Path) -> None:
        from engine.tooling_runtime.brush_report import BrushReportError
        from engine.tooling_runtime.stamp_report import StampReportError

        error_type = StampReportError if step == "stamp-audit" else BrushReportError
        _write_fails(name)(monkeypatch, repo, error_type("report refused", exit_code=2))
    return _setup


@pytest.mark.parametrize(("step", "setup", "row_code", "exit_code"), [
    ("verify-demo", lambda mp, repo: (_verify_demo(mp, repo, _Boom()),
                                      _patch(mp, "mesh_cli.verify_demo.run_verify_demo", lambda *_a, **_k: 2)), 2, 2),
    ("verify-replays", lambda _mp, repo: (repo / "replays" / "00_smoke.json").unlink(), 2, 2),  # no replay scripts
    ("verify-strict", _returns("mesh_cli.validate_all.main", 2), 2, 2),
    ("verify-strict", _returns("mesh_cli.validate_all.main", 3), 3, 1),
    ("mypy-gate", _returns("tooling.mypy_gate.main", 2), 2, 2),
    ("ruff-gate", _returns("tooling.ruff_gate.main", 2), 2, 2),
    ("mypy-island", _returns("tooling.mypy_island.main", 2), 2, 2),
    ("swallow-scan-gate", _returns("tooling.find_blanket_swallow.main", 2), 2, 2),
    ("pytest-fast", _pytest_fast_exits(2), 2, 2),
    ("pytest-fast", _pytest_fast_exits(1), 1, 1),
    ("prefab-lint-overrides", _returns("engine.tooling.prefab_cli.compute_lint_overrides", ({}, False)), 2, 2),
    ("exception-budget-guard",
     _returns("mesh_cli.verify._evaluate_exception_budget_guard", (2, "budget refused", 0, 0, {})), 2, 2),
    ("pytest-fast-duration-guard", _duration_guard_returns(2), 2, 2),
    ("runtime-player-smoke", lambda mp, repo: _runtime_smoke(mp, repo, 2), 2, 2),
    ("player-package-gate", lambda mp, repo: _package_gate(mp, repo, 2), 2, 2),
    ("web-smoke", lambda mp, repo: _web_smoke(mp, repo, 2), 2, 2),  # build-web exits 2
    # perf-baseline-compare itself only ever gives 0 or 1: its one code 2 is a skip that isn't allow-listed, and
    # _add_step sets that exit 2 (so its own "1 if code != 2 else 2" can't be told from "1" from outside).
    ("perf-baseline-compare", _perf_skip_not_allowed, 2, 2),
    ("stamp-audit", _report_error("stamp-audit", "stamp_audit.json"), 2, 1),
    ("brush-audit", _report_error("brush-audit", "brush_audit.json"), 2, 1),
], ids=lambda value: str(value) if isinstance(value, (str, int)) else "setup")
def test_a_failing_steps_code_decides_the_exit_code(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str],
    step: str, setup: Callable[[pytest.MonkeyPatch, Path], None], row_code: int, exit_code: int
) -> None:
    code, steps, _artifacts = _verify_all(monkeypatch, tmp_path, capsys, setup)

    by_name = {s["name"]: s for s in steps}
    assert (by_name[step]["ok"], by_name[step]["code"]) == (False, row_code)
    assert code == exit_code
    assert by_name["list-worlds"]["error"] == SKIPPED


def test_the_coverage_matrix_runs_after_a_coverage_failure_alone(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, steps, artifacts = _verify_all(monkeypatch, tmp_path, capsys, _returns(
        "engine.validators.encounter_coverage_validator.validate_encounter_coverage", {"ok": False}))

    by_name = {s["name"]: s for s in steps}
    assert code == 1
    assert (by_name["encounter-coverage"]["code"], by_name["encounter-coverage"]["error"]) == (
        1, "encounter-coverage found errors")
    matrix = by_name["encounter-coverage-matrix"]
    assert (matrix["ok"], matrix["code"], matrix["error"]) == (True, 0, "")
    assert matrix["artifact"] and matrix["artifact"].endswith("encounter_coverage_matrix.json")
    assert isinstance(json.loads((artifacts / "encounter_coverage_matrix.json").read_text(encoding="utf-8")), dict)
    assert by_name["doctor-assets"]["error"] == SKIPPED  # the coverage failure still stops what follows


def test_the_coverage_matrix_is_skipped_after_an_earlier_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The step just before encounter-coverage fails: both coverage steps are skipped, and no matrix is written."""
    _code, steps, artifacts = _verify_all(monkeypatch, tmp_path, capsys, _returns(
        "engine.tooling.prefab_cli.compute_lint_overrides", ({}, False)))

    by_name = {s["name"]: s for s in steps}
    assert by_name["encounter-coverage"]["error"] == SKIPPED
    assert (by_name["encounter-coverage-matrix"]["code"], by_name["encounter-coverage-matrix"]["error"]) == (2, SKIPPED)
    assert not (artifacts / "encounter_coverage_matrix.json").exists()


def test_doctor_assets_writes_its_fallback_report_when_the_doctor_raises(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, steps, artifacts = _verify_all(monkeypatch, tmp_path, capsys, lambda mp, _repo: _patch(
        mp, "engine.tooling.asset_doctor.doctor_assets", _raiser(_Boom("boom"))))

    row = {s["name"]: s for s in steps}["doctor-assets"]
    assert code == 1
    assert (row["code"], row["error"]) == (1, "_Boom: boom")
    assert row["artifact"] and row["artifact"].endswith("doctor_assets.json")
    report = json.loads((artifacts / "doctor_assets.json").read_text(encoding="utf-8"))
    assert report == {"ok": False, "warnings": [], "fixes": [], "errors": [
        {"code": "doctor_assets.exception", "path": "", "message": "_Boom: boom"}]}
