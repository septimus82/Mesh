"""Whether every package installed here is the version tooling/ci_constraints.txt names for this Python and system.

    python tooling/ci_pins_check.py

pip installs a package the file doesn't name, or names for another system only, at its newest version without a word.
Where the workflow installs by the file (PIP_CONSTRAINT is set) a difference fails; in the weekly run, which leaves the
file out on purpose, the same list is its news (new_releases.yml). Two steps install another version afterwards, on
purpose: docs/ci.md, "Tested Versions".
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

CONSTRAINTS = Path(__file__).with_name("ci_constraints.txt")


def differences(freeze: str, constraints: str, environment: Mapping[str, str] | None = None) -> list[str]:
    """One line per installed package (``pip list --format=freeze``) that isn't the pinned version."""
    pinned: dict[str, str] = {}
    for line in constraints.splitlines():
        if line and not line.startswith("#"):
            pin = Requirement(line)
            if pin.marker is None or pin.marker.evaluate(dict(environment) if environment else None):
                pinned[canonicalize_name(pin.name)] = str(pin.specifier).removeprefix("==")
    wrong = []
    for line in freeze.split():
        name, _, version = line.partition("==")
        there = pinned.get(canonicalize_name(name), "not listed")
        if version != there:
            wrong.append(f"{name} {version} (there: {there})")
    return wrong


def main() -> int:
    freeze = subprocess.run([sys.executable, "-m", "pip", "list", "--exclude-editable", "--format=freeze"],
                            stdout=subprocess.PIPE, text=True, check=True).stdout
    wrong = differences(freeze, CONSTRAINTS.read_text(encoding="utf-8"))
    print("\n".join(f"- {line}" for line in wrong) or "- nothing")
    if not (wrong and os.environ.get("PIP_CONSTRAINT")):
        return 0
    print(f"{len(wrong)} of {len(freeze.split())} installed packages are not what {CONSTRAINTS.name} names. Renew it with the "
          "command on its second line.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
