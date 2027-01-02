"""FastMCP wiring + stdio entry point for the Mesh MCP server.

The ``mcp`` SDK is an *optional* dependency: this module imports it behind a
guard so the engine never hard-requires it. The actual tool logic lives in
:mod:`engine.mcp_server.tools` (plain, dependency-free, unit-tested). This file
only wires those functions into a FastMCP server and runs it over stdio.

Run it with::

    python -m engine.mcp_server.server

and point any MCP client (Claude Desktop/Code/Cursor) at that command.
"""

from __future__ import annotations

import base64
import functools
import importlib
import importlib.metadata
import importlib.util
import inspect
import json
import os
import re
import shlex
import sys
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Any

from engine.mcp_server import tools

SDK_REQUIREMENT = "mcp>=1.21.1"  # pyproject.toml's `mcp` extra; the oldest version that loads beside a current pydantic


def pip_command(python: str, *options: str) -> str:
    """What installs the SDK for ``python``, to paste as it is into a shell: a line alone, and on Windows, when the path
    needs quotes, a line for PowerShell and one for cmd."""
    if sys.platform != "win32":
        return shlex.join([python, "-m", "pip", "install", *options, SDK_REQUIREMENT])
    install = " ".join(["-m pip install", *options, f'"{SDK_REQUIREMENT}"'])
    if re.fullmatch(r"[\w.:\\~-]+", python):
        return f"{python} {install}"  # (both shells run it)
    # No quoted form runs in both: PowerShell takes a line that starts with a quote for a text, cmd has no `&`, and quotes
    # that start later (C:\"a folder\python.exe") break in cmd for a virtual environment made by Python 3.12 or older.
    escaped = python.replace("'", "''")
    return f"in PowerShell:\n& '{escaped}' {install}\nor in cmd:\n\"{python}\" {install}"


def load_sdk() -> tuple[Any, str]:
    """The optional SDK's server class and "", or None and what is wrong and what to do about it: the one place that
    decides, for the server and `mesh mcp`. A command to run stands alone on its line."""
    reason: Exception | None = None
    # mcp 1.x has FastMCP; 2.x renamed it MCPServer (tool(), resource() and run() are unchanged).
    for _module, _name in (("mcp.server.fastmcp", "FastMCP"), ("mcp.server.mcpserver", "MCPServer")):
        try:
            return getattr(importlib.import_module(_module), _name), ""
        except Exception as exc:  # (a package that doesn't fit the ones beside it fails with any error)
            # The path a version doesn't have says nothing; the error inside the one it has does.
            if reason is None or getattr(reason, "name", None) == "mcp.server.fastmcp":
                reason = exc
    try:
        package = importlib.metadata.distribution("mcp")
    except importlib.metadata.PackageNotFoundError:
        return None, f"The 'mcp' package is not installed. To install it, run:\n{pip_command(sys.executable)}"
    found, folder = importlib.util.find_spec("mcp"), Path(str(package.locate_file("mcp"))).resolve()
    if found and found.origin and folder.is_dir() and not Path(found.origin).resolve().is_relative_to(folder):
        return None, (f"The 'mcp' package is installed (version {package.version}), but Python finds another 'mcp' before it: "
                      f"{found.origin}. Rename that file, or its folder if the folder is named mcp.")
    error = f"{type(reason).__name__}: {reason}".splitlines()[0].rstrip(".")
    return None, (f"The 'mcp' package is installed (version {package.version}) but won't load, because of this error: {error}. "
                  f"Mesh needs version {SDK_REQUIREMENT.removeprefix('mcp>=')} or newer, and working. To repair it, run:\n"
                  f"{pip_command(sys.executable, '--upgrade', '--force-reinstall')}")


FastMCP, SDK_PROBLEM = load_sdk()
HAS_MCP = FastMCP is not None


SERVER_NAME = "mesh"


@contextmanager
def _stdout_for_the_protocol() -> Iterator[None]:
    """Keep the process's stdout for the SDK, which opens ``sys.stdout``'s buffer as it starts: that becomes a private copy,
    and descriptor 1 (native code, child processes) points at stderr."""
    wire = os.fdopen(os.dup(1), "w", encoding="utf-8")
    try:
        os.dup2(2, 1)
    except OSError:  # (started with no stderr)
        nowhere = os.open(os.devnull, os.O_WRONLY)
        os.dup2(nowhere, 1)
        os.close(nowhere)
    sys.stdout = wire
    yield  # (holds ``wire`` while the server runs: dropped, it would close the stream the SDK writes to)


@asynccontextmanager
async def _prints_go_to_stderr(_server: Any) -> AsyncIterator[dict[str, Any]]:
    """The server's lifespan: it starts after the SDK has opened its stdout and before the first request, so from here a
    ``print`` in a tool (the scaffold's "Created new scene", the prefab loader's counts) can't break the JSON-RPC stream."""
    sys.stdout = sys.stderr
    yield {}


def _with_picture(look: Callable[..., dict[str, Any]]) -> Callable[..., Any]:
    """``debug_look`` or ``look_at_room`` for the SDK: its words as text and its picture as an image the client shows its model. (No return
    type: the SDK would make a schema of one, and an image fits none.)"""
    @functools.wraps(look)
    def shown(*args: Any, **kwargs: Any) -> Any:
        answer = look(*args, **kwargs)
        picture = answer.pop("picture", None)
        if picture is None:
            return [answer]
        image = vars(sys.modules[FastMCP.__module__.rpartition(".")[0]])["Image"]  # (the SDK's package, 1.x and 2.x)
        return [answer, image(data=base64.b64decode(picture["data"]), format=picture["mime_type"].partition("/")[2])]

    vars(shown)["__signature__"] = inspect.signature(look).replace(return_annotation=inspect.Signature.empty)
    return shown


def _with_look(act: Callable[..., dict[str, Any]]) -> Callable[..., Any]:
    """``debug_play_action`` for the SDK: as it is; with ``look``, its picture as an image beside the same words."""
    @functools.wraps(act)
    def played(*args: Any, **kwargs: Any) -> Any:
        answer = act(*args, **kwargs)
        picture = answer.pop("picture", None)
        if picture is None:
            return answer
        return importlib.import_module("mcp.types").CallToolResult.model_validate({"structuredContent": answer, "content": [
            {"type": "text", "text": json.dumps(answer, indent=2)},
            {"type": "image", "data": picture["data"], "mimeType": picture["mime_type"]}]})

    return played


def build_server(lifespan: Any = None) -> Any:
    """Construct the FastMCP server with all Mesh tools and resources.

    Raises :class:`RuntimeError` if the optional ``mcp`` SDK is not installed or won't load.
    """
    if not HAS_MCP or FastMCP is None:
        raise RuntimeError(f"The Mesh MCP server can't start without the 'mcp' package. {SDK_PROBLEM}")

    server = FastMCP(SERVER_NAME, lifespan=lifespan)

    # Read tools (the AI's eyes).
    server.tool()(tools.list_scenes)
    server.tool()(tools.read_scene)
    server.tool()(tools.list_entities)
    server.tool()(tools.inspect_entity)
    server.tool()(tools.list_lights)
    server.tool()(tools.list_quests)
    server.tool()(tools.inspect_quest)
    server.tool()(tools.read_dialogue)
    server.tool()(tools.read_world)
    server.tool()(tools.read_tilemap)
    server.tool()(tools.list_prefabs)
    server.tool()(tools.list_behaviours)

    # Action tools (the AI's hands).
    server.tool()(tools.create_scene)
    server.tool()(tools.add_entity_from_prefab)
    server.tool()(tools.live_add_entity_from_prefab)
    server.tool()(tools.live_read_scene)
    server.tool()(tools.live_stage_proposal)
    server.tool()(tools.live_accept_proposal)
    server.tool()(tools.live_reject_proposal)

    # Batch action: the full op surface in one call, with validation feedback.
    server.tool()(tools.list_op_types)
    server.tool()(tools.apply_ops)

    # One authoring API, shared with Mesh Studio and the `mesh author` command.
    server.tool()(tools.authoring_operations)
    server.tool()(tools.read_project)
    server.tool()(tools.propose_changes)
    server.tool()(tools.apply_changes)
    server.tool()(tools.proposal_status)
    server.tool()(tools.withdraw_proposal)
    server.tool()(tools.request_status)  # (#462 S3: a change whose outcome wasn't known when it was answered)

    # Runtime debugging: the game running in a Mesh Studio play-test (D1).
    server.tool()(tools.debug_runtime_snapshot)
    server.tool()(tools.debug_start_playtest)
    server.tool()(tools.debug_stop_playtest)
    server.tool()(_with_look(tools.debug_play_action))  # (D2: playing it, with the player's own controls)
    server.tool()(_with_picture(tools.debug_look))  # (the running game's picture, as an image)
    server.tool()(_with_picture(tools.look_at_room))  # (a room being edited, through the game's camera)
    server.tool()(tools.debug_interaction)  # (D3A: why an object can or can't be used)
    server.tool()(tools.debug_inspect)  # (what one character is doing now, and why)

    # Safety.
    server.tool()(tools.validate_scene)
    server.tool()(tools.playability_check)

    # Context resource: instant expertise on connect.
    @server.resource("mesh://overview")
    def overview() -> str:
        return tools.engine_overview_json()

    return server


def main() -> None:
    """Build the server and serve it over stdio. Stdout carries the protocol and nothing else."""
    if not HAS_MCP:
        sys.exit(f"[Mesh][MCP] The server can't start. {SDK_PROBLEM}")  # (on stderr, which a client keeps in its log)
    server = build_server(lifespan=_prints_go_to_stderr)
    with _stdout_for_the_protocol():
        server.run()


if __name__ == "__main__":  # pragma: no cover - manual launch path
    main()
