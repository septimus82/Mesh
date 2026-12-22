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

import importlib
import os
import sys
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from typing import Any

from engine.mcp_server import tools

HAS_MCP = False
FastMCP: Any = None
# The optional SDK: mcp 1.x has FastMCP; 2.x renamed it MCPServer (tool(), resource() and run() are unchanged).
for _module, _name in (("mcp.server.fastmcp", "FastMCP"), ("mcp.server.mcpserver", "MCPServer")):
    try:  # pragma: no cover - exercised only when the optional SDK is installed
        FastMCP = getattr(importlib.import_module(_module), _name)
        HAS_MCP = True
        break
    except (ImportError, AttributeError):  # pragma: no cover - the import-guard path
        continue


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


def build_server(lifespan: Any = None) -> Any:
    """Construct the FastMCP server with all Mesh tools and resources.

    Raises :class:`RuntimeError` if the optional ``mcp`` SDK is not installed.
    """
    if not HAS_MCP or FastMCP is None:
        raise RuntimeError(
            "The 'mcp' SDK is not installed. Install it with: pip install mcp"
        )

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
    server.tool()(tools.debug_play_action)  # (D2: playing it, with the player's own controls)
    server.tool()(tools.debug_interaction)  # (D3A: why an object can or can't be used)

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
    server = build_server(lifespan=_prints_go_to_stderr)
    with _stdout_for_the_protocol():
        server.run()


if __name__ == "__main__":  # pragma: no cover - manual launch path
    main()
