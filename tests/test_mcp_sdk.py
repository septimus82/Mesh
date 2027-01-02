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
import venv
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from engine.mcp_server import server
from mesh_cli import main, mcp_setup
from mesh_cli.mcp_setup import build_mesh_server_entry

pytestmark = pytest.mark.integration

REPO = Path(__file__).resolve().parents[1]
MISSING = f"The 'mcp' package is not installed. To install it, run:\n{server.pip_command(sys.executable)}"
BROKEN = (
    "The 'mcp' package is installed (version 1.19.0) but won't load, because of this error: {}: cannot import "
    "name 'eval_type_backport'. Mesh needs version 1.21.1 or newer, and working. To repair it, run:\n"
    + server.pip_command(sys.executable, "--upgrade", "--force-reinstall"))
SHADOWED = ("The 'mcp' package is installed (version 1.19.0), but Python finds another 'mcp' before it: {}. Rename that file, or "
            "its folder if the folder is named mcp.")
RAISES = 'raise {}("cannot import name \'eval_type_backport\'.\\nand a second line")\n'
MESSAGES = {"missing": MISSING, "broken": BROKEN.format("ImportError"), "broken 2.x": BROKEN.format("ImportError"),
            "wrong pydantic-core": BROKEN.format("SystemError"), "shadowed": SHADOWED, "working": ""}
SERVER = {"broken": ("fastmcp", RAISES.format("ImportError")), "broken 2.x": ("mcpserver", RAISES.format("ImportError")),
          "wrong pydantic-core": ("mcpserver", RAISES.format("SystemError")),
          "shadowed": ("fastmcp", "class FastMCP: ...\n"), "working": ("fastmcp", "class FastMCP: ...\n")}


def _fake_package(site: Path, state: str) -> Path:
    module, code = SERVER[state]
    for file, text in (("mcp/__init__.py", ""), ("mcp/server/__init__.py", ""), (f"mcp/server/{module}.py", code),
                       ("mcp-1.19.0.dist-info/METADATA", "Metadata-Version: 2.1\nName: mcp\nVersion: 1.19.0\n")):
        (site / file).parent.mkdir(parents=True, exist_ok=True)
        (site / file).write_text(text, encoding="utf-8")
    return site


@pytest.fixture(params=MESSAGES)
def message(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """This process with the ``mcp`` package missing, broken, hidden by a project's own mcp.py or working, whatever this
    environment has: the message that belongs to it ("" for a working one)."""
    def loaded() -> list[str]:
        return [name for name in sys.modules if name.split(".")[0] == "mcp"]

    real = {name: sys.modules.pop(name) for name in loaded()}
    if request.param == "missing":
        def distribution(name: str) -> None:
            raise importlib.metadata.PackageNotFoundError(name)

        monkeypatch.setitem(sys.modules, "mcp", None)  # (an import of it raises ModuleNotFoundError)
        monkeypatch.setattr(importlib.metadata, "distribution", distribution)
    else:
        monkeypatch.syspath_prepend(str(_fake_package(tmp_path / "site", request.param)))
    if request.param == "shadowed":
        (tmp_path / "game").mkdir()
        (tmp_path / "game" / "mcp.py").write_text("", encoding="utf-8")
        monkeypatch.syspath_prepend(str(tmp_path / "game"))
    sdk, problem = server.load_sdk()
    monkeypatch.setattr(server, "FastMCP", sdk)
    monkeypatch.setattr(server, "HAS_MCP", sdk is not None)
    monkeypatch.setattr(server, "SDK_PROBLEM", problem)
    yield MESSAGES[request.param].format(tmp_path / "game" / "mcp.py")
    for name in loaded():
        del sys.modules[name]
    sys.modules.update(real)


def test_each_state_has_its_own_message(message: str) -> None:
    assert server.SDK_PROBLEM == message
    assert server.HAS_MCP is (message == "")


def test_the_server_says_what_is_wrong_and_nothing_on_stdout(message: str, capfd: pytest.CaptureFixture[str]) -> None:
    if not message:
        return  # (it starts: the round trip below)
    with pytest.raises(SystemExit) as stopped:
        server.main()
    assert str(stopped.value).endswith(message)
    with pytest.raises(RuntimeError) as refused:
        server.build_server()
    assert str(refused.value).endswith(message)
    assert capfd.readouterr().out == ""


def test_install_and_config_say_when_the_server_cannot_start(
        message: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.chdir(tmp_path)
    config = tmp_path / "client.json"
    assert main(["mcp", "install", "--config-path", str(config)]) == 0
    assert "mesh" in json.loads(config.read_text(encoding="utf-8"))["mcpServers"]
    said = capsys.readouterr().out
    assert main(["mcp", "config"]) == 0
    printed = capsys.readouterr()
    assert "mesh" in json.loads(printed.out)["mcpServers"]  # (stdout stays a snippet to paste)
    if not message:
        assert "package" not in said and "can't start" not in said and printed.err == ""
        return
    assert message + "\n" in said and "The server can't start yet" in said
    assert said.index(message) < said.index("restart Claude Desktop")
    assert printed.err.endswith(message + "\n")


def test_a_client_that_starts_a_broken_server_gets_the_message_on_stderr_only(tmp_path: Path) -> None:
    site = _fake_package(tmp_path / "site", "broken")
    entry = build_mesh_server_entry(tmp_path, sys.executable)
    done = subprocess.run([entry["command"], *entry["args"]], cwd=entry["cwd"], stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, timeout=120, check=False,
                          env={**os.environ, "PYTHONPATH": f"{site}{os.pathsep}{REPO}"})
    assert (done.returncode, done.stdout) == (1, "")
    assert done.stderr.strip().endswith(BROKEN.format("ImportError")) and "Traceback" not in done.stderr


def test_install_writes_nothing_when_the_servers_own_code_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken() -> str:
        raise ImportError("a bug in the server's own code")

    monkeypatch.setattr(mcp_setup, "_sdk_problem", broken)
    with pytest.raises(ImportError, match="own code"):
        main(["mcp", "install", "--config-path", str(tmp_path / "client.json")])
    assert list(tmp_path.iterdir()) == []


def test_the_printed_command_runs_mesh_python_when_pasted_into_a_shell(tmp_path: Path) -> None:
    """Its path has a space, brackets, a quote and a $; what follows is what the shell passes on (pip itself isn't run here)."""
    folder = tmp_path / "it's a $HOME folder (x86)"
    venv.create(folder, with_pip=False)
    python = folder / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    lines = server.pip_command(str(python), "--upgrade").splitlines()
    echo = tmp_path / "echo.py"
    echo.write_text("import json, sys\nprint(json.dumps([sys.prefix, *sys.argv[1:]]))\n", encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(tmp_path)}
    if sys.platform == "win32":
        assert lines[::2] == ["in PowerShell:", "or in cmd:"]
        shells = [(["powershell", "-NoProfile", "-Command", "-"], lines[1]), (["cmd", "/d", "/q"], lines[3])]
    else:
        shells = [(["sh"], *lines)]
    for shell, line in shells:
        done = subprocess.run(shell, input=line.replace("-m pip", "-m echo") + "\n", capture_output=True, text=True, timeout=120,
                              errors="replace", check=False, cwd=tmp_path, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        assert '["' in done.stdout, (shell, done.stdout, done.stderr)
        prefix, *arguments = json.JSONDecoder().raw_decode(done.stdout[done.stdout.index('["'):])[0]
        assert Path(prefix).samefile(folder) and arguments == ["install", "--upgrade", server.SDK_REQUIREMENT], shell
    plain = "C:\\Users\\me\\Python313\\python.exe" if sys.platform == "win32" else "/usr/bin/python3"
    command = server.pip_command(plain)
    assert command.startswith(plain + " -m pip install ") and "\n" not in command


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


@pytest.mark.filterwarnings("ignore:Field 'lifespan' has an incomplete definition")  # (the oldest SDK's own settings)
def test_round_trip_of_a_picture_reaches_the_client_as_an_image(monkeypatch: pytest.MonkeyPatch) -> None:
    """``debug_look`` and ``look_at_room``: the words as text and the picture as an image, with whichever SDK is installed."""
    if not server.HAS_MCP:
        if os.environ.get("MESH_REQUIRE_MCP") == "1":
            pytest.fail(server.SDK_PROBLEM)
        pytest.skip("optional mcp SDK not installed")
    asked: list[dict[str, Any]] = []

    def debug_look(width: int = 960, box: list[float] | None = None, picture: bool = True, root: str = ".") -> dict[str, Any]:
        asked.append({"width": width, "box": box})
        return {"ok": True, "size": [1, 1], **({"picture": {"mime_type": "image/png", "data": "iVBORw0KGgo="}} if picture else {})}

    def look_at_room(room: str = "", at: str = "player_start", picture: bool = True) -> dict[str, Any]:
        return {**debug_look(picture=picture), "room": room, "at": at}

    monkeypatch.setattr(server.tools, "debug_look", debug_look)
    monkeypatch.setattr(server.tools, "look_at_room", look_at_room)
    built = server.build_server()

    def call(tool: str = "debug_look", **arguments: Any) -> list[Any]:
        answer = asyncio.run(built.call_tool(tool, arguments))
        return list(getattr(answer, "content", answer[0] if isinstance(answer, tuple) else answer))

    words, image = call(width=640, box=[1, 2, 30, 40])
    assert json.loads(words.text) == {"ok": True, "size": [1, 1]} and asked == [{"width": 640, "box": [1, 2, 30, 40]}]
    sent = image.model_dump(by_alias=True)
    assert (sent["type"], sent["mimeType"], sent["data"]) == ("image", "image/png", "iVBORw0KGgo=")
    assert [part.type for part in call(picture=False)] == ["text"]
    words, image = call("look_at_room", room="Shop", at="door")
    assert json.loads(words.text) == {"ok": True, "size": [1, 1], "room": "Shop", "at": "door"} and image.type == "image"


@pytest.mark.filterwarnings("ignore:Field 'lifespan' has an incomplete definition")  # (the oldest SDK's own settings)
def test_round_trip_of_an_action_with_look_has_the_picture_and_one_without_is_as_before(monkeypatch: pytest.MonkeyPatch) -> None:
    if not server.HAS_MCP:
        if os.environ.get("MESH_REQUIRE_MCP") == "1":
            pytest.fail(server.SDK_PROBLEM)
        pytest.skip("optional mcp SDK not installed")

    def debug_play_action(action: str, look: bool = False) -> dict[str, Any]:
        return {"ok": True, "action": {"action": action},
                **({"look": {"size": [1, 1]}, "picture": {"mime_type": "image/png", "data": "iVBORw0KGgo="}} if look else {})}

    monkeypatch.setattr(server.tools, "debug_play_action", debug_play_action)
    built = server.build_server()
    plain = server.FastMCP("plain")
    plain.tool()(debug_play_action)

    def call(at: Any, **arguments: Any) -> tuple[list[dict[str, Any]], Any]:
        answer = asyncio.run(at.call_tool("debug_play_action", arguments))
        content = getattr(answer, "content", answer[0] if isinstance(answer, tuple) else answer)
        structured = answer[1] if isinstance(answer, tuple) else getattr(answer, "structuredContent", getattr(answer, "structured_content", None))
        return [part.model_dump(by_alias=True) for part in content], structured

    def listed(at: Any) -> dict[str, Any]:
        return next(t.model_dump(by_alias=True) for t in asyncio.run(at.list_tools()) if t.name == "debug_play_action")

    assert call(built, action="wait") == call(plain, action="wait") and listed(built) == listed(plain)
    (words, image), structured = call(built, action="wait", look=True)
    want = {"ok": True, "action": {"action": "wait"}, "look": {"size": [1, 1]}}
    assert json.loads(words["text"]) == want == structured
    assert (image["type"], image["mimeType"], image["data"]) == ("image", "image/png", "iVBORw0KGgo=")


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
