
from pathlib import Path

import pytest


def test_pytest_warnings_no_perfwarning_filter():
    ini_path = Path(__file__).resolve().parents[1] / "pytest.ini"
    assert ini_path.is_file(), f"{ini_path} is missing"

    content = ini_path.read_text(encoding="utf-8")
    for line in content.splitlines():
        clean = line.strip()
        if not clean or clean.startswith("#") or clean.startswith(";"):
            continue
        # Check for active filter
        if "ignore" in clean and "PerformanceWarning" in clean:
            pytest.fail(f"pytest.ini still contains ignore filter for PerformanceWarning: {line}")
