"""Old import path of ``engine.project_ownership``: the same module object (TD3-T1a). Kept through TD4."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("engine.project_ownership")
