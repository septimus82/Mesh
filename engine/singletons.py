from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from engine.rng_service import RNGService, RNGStream, get_rng, rng_service


@dataclass(frozen=True, slots=True)
class ServiceRegistry:
    """The process services the registry owns: the shared RNG and the log-once memory. It resets only those; other
    modules' caches (the action table, the behaviour loader, the encounter themes, the legacy editor) are their own
    (TD3-T3f), so logging, which imports this, depends on nothing above it."""

    rng_service: RNGService
    get_rng_stream: Callable[[str | None], RNGStream]
    log_once_seen: set[str]
    log_once_counts: dict[str, int]

    def snapshot_singletons(self) -> dict[str, int | bool]:
        return {
            "rng_stream_count": len(getattr(self.rng_service, "_streams", {})),
            "log_once_seen": len(self.log_once_seen),
            "log_once_keys": len(self.log_once_counts),
        }

    def reset_mutable_singletons(self, *, seed: int | None = None) -> None:
        # RNG service is globally shared and must be reset first for deterministic tests.
        self.rng_service.reset()
        if seed is not None:
            self.rng_service.seed(int(seed))
        self.log_once_seen.clear()
        self.log_once_counts.clear()


_REGISTRY: ServiceRegistry | None = None


def _build_registry() -> ServiceRegistry:
    return ServiceRegistry(
        rng_service=rng_service,
        get_rng_stream=get_rng,
        log_once_seen=set(),
        log_once_counts={},
    )


def get_registry() -> ServiceRegistry:
    global _REGISTRY
    if _REGISTRY is None:
        _REGISTRY = _build_registry()
    return _REGISTRY


def reset_registry_for_tests(*, seed: int | None = None) -> ServiceRegistry:
    global _REGISTRY
    _REGISTRY = _build_registry()
    _REGISTRY.reset_mutable_singletons(seed=seed)
    return _REGISTRY
