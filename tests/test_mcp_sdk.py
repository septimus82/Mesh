"""TD5-A4: the optional ``mcp`` package: the oldest version Mesh declares is one that works, and a missing package and a
broken one get different messages, from one place, wherever Mesh starts or installs the server.

The round trip runs in CI's Linux pytest shard on the newest ``mcp`` and again on the oldest allowed (ci.yml)."""

from __future__ import annotations

import asyncio
import importlib
import importlib.metadata
import json
import os
import subprocess
import sys
import tomllib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from engine.mcp_server import server
from mesh_cli import main
from mesh_cli.mcp_setup import build_mesh_server_entry

pytestmark = pytest.mark.integration

REPO = Path(__file__).resolve().parents[1]
WITH = f"(with the Python that runs Mesh: {sys.executable})"
MISSING = f"The 'mcp' package is not installed. To install it, run: python -m pip install \"mcp>=1.21.1\" {WITH}"
BROKEN = (
    "The 'mcp' package is installed (version 1.19.0) but won't load, because of this error: ImportError: cannot import "
    "name 'eval_type_backport'. Mesh needs version 1.21.1 or newer, and working. To repair it, run: "
    f"python -m pip install --upgrade --force-reinstall \"mcp>=1.21.1\" {WITH}")
MESSAGES = {"missing": MISSING, "broken": BROKEN, "broken 2.x": BROKEN, "working": ""}
RAISES = 'raise ImportError("cannot import name \'eval_type_backport\'.\\nand a second line")\n'
SERVER = {"broken": ("fastmcp", RAISES), "broken 2.x": ("mcpserver", RAISES), "working": ("fastmcp", "class FastMCP: ...\n")}


def _fake_package(site: Path, state: str) -> Path:
    module, code = SERVER[state]
    for file, text in (("mcp/__init__.py", ""), ("mcp/server/__init__.py", ""), (f"mcp/server/{module}.py", code),
                       ("mcp-1.19.0.dist-info/METADATA", "Metadata-Version: 2.1\nName: mcp\nVersion: 1.19.0\n")):
        (site / file).parent.mkdir(parents=True, exist_ok=True)
        (site / file).write_text(text, encoding="utf-8")
    return site


@pytest.fixture(params=MESSAGES)
def package(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """This process with the ``mcp`` package missing, broken or working, whatever this environment has."""
    def loaded() -> list[str]:
        return [name for name in sys.modules if name.split(".")[0] == "mcp"]

    real = {name: sys.modules.pop(name) for name in loaded()}
    if request.param == "missing":
        def version(name: str) -> str:
            raise importlib.metadata.PackageNotFoundError(name)

        monkeypatch.setitem(sys.modules, "mcp", None)  # (an import of it raises ModuleNotFoundError)
        monkeypatch.setattr(importlib.metadata, "version", version)
    else:
        monkeypatch.syspath_prepend(str(_fake_package(tmp_path / "site", request.param)))
    sdk, problem = server.load_sdk()
    monkeypatch.setattr(server, "FastMCP", sdk)
    monkeypatch.setattr(server, "HAS_MCP", sdk is not None)
    monkeypatch.setattr(server, "SDK_PROBLEM", problem)
    yield request.param
    for name in loaded():
        del sys.modules[name]
    sys.modules.update(real)


def test_each_state_has_its_own_message(package: str) -> None:
    assert server.SDK_PROBLEM == MESSAGES[package]
    assert server.HAS_MCP is (package == "working")


def test_the_server_says_what_is_wrong_and_nothing_on_stdout(package: str, capfd: pytest.CaptureFixture[str]) -> None:
    if package == "working":
        return  # (it starts: the round trip below)
    with pytest.raises(SystemExit) as stopped:
        server.main()
    assert str(stopped.value).endswith(MESSAGES[package])
    with pytest.raises(RuntimeError) as refused:
        server.build_server()
    assert str(refused.value).endswith(MESSAGES[package])
    assert capfd.readouterr().out == ""


def test_install_and_config_say_when_the_server_cannot_start(
        package: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.chdir(tmp_path)
    config = tmp_path / "client.json"
    assert main(["mcp", "install", "--config-path", str(config)]) == 0
    assert "mesh" in json.loads(config.read_text(encoding="utf-8"))["mcpServers"]
    said = capsys.readouterr().out
    assert main(["mcp", "config"]) == 0
    printed = capsys.readouterr()
    assert "mesh" in json.loads(printed.out)["mcpServers"]  # (stdout stays a snippet to paste)
    if package == "working":
        assert "package" not in said and "can't start" not in said and printed.err == ""
        return
    assert MESSAGES[package] in said and "The server can't start yet" in said
    assert said.index(MESSAGES[package]) < said.index("restart Claude Desktop")
    assert MESSAGES[package] in printed.err


def test_a_client_that_starts_a_broken_server_gets_the_message_on_stderr_only(tmp_path: Path) -> None:
    site = _fake_package(tmp_path / "site", "broken")
    entry = build_mesh_server_entry(tmp_path, sys.executable)
    done = subprocess.run([entry["command"], *entry["args"]], cwd=entry["cwd"], stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, timeout=120, check=False,
                          env={**os.environ, "PYTHONPATH": f"{site}{os.pathsep}{REPO}"})
    assert (done.returncode, done.stdout) == (1, "")
    assert done.stderr.strip().endswith(BROKEN) and "Traceback" not in done.stderr


def test_the_declared_range_is_the_one_mesh_says_and_ci_tests() -> None:
    extras = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]["optional-dependencies"]
    assert extras["mcp"] == [server.SDK_REQUIREMENT]
    oldest = server.SDK_REQUIREMENT.removeprefix("mcp>=")
    ci = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    step = ci[ci.index("- name: MCP round trip on the oldest allowed SDK (Linux)"):].split("\n\n", 1)[0]
    assert "if: runner.os != 'Windows' && matrix.shard_index == 1\n" in step
    assert "shell: bash\n" in step  # (-e: a failed install stops it; pwsh would go on and test the newest again)
    assert 'MESH_REQUIRE_MCP: "1"' in step
    assert f'python -m pip install "mcp=={oldest}"\n' in step
    assert "xvfb-run -a python -m pytest -q tests/test_mcp_sdk.py -k round_trip" in step
    assert not any(soft in step for soft in ("||", "exit 0", "continue-on-error"))
    assert f"`mcp` {oldest} or newer" in (REPO / "docs" / "mcp_server.md").read_text(encoding="utf-8")


def test_round_trip_with_the_real_sdk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The configured command, started as a client starts it: list its tools, call one that only reads."""
    if not server.HAS_MCP:
        if os.environ.get("MESH_REQUIRE_MCP") == "1":
            pytest.fail(server.SDK_PROBLEM)
        pytest.skip("optional mcp SDK not installed")
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    (tmp_path / "scenes").mkdir()
    (tmp_path / "scenes" / "cave.json").write_text("{}", encoding="utf-8")
    (tmp_path / "config.json").write_text("{}", encoding="utf-8")
    entry = build_mesh_server_entry(tmp_path, sys.executable)
    log = tmp_path / "stderr.txt"

    async def talk() -> tuple[set[str], str]:
        command = StdioServerParameters(**entry, env={**os.environ, "PYTHONPATH": str(REPO)})
        with log.open("w", encoding="utf-8") as errors:
            async with stdio_client(command, errlog=errors) as (read, write), ClientSession(read, write) as session:
                await session.initialize()
                listed = await session.list_tools()
                answer = await session.call_tool("list_scenes", {})
                return {tool.name for tool in listed.tools}, "\n".join(part.text for part in answer.content)

    try:
        names, scenes = asyncio.run(asyncio.wait_for(talk(), 120))
    except Exception as exc:
        raise AssertionError("the round trip failed; the server said:\n" + log.read_text(encoding="utf-8")) from exc
    assert "cave.json" in scenes

    registered: set[str] = set()

    class Recorder:
        def __init__(self, *_: Any, **__: Any) -> None: ...

        def tool(self) -> Any:
            return lambda function: registered.add(function.__name__)

        def resource(self, _uri: str) -> Any:
            return lambda function: function

    monkeypatch.setattr(server, "FastMCP", Recorder)
    server.build_server()
    assert names == registered and len(names) >= 35
