from __future__ import annotations

from engine.log_utils import get_log_once_count, log_once
from engine.singletons import get_registry, reset_registry_for_tests


def test_registry_reset_propagates_seed_deterministically() -> None:
    registry_a = reset_registry_for_tests(seed=12345)
    seq_a = [registry_a.rng_service.randint(0, 10_000) for _ in range(8)]

    registry_b = reset_registry_for_tests(seed=12345)
    seq_b = [registry_b.rng_service.randint(0, 10_000) for _ in range(8)]

    assert seq_a == seq_b


def test_registry_reset_clears_known_mutable_singletons() -> None:
    """What the registry owns: the RNG streams and the log-once memory, cleared by its reset. The caches of the action
    table, the behaviour loader, the encounter themes and the legacy editor's warn-once are their own modules' (TD3-T3f,
    owner decision 2026-12-20 Q1)."""
    registry = reset_registry_for_tests(seed=7)
    first_draws = [registry.get_rng_stream("t3f.a").randint(0, 10_000) for _ in range(4)]
    registry.get_rng_stream("t3f.b")
    assert log_once("t3f.registry", "first") is True
    assert log_once("t3f.registry", "second") is False

    before = get_registry().snapshot_singletons()
    assert before["rng_stream_count"] == 2
    assert before["log_once_seen"] == 1
    assert before["log_once_keys"] == 1
    assert get_log_once_count("t3f.registry") == 2

    registry.reset_mutable_singletons(seed=7)  # in place: the same registry object
    after = registry.snapshot_singletons()
    assert after["rng_stream_count"] == 0
    assert after["log_once_seen"] == 0
    assert after["log_once_keys"] == 0
    assert get_log_once_count("t3f.registry") == 0
    assert log_once("t3f.registry", "first again") is True
    assert [registry.get_rng_stream("t3f.a").randint(0, 10_000) for _ in range(4)] == first_draws
