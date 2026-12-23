"""For a test that imports a module as if for the first time (TD4 H6)."""

from __future__ import annotations

import sys
from collections.abc import Collection, Iterator
from contextlib import contextmanager


@contextmanager
def modules_put_back(names: Collection[str]) -> Iterator[None]:
    """Takes ``names`` out of ``sys.modules``, and puts each back after, in ``sys.modules`` and as its package's
    attribute. An import sets both; with only the first put back, ``import engine.game`` gave later tests the old module
    while ``monkeypatch.setattr("engine.game.GameWindow", ...)`` patched the test's throwaway copy, unseen."""
    missing = object()
    modules = {name: sys.modules.get(name, missing) for name in names}
    packages = {name: sys.modules.get(name.rpartition(".")[0]) for name in names}
    attributes = {name: vars(package).get(name.rpartition(".")[2], missing)
                  for name, package in packages.items() if package is not None}
    for name in names:
        sys.modules.pop(name, None)
    try:
        yield
    finally:
        for name, module in modules.items():
            sys.modules.pop(name, None)
            if module is not missing:
                sys.modules[name] = module  # type: ignore[assignment]
        for name, value in attributes.items():
            package, attribute = packages[name], name.rpartition(".")[2]
            if value is not missing:
                setattr(package, attribute, value)
            elif attribute in vars(package):
                delattr(package, attribute)
