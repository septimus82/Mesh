"""F13-C (#422): ``python -m pytest -p tooling.ci_shards_plugin --mesh-shard K/N --mesh-shard-record PATH`` runs shard
K of N of the collected suite (whole modules, ``tooling/ci_shards.py`` decides which) and writes its record to PATH.

The record says what the shard collected (the whole selected suite, test ids with the checkout's path written
``<repo>``), which of those it ran, every one's outcome and seconds, the modules skipped at collection, the commit
and the assignment scheme. It is written once collection ends (``complete: false``) and again when the session
finishes (``complete: true``, with pytest's exit status), so a shard stopped part way leaves an incomplete record.
``ci_shards.py check`` reads the records of all shards.
"""

from __future__ import annotations

import gc
import json
import subprocess
import time
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from tooling import ci_shards


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("mesh-shard")
    group.addoption("--mesh-shard", default=None, help="Run shard K/N of the collected suite (whole modules).")
    group.addoption("--mesh-shard-record", default=None, help="Where to write the shard's record (JSON).")
    group.addoption("--mesh-shard-plan", default="default",
                    help="Whose split (tooling/ci_shards.py PLANS): default or default-windows (ci.yml's suite on "
                         "Linux or Windows), gpu or gpu-linux (the gpu lane on Windows or Linux).")


class _Shard:
    def __init__(self, config: pytest.Config, shard: int, shards: int, path: Path, plan: str = "default") -> None:
        self.root = str(config.rootpath)
        self.path = path
        self.plan = plan
        try:
            commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.root, capture_output=True, text=True,
                                    check=False).stdout.strip()
        except OSError:
            commit = ""
        self.record: dict[str, Any] = {
            "schema": ci_shards.RECORD_SCHEMA, "complete": False, "shard": shard, "shards": shards,
            "commit": commit, "plan": plan, "scheme_digest": ci_shards.scheme_digest(shards, plan),
            "collected": [], "collected_digest": "", "collection_skips": [], "selected": [],
            "outcomes": {}, "durations": {}, "subtests": {}, "exitstatus": None,
        }

    def _id(self, nodeid: str) -> str:
        return ci_shards.normalize(nodeid, self.root)

    def write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.record, indent=0, sort_keys=True) + "\n", encoding="utf-8")

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        if report.skipped:  # (a module skipped as a whole: every shard collects it, so the check counts it once)
            self.record["collection_skips"].append(self._id(report.nodeid))

    @pytest.hookimpl(trylast=True)  # (after -m and every other plugin has chosen the suite)
    def pytest_collection_modifyitems(self, config: pytest.Config, items: list[pytest.Item]) -> None:
        shard, shards = self.record["shard"], self.record["shards"]
        keep = [item for item in items
                if ci_shards.shard_of(ci_shards.module_of(item.nodeid), shards, self.plan) == shard]
        drop = [item for item in items
                if ci_shards.shard_of(ci_shards.module_of(item.nodeid), shards, self.plan) != shard]
        collected = [self._id(item.nodeid) for item in items]
        self.record.update(collected=sorted(collected), collected_digest=ci_shards.ids_digest(collected),
                           selected=sorted(self._id(item.nodeid) for item in keep))
        self.record["collection_skips"].sort()
        if drop:
            config.hook.pytest_deselected(items=drop)
        items[:] = keep
        self.write()

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        nodeid = self._id(report.nodeid)
        durations, outcomes = self.record["durations"], self.record["outcomes"]
        if hasattr(report, "context"):  # (a subtest's report: counted, as JUnit counts it; its test's own reports follow)
            subtests = self.record["subtests"]
            subtests[report.outcome] = subtests.get(report.outcome, 0) + 1
            if report.failed:
                outcomes[nodeid] = "failed"
            return
        durations[nodeid] = round(durations.get(nodeid, 0.0) + report.duration, 4)
        if report.failed:
            outcomes[nodeid] = "failed" if report.when == "call" else "error"
        elif outcomes.get(nodeid) in ("failed", "error"):
            pass
        elif report.skipped:
            outcomes[nodeid] = "xfailed" if hasattr(report, "wasxfail") else "skipped"
        elif report.when == "call":
            outcomes[nodeid] = "xpassed" if hasattr(report, "wasxfail") else "passed"

    @pytest.hookimpl(trylast=True)
    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: int) -> None:
        self.record.update(complete=True, exitstatus=int(exitstatus))
        self.record["collection_skips"].sort()
        self.write()


def pytest_configure(config: pytest.Config) -> None:
    spec = config.getoption("--mesh-shard")
    if spec is None:
        return
    try:
        shard, shards = (int(part) for part in str(spec).split("/"))
    except ValueError:
        raise pytest.UsageError(f"--mesh-shard {spec}: expected K/N, e.g. 1/2") from None
    if not 1 <= shard <= shards:
        raise pytest.UsageError(f"--mesh-shard {spec}: K must be 1..N")
    record = config.getoption("--mesh-shard-record")
    if not record:
        raise pytest.UsageError("--mesh-shard needs --mesh-shard-record PATH")
    plan = str(config.getoption("--mesh-shard-plan"))
    if plan not in ci_shards.PLANS:
        raise pytest.UsageError(f"--mesh-shard-plan {plan}: expected one of {', '.join(sorted(ci_shards.PLANS))}")
    plugin = _Shard(config, shard, shards, Path(record), plan)
    config.pluginmanager.register(plugin, "mesh-shard")
    config.pluginmanager.register(_HeapProbe(plugin.record), "mesh-heap-probe")


class _HeapProbe:
    """TRIAL, taken out again: the collector's time and the heap's size along the shard, into the record."""

    def __init__(self, record: dict[str, Any]) -> None:
        self.out: dict[str, Any] = {"seconds": [0.0, 0.0, 0.0], "runs": [0, 0, 0], "heap": []}
        record["gc"] = self.out
        self.started, self.modules, self.last = 0.0, 0, ""
        gc.callbacks.append(self.pause)

    def pause(self, phase: str, info: dict[str, int]) -> None:
        if phase == "start":
            self.started = time.perf_counter()
        else:
            self.out["seconds"][info["generation"]] += time.perf_counter() - self.started
            self.out["runs"][info["generation"]] += 1

    def pytest_runtest_logstart(self, nodeid: str) -> None:
        module = nodeid.split("::", 1)[0]
        if module != self.last:
            self.last, self.modules = module, self.modules + 1
            if self.modules % 25 == 1:
                objects = gc.get_objects()
                kinds = Counter(type(o).__name__ for o in objects).most_common(8) if self.modules % 200 == 1 else []
                self.out["heap"].append([self.modules, module, len(objects), kinds])
