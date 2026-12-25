"""TD5 C1: the Python versions Mesh names are the ones CI tests, and CI installs the versions one file names
(tooling/ci_constraints.txt), so a new release of a dependency shows up in the weekly run and not in a pull request."""

from __future__ import annotations

import re
import subprocess
import tomllib
from pathlib import Path

import pytest
from packaging.markers import default_environment
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from tooling import ci_pins_check
from tooling.ci_shards import DEFAULT_MIN_SELECTED, PLAN_SHARDS

pytestmark = [pytest.mark.fast]

REPO = Path(__file__).resolve().parents[1]
WORKFLOWS = REPO / ".github" / "workflows"
PROJECT = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
TESTED = ("3.11", "3.13")
WEEKLY = "new_releases.yml"  # the one workflow that installs the newest releases
PINS = """
env:
  PIP_CONSTRAINT: ${{ github.workspace }}/tooling/ci_constraints.txt
  PIP_BUILD_CONSTRAINT: ${{ github.workspace }}/tooling/ci_constraints.txt
"""


def _text(name: str) -> str:
    return (WORKFLOWS / name).read_text(encoding="utf-8-sig")


@pytest.mark.parametrize("python", TESTED)
@pytest.mark.parametrize(("platform", "os_name"), [("linux", "posix"), ("win32", "nt")])
def test_the_constraints_file_names_one_allowed_version_of_everything_ci_asks_for(
        python: str, platform: str, os_name: str) -> None:
    env = {**default_environment(), "python_version": python, "python_full_version": f"{python}.0",
           "sys_platform": platform, "os_name": os_name, "implementation_name": "cpython",
           "platform_python_implementation": "CPython"}
    pins: dict[str, str] = {}
    for line in (REPO / "tooling" / "ci_constraints.txt").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            pin = Requirement(line)
            if pin.marker is None or pin.marker.evaluate(env):
                assert pin.name not in pins, f"two versions of {pin.name}"
                pins[pin.name] = str(pin.specifier).removeprefix("==")
    extras = PROJECT["project"]["optional-dependencies"]
    asked = [*PROJECT["project"]["dependencies"], *extras["dev"], *extras["mcp"], *PROJECT["dependency-groups"]["ci"],
             *PROJECT["build-system"]["requires"]]
    wrong = []
    for text in asked:
        want = Requirement(text)
        pinned = pins.get(canonicalize_name(want.name))
        if pinned is None or not want.specifier.contains(pinned):
            wrong.append(f"{text}: {pinned}")
    assert not wrong, f"renew tooling/ci_constraints.txt (the command is on its second line): {wrong}"


def test_every_workflow_installs_by_the_constraints_file() -> None:
    installs = [p.name for p in WORKFLOWS.glob("*.yml") if "pip install" in _text(p.name) or "mesh-ci-setup" in _text(p.name)]
    assert WEEKLY in installs and len(installs) > 2
    for name in installs:
        assert (PINS in _text(name)) is (name != WEEKLY), name
    # The steps that want another version on purpose, and nothing else, leave the file out.
    text = "\n".join(p.read_text(encoding="utf-8-sig") for p in (REPO / ".github").rglob("*.yml"))
    text = text.replace(PINS, "\n")
    others = [line.strip() for line in text.splitlines() if re.search(r"PIP_\w*CONSTRAINT\b", line) and not line.lstrip().startswith("#")]
    canary = 'PIP_CONSTRAINT= python -m pip install "arcade>=3,<4" --upgrade'
    assert sorted(others) == sorted([canary, canary, 'PIP_CONSTRAINT: ""  # (it names the newest)'])
    assert not re.search(r"--(build-)?constraint\b|pip install[^\n]* -c ", text)


PINNED = """# a comment
numpy==2.4.6 ; python_full_version < '3.12'
numpy==2.5.5 ; python_full_version >= '3.12'
pyglet==2.1.19
pywin32==312 ; sys_platform == 'win32'
typing-extensions==4.15.0
"""


def test_a_package_at_another_version_or_without_a_pin_for_this_system_is_a_difference() -> None:
    windows_313 = {"python_full_version": "3.13.17", "sys_platform": "win32"}
    installed = "numpy==2.5.5\npyglet==2.1.19\npywin32==312\ntyping_extensions==4.15.0\n"
    assert ci_pins_check.differences(installed, PINNED, windows_313) == []
    # One line gone, one for another system, one for another Python, one old: pip says nothing about any of them.
    assert ci_pins_check.differences(installed, PINNED.replace("pyglet==2.1.19\n", ""), windows_313) == ["pyglet 2.1.19 (there: not listed)"]
    assert ci_pins_check.differences(installed, PINNED.replace("== 'win32'", "== 'linux'"), windows_313) == ["pywin32 312 (there: not listed)"]
    assert ci_pins_check.differences(installed.replace("2.5.5", "2.4.6"), PINNED, windows_313) == ["numpy 2.4.6 (there: 2.5.5)"]
    assert ci_pins_check.differences(installed.replace("2.1.19", "2.1.20"), PINNED, windows_313) == ["pyglet 2.1.20 (there: 2.1.19)"]


def test_a_difference_fails_where_the_workflow_installs_by_the_file_and_is_news_in_the_weekly_run(
        monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    freeze = ""

    def pip_list(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        assert cmd[1:4] == ["-m", "pip", "list"]
        return subprocess.CompletedProcess(cmd, 0, freeze)

    monkeypatch.setattr(ci_pins_check.subprocess, "run", pip_list)
    for freeze, pinned, code in (("nobody-pins-this==1.0\n", "a file", 1), ("nobody-pins-this==1.0\n", "", 0), ("", "a file", 0)):
        monkeypatch.setenv("PIP_CONSTRAINT", pinned)
        assert ci_pins_check.main() == code
        assert capsys.readouterr().out == ("- nobody-pins-this 1.0 (there: not listed)\n" if freeze else "- nothing\n")


def test_every_job_that_upgrades_pip_takes_the_pinned_setuptools_too() -> None:
    lines = re.findall(r"python -m pip install -U pip\b.*", "\n".join(_text(p.name) for p in sorted(WORKFLOWS.glob("*.yml"))))
    pinned = ["python -m pip install -U pip \"setuptools; python_version < '3.12'\""] * 4  # web-smoke, ship and the two by hand
    # Not the canary's two (what GitHub's Python brings, the newest Arcade), nor `installed` (the checkout stays uninstalled).
    others = ["python -m pip install -U pip"] * 2 + ['python -m pip install -U pip "pytest>=8.0"']
    assert sorted(lines) == sorted(pinned + others)


def test_every_shared_set_up_and_every_mcp_install_is_checked_against_the_file() -> None:
    check = "run: python tooling/ci_pins_check.py\n"
    action = (REPO / ".github" / "actions" / "mesh-ci-setup" / "action.yml").read_text(encoding="utf-8")
    install, following = action.split("    - name: Install dependencies\n", 1)[1].split("    - name: ")[:2]
    # It runs exactly when the install does. pip and the setuptools that GitHub's Python 3.11 brings are the file's too.
    assert "if: inputs.install-project == 'true'\n" in install and "install -U pip \"setuptools; python_version < '3.12'\"" in install
    assert following.split("\n", 1)[1].rstrip() + "\n" == f"      if: inputs.install-project == 'true'\n      shell: pwsh\n      {check}"
    for name in ("ci.yml", "extended.yml", WEEKLY):
        after = _text(name).split('python -m pip install -e ".[mcp]"\n')
        assert len(after) == 2, name
        assert "tooling/ci_pins_check.py" in after[1].split("      - name: ")[1], name
        assert (check in after[1]) is (name != WEEKLY)  # (there its output goes to the summary)
        conditions = [re.findall(r"(?m)^        if: .*$", step) for step in
                      (after[0].rsplit("      - name: ", 1)[1], after[1].split("      - name: ")[1])]
        assert conditions[0] == conditions[1], f"{name}: the check runs exactly when the install does"


def test_the_weekly_run_takes_the_newest_releases_and_can_fail() -> None:
    text = _text(WEEKLY)
    assert re.search(r'^  schedule:\n    - cron: "\d+ \d+ \* \* \d"', text, re.M) and "  workflow_dispatch:\n" in text
    assert 'paths: [".github/workflows/new_releases.yml"]' in text  # (no other pull request ever runs it)
    for part in ("python -m pytest -q", "tooling.test_tiers acceptance", "tests/test_wheel_bundles_engine_data.py"):
        assert part in text
    assert not any(soft in text for soft in ("continue-on-error", "||", "exit 0"))


def test_the_named_python_versions_are_the_tested_ones() -> None:
    named = re.findall(r"Python :: (\d\.\d+)", "\n".join(PROJECT["project"]["classifiers"]))
    ci = set(re.findall(r'python: \[?"([\d.]+)"', _text("ci.yml")))
    extended = set(re.findall(r'python: \[?"([\d.]+)"', _text("extended.yml")))
    assert tuple(named) == TESTED and ci | extended == set(TESTED)
    assert f"The automatic tests run on {' and '.join(TESTED)}." in (REPO / "README.md").read_text(encoding="utf-8")


def test_the_default_suite_runs_on_python_313_as_ci_runs_it_on_311() -> None:
    text = _text("extended.yml")
    shards = text[text.index("\n  default:\n"):text.index("\n  default-shards:\n")]
    fanin = text[text.index("\n  default-shards:\n"):text.index("\n  quarantine:\n")]
    n = PLAN_SHARDS["default-windows"]
    assert f"        shard: {list(range(1, n + 1))}\n" in shards and f", shard ${{{{ matrix.shard }}}}/{n})\n" in shards
    # The same command as ci.yml's Windows shards (there matrix.shard is "K/N" and shard_index K).
    command = re.search(r"python -m pytest -q .*default-windows.*", _text("ci.yml"))
    assert command
    assert command[0].replace("--mesh-shard ${{ matrix.shard }}", f"--mesh-shard ${{{{ matrix.shard }}}}/{n}").replace(
        "matrix.shard_index", "matrix.shard") in shards
    # It fails like any other lane, and its fan-in is as strict as ci.yml's.
    for job in (shards, fanin):
        assert "continue-on-error" not in job and "||" not in re.sub(r"(?m)^    if: .*$", "", job)
        assert "        os: [windows-latest]\n        python: [\"3.13\"]\n" in job
    # Every merge runs it, and a pull request that changes what is tested or installed; a run by hand when asked.
    when = "    if: ${{ (github.event_name != 'workflow_dispatch' || inputs.python313) && always() }}\n"
    assert when in fanin and when.replace("(", "", 1).replace(") && always()", "") in shards
    assert "    needs: default\n" in fanin and "NEEDS_RESULTS: ${{ toJSON(needs.*.result) }}" in fanin
    assert all(f'--job "$name, shard {k}/{n})"' in fanin for k in range(1, n + 1))
    assert (f"ci_shards.py check shard-records --plan default-windows --shards {n} --min-selected {DEFAULT_MIN_SELECTED} "
            '--commit "${{ github.sha }}"') in fanin
    assert fanin.count("        if: always()") == 2
