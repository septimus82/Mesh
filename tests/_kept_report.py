"""Where a GPU study test keeps its report for the lane's CI artifact (``artifacts/**/*.log``): the folder in
``MESH_TEST_KEEP_DIR``, which tooling/test_tiers.py sets outside the checkout and copies into artifacts/ once pytest has
finished, else the session's tmp folder. Never the checkout's artifacts/ while the session runs (D-07)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from tooling.test_tiers import KEEP_ENV


def keep_report(tmp_path_factory: pytest.TempPathFactory, study: str, name: str, found: dict) -> Path:
    root = os.environ.get(KEEP_ENV, "").strip()
    keep = (Path(root) if root else tmp_path_factory.getbasetemp() / "kept") / study
    keep.mkdir(parents=True, exist_ok=True)
    path = keep / f"{name}_{sys.platform}.json.log"
    path.write_text(json.dumps(found, indent=1, default=str), encoding="utf-8")
    return path
