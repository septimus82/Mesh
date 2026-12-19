"""The test process stays DPI-unaware even after arcade is imported (#861): conftest sets it first, as the product does."""
import sys

import pytest


@pytest.mark.integration
@pytest.mark.skipif(sys.platform != "win32",
                    reason="DPI awareness is a Windows process setting: the Windows lane runs this on Windows")
def test_the_test_process_is_dpi_unaware_after_importing_arcade() -> None:
    import ctypes

    import arcade  # noqa: F401  (imported first by a test module, it used to make the process per-monitor aware)

    user32 = ctypes.windll.user32
    user32.GetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    user32.GetAwarenessFromDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    awareness = user32.GetAwarenessFromDpiAwarenessContext(user32.GetThreadDpiAwarenessContext())
    assert awareness == 0  # DPI_AWARENESS_UNAWARE (1 system-aware, 2 per-monitor)
