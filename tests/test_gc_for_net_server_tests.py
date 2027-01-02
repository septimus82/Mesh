"""The helper that keeps a full garbage collection from stopping a test's own net server (tests/net_gc.py)."""

from __future__ import annotations

import asyncio
import gc

import pytest

from tests.net_gc import is_net_test_module, server_safe_gc


def _seen_by_collections(thing: object) -> bool:
    """Whether a full collection would look at ``thing`` (frozen objects are left out of ``gc.get_objects``)."""
    return any(o is thing for o in gc.get_objects())


@pytest.mark.integration  # (a full collection of the whole test heap: 2 s)
def test_it_freezes_what_exists_and_always_unfreezes_also_when_the_test_fails() -> None:
    sentinel = [object()]  # (made before: what a session already holds)
    assert _seen_by_collections(sentinel)
    with server_safe_gc():
        assert not _seen_by_collections(sentinel)
    assert _seen_by_collections(sentinel)
    with pytest.raises(RuntimeError), server_safe_gc():
        raise RuntimeError("a failing test")
    assert _seen_by_collections(sentinel)


@pytest.mark.fast
def test_nested_uses_share_the_outer_freeze() -> None:
    sentinel = [object()]
    with server_safe_gc():
        with server_safe_gc():
            assert not _seen_by_collections(sentinel)
        assert not _seen_by_collections(sentinel), "the inner one did not unfreeze the outer one's objects"
    assert _seen_by_collections(sentinel)


@pytest.mark.fast
def test_the_modules_that_host_a_server_are_the_ones_it_applies_to() -> None:
    assert is_net_test_module("tests.test_mesh_net_hd2d_gpu") and is_net_test_module("tests.test_net_delay_proxy")
    assert not is_net_test_module("tests.test_dialogue_items")


@pytest.mark.fast
def test_a_forced_full_collection_while_a_server_runs_looks_at_almost_nothing() -> None:
    """The count a full collection looks at, not seconds: with a big heap in the process, it is the heap's size without
    the helper and a few objects with it."""
    heap = [[i] for i in range(300_000)]  # (what a session holds, in miniature)
    seen: dict[str, int] = {}

    async def scenario() -> int:
        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            writer.write(await reader.read(4))
            await writer.drain()
            writer.close()

        server = await asyncio.start_server(handle, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        seen["tracked"] = len(gc.get_objects())  # (what a full collection would look at, now)
        gc.collect()  # (a collection coming due while the server runs)
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"ping")
        answer = await reader.read(4)
        writer.close()
        server.close()
        await server.wait_closed()
        return len(answer)

    without = len(gc.get_objects())
    with server_safe_gc():
        assert asyncio.run(scenario()) == 4, "the server still answers"
    assert without > 300_000
    assert seen["tracked"] < without / 20, (seen["tracked"], without)
    del heap
