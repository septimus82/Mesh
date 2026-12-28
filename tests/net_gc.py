"""Keeps a full garbage collection from stopping a test's own net server.

Why this is here: the server of these tests runs inside the pytest process, beside everything a test session holds
(about 2.9 million objects by the time the online tests run). When Python runs a full collection of that, the server's
loop stands still for seconds (1.8 s measured on a fast PC, so well past 5 s on a slow runner), and past 5 s every player
is dropped (wire.read: "Disconnected (TimeoutError)"). Which test it falls in follows the number of objects made before
it, so any commit can move it (the three tests of tests/test_mesh_net_hd2d_gpu.py failed on CI that way, with nothing of
theirs changed). So: what exists is collected once, then left out of every collection while a net server runs, and put
back afterwards, also when the test fails. No time limit is changed and nothing is retried.
Applied to every module that hosts a net server by the ``_net_server_gc`` fixture of tests/conftest.py."""
from __future__ import annotations

import gc
from collections.abc import Iterator
from contextlib import contextmanager

_collected = False
_depth = 0


def is_net_test_module(name: str) -> bool:
    """The test modules that run a net server inside pytest (tests/test_mesh_net*.py, tests/test_net_*.py)."""
    stem = name.rsplit(".", 1)[-1]
    return stem.startswith(("test_mesh_net", "test_net_"))


@contextmanager
def server_safe_gc() -> Iterator[None]:
    """Collect once per session, freeze everything alive, unfreeze on the way out (nested uses share the outer freeze)."""
    global _collected, _depth
    if _depth == 0:
        if not _collected:
            gc.collect()
            _collected = True
        gc.freeze()
    _depth += 1
    try:
        yield
    finally:
        _depth -= 1
        if _depth == 0:
            gc.unfreeze()
