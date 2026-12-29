"""A module named like the net-server tests runs with what exists frozen (tests/conftest.py ``_net_server_gc``)."""

import gc

import pytest

pytestmark = pytest.mark.fast


def test_a_net_test_module_runs_with_the_session_frozen() -> None:
    assert gc.get_freeze_count() > 1000
