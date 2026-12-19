"""Old import path of ``engine.live_session_bridge``: the same module object (TD3-T1a). Kept through TD4."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("engine.live_session_bridge")
