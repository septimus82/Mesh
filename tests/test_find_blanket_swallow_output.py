"""Where the swallow scan writes its report: ``--canonical-out`` when given (verify-all passes its --artifacts folder,
so a run never writes the working directory's artifacts/), else artifacts/swallow_scan.json under the current folder,
as before for anyone running it by hand."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tooling import find_blanket_swallow

pytestmark = pytest.mark.integration


def _roots(tmp_path: Path) -> str:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "ok.py").write_text("x = 1\n", encoding="utf-8")
    return str(tmp_path / "src")


def test_the_report_goes_where_canonical_out_says(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    out = tmp_path / "run" / "artifacts" / "swallow_scan.json"
    assert find_blanket_swallow.main(["--roots", _roots(tmp_path), "--canonical-out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["total_matches"] == 0
    assert not (tmp_path / "artifacts").exists()


def test_by_default_it_still_goes_under_the_current_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert find_blanket_swallow.main(["--roots", _roots(tmp_path)]) == 0
    assert (tmp_path / "artifacts" / "swallow_scan.json").is_file()
