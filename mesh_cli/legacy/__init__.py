from __future__ import annotations


def main(argv: list[str] | None = None) -> int:
    from ..legacy_impl import main as legacy_main

    return int(legacy_main(argv))


__all__ = ("main",)
