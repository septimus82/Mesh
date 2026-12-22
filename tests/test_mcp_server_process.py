"""TD4-L-b4: the MCP server as it really runs: a child process serving JSON-RPC over stdio, its tools called one after
another. What it has loaded by then (the import graph can't follow the behaviour loader's computed names,
test_layer_boundaries' known gap), and that stdout carries the protocol and nothing else.

Served twice: by the installed ``mcp`` SDK, and by a stand-in for its 1.x transport, which writes to ``sys.stdout``'s own
buffer (the 2.x one moves descriptor 1 away while it serves) and which every lane can run."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, NamedTuple

import pytest

from tests.test_layer_boundaries import REPO, _forbidden, _matches, _subsystem_of

pytestmark = pytest.mark.integration

ENTRY = "engine.mcp_server.server"

# argv: where to write the loaded modules, "sdk" or "1.x"
CHILD = """
import asyncio, atexit, json, os, subprocess, sys
from contextlib import nullcontext
from io import TextIOWrapper
from engine.mcp_server import server, tools

class Transport1x:
    def __init__(self, name, lifespan=None):
        self.tools, self.lifespan = {}, lifespan
    def tool(self):
        return lambda f: self.tools.setdefault(f.__name__, f)
    def resource(self, uri):
        return lambda f: f
    def run(self):
        asyncio.run(self.serve(TextIOWrapper(sys.stdout.buffer, encoding="utf-8")))
    async def serve(self, wire):
        async with self.lifespan(self) if self.lifespan else nullcontext():
            for line in sys.stdin:
                message = json.loads(line)
                if "id" in message:
                    call = message["params"] if message["method"] == "tools/call" else None
                    out = json.dumps(self.tools[call["name"]](**call["arguments"])) if call else "{}"
                    result = {"content": [{"type": "text", "text": out}]}
                    wire.write(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}) + "\\n")
                    wire.flush()

def list_scenes() -> str:
    print("a print")
    sys.stdout.flush()
    os.write(1, b"native code\\n")
    subprocess.run([sys.executable, "-c", "print('a child process')"], stdin=subprocess.DEVNULL, check=True)
    return "said"

tools.list_scenes = list_scenes
if sys.argv[2] == "1.x":
    server.HAS_MCP, server.FastMCP = True, Transport1x
atexit.register(lambda: open(sys.argv[1], "w").write(json.dumps([m for m in sys.modules if m.split(".")[0] == "engine"])))
server.main()
"""


class Served(NamedTuple):
    lines: list[str]  # everything the server wrote to stdout
    replies: dict[str, str]  # tool -> its result's text
    loaded: list[str]  # the engine modules it held when it ended
    errors: str


@pytest.fixture(scope="module", params=["1.x", "sdk"])
def served(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Served:
    if request.param == "sdk" and importlib.util.find_spec("mcp") is None:
        if os.environ.get("MESH_REQUIRE_MCP") == "1":  # (CI's Linux pytest job installs it, #649)
            pytest.fail("MESH_REQUIRE_MCP=1 but the mcp SDK isn't installed")
        pytest.skip("optional mcp SDK not installed")
    folder = tmp_path_factory.mktemp("mcp")
    project, modules = folder / "game", folder / "modules.json"
    (project / "assets").mkdir(parents=True)
    (project / "scenes").mkdir()
    (project / "config.json").write_text("{}", encoding="utf-8")
    crate = {"id": "crate", "display_name": "Crate", "entity": {"sprite": "crate.png", "behaviours": []}}
    (project / "assets" / "prefabs.json").write_text(json.dumps([crate]), encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(REPO)}
    lines: list[str] = []
    replies: dict[str, str] = {}
    with (folder / "stderr.txt").open("wb") as errors, subprocess.Popen(
            [sys.executable, "-c", CHILD, str(modules), request.param], cwd=project, env=env, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=errors, text=True, encoding="utf-8") as server:
        assert server.stdin is not None and server.stdout is not None
        deadline = threading.Timer(120, server.kill)
        deadline.start()

        def ask(number: int, method: str, params: dict[str, Any]) -> dict[str, Any]:
            server.stdin.write(json.dumps({"jsonrpc": "2.0", "id": number, "method": method, "params": params}) + "\n")
            server.stdin.flush()
            for line in server.stdout:
                lines.append(line.rstrip("\n"))
                if line.startswith("{") and json.loads(line).get("id") == number:
                    return json.loads(line)["result"]
            raise AssertionError(f"the server ended before it answered {method}:\n" + _text(folder / "stderr.txt"))

        try:
            ask(0, "initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                  "clientInfo": {"name": "test", "version": "0"}})
            server.stdin.write('{"jsonrpc": "2.0", "method": "notifications/initialized"}\n')
            for number, (tool, arguments) in enumerate((
                    ("list_scenes", {}), ("list_behaviours", {}), ("create_scene", {"name": "cave"}),
                    ("add_entity_from_prefab", {"scene_path": "cave.json", "prefab_name": "Crate", "x": 1, "y": 2}),
                    ("validate_scene", {"scene_path": "cave.json"})), start=1):
                content = ask(number, "tools/call", {"name": tool, "arguments": arguments})["content"]
                replies[tool] = "\n".join(part["text"] for part in content)
            server.stdin.close()
            lines += [line.rstrip("\n") for line in server.stdout]  # (what it still holds is flushed as it ends)
            server.wait()
        finally:
            deadline.cancel()
            server.kill()
    return Served(lines, replies, json.loads(modules.read_text(encoding="utf-8")), _text(folder / "stderr.txt"))


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def test_the_tools_did_their_work(served: Served) -> None:
    """The two tests below mean nothing if the calls fail early."""
    assert "BreedingShrineZone" in served.replies["list_behaviours"] and "MainMenuBehaviour" in served.replies["list_behaviours"]
    for tool in ("create_scene", "add_entity_from_prefab", "validate_scene"):
        assert json.loads(served.replies[tool])["ok"] is True, served.replies[tool]


def test_only_the_protocol_reaches_stdout(served: Served) -> None:
    stray = [line for line in served.lines if not line.startswith('{"')]
    assert not stray, f"the MCP server wrote this into the JSON-RPC stream: {stray}"
    for said in ("a print", "native code", "a child process", "Created new scene"):
        assert said in served.errors  # (to stderr, not lost)


def test_the_running_server_loads_no_legacy_editor_and_no_overlay(served: Served) -> None:
    owner = _subsystem_of()
    assert "engine.behaviours.breeding_shrine_zone" in served.loaded and "legacy_editor" in owner.values()
    found = set(_forbidden(ENTRY, served.loaded)) | {
        m for m in served.loaded if owner.get(m) == "legacy_editor" or _matches(m, ("engine.ui", "engine.monster.battle_mode"))}
    assert not found, ("The running MCP server loaded the legacy editor, an overlay or the engine.ui package that loads them. A "
                       f"behaviour or a tool imports it: import the narrower module instead.\n{sorted(found)}")
