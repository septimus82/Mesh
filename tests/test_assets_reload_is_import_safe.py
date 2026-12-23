from __future__ import annotations

import importlib
import sys

from tests._fresh_import import modules_put_back


def test_assets_reload_is_import_safe() -> None:
    # Import engine.assets_reload as if for the first time, then put every module back. Popping them for
    # good left later tests patching a module object nothing used any more: six tests (the widget-overlay
    # and battle-sprite "baseline failures") failed whenever this ran before them.
    with modules_put_back(("engine.assets_reload", "engine.optional_arcade", "arcade")):
        importlib.import_module("engine.assets_reload")
        assert "arcade" not in sys.modules
