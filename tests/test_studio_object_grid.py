"""TD3-T3d PR-0 (characterisation of A-13): Studio's 16 px object grid as it snaps today, so moving it to
``engine.studio_ui`` (T3d PR-1) can be shown to change no snapped position. One rule since T3d PR-1, ``studio_ui.snap_to_grid``, at two
places: ``studio._snap`` (the 2D paste, place, drag and context-menu spots) and ``Hd2dView.object_spot`` (an HD-2D
object's feet, in metres). Both round half to even (Python's ``round``)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.hd2d.placement import PIXELS_PER_METRE as PPM

pytestmark = pytest.mark.fast

# (px, where the grid puts it): halves go to the even multiple of 16, both ways.
SNAPS = [(0.0, 0.0), (7.9, 0.0), (8.0, 0.0), (8.1, 16.0), (16.0, 16.0), (24.0, 32.0), (40.0, 32.0), (-7.9, 0.0),
         (-8.0, 0.0), (-8.1, -16.0), (-24.0, -32.0), (1000.5, 1008.0), (123456.0, 123456.0), (123464.0, 123456.0),
         (0.25, 0.0), (31.99, 32.0)]
INPUTS = [x / 4 for x in range(-400, 401)] + [v for v, _ in SNAPS] + [1e6 + 8.0, -1e6 - 8.0, 4096.75, -4096.75]


def test_the_grid_is_16_px() -> None:
    from engine.studio_ui import GRID

    assert GRID == 16


@pytest.mark.parametrize(("px", "snapped"), SNAPS)
def test_studio_snaps_to_the_object_grid(px: float, snapped: float) -> None:
    from engine.studio import _snap

    result = _snap(px)
    assert type(result) is float and result == snapped


def _view(at: tuple[float, float], world: object = None, lift: float = 0.0) -> SimpleNamespace:
    return SimpleNamespace(_feet_below_centre=lambda: lift, studio=SimpleNamespace(window=SimpleNamespace(hd2d_world=world)),
                           ground_px=lambda x, y: at, ray=lambda x, y: ("origin", "direction"))


def test_an_hd2d_object_on_the_ground_lands_where_studio_s_grid_puts_it() -> None:
    from engine.studio import _snap
    from engine.studio_hd2d import Hd2dView

    for x in INPUTS:
        (px, py, pz), (fx, fy, fz), floor = Hd2dView.object_spot(_view((x, -x), lift=6.0), 0.0, 0.0)
        assert (px, py - 6.0, pz) == (_snap(x), _snap(-x), 0.0), x
        assert (fx, fy, fz, floor) == (_snap(x) / PPM, _snap(-x) / PPM, 0.0, "ground")


class _World:
    """A floor at 1.5 m everywhere but on the spots in ``blocked`` (metres)."""

    def __init__(self, hit: tuple[float, float, float], blocked: frozenset[tuple[float, float]] = frozenset()) -> None:
        self.hit, self.blocked, self.asked = hit, blocked, []

    def walkable_hit(self, origin: object, direction: object) -> tuple[tuple[float, float, float], str]:
        return self.hit, "deck"

    def stand(self, x: float, y: float, z: float, hw: float, hd: float) -> tuple[float, str] | None:
        self.asked.append((x, y))
        return None if (x, y) in self.blocked else (1.5, "deck")


def test_an_hd2d_object_on_a_floor_snaps_too_unless_the_snapped_spot_is_taken() -> None:
    from engine.studio import _snap
    from engine.studio_hd2d import Hd2dView

    for x in INPUTS:
        hx, hy = x / PPM, (x + 5.0) / PPM
        world = _World((hx, hy, 1.0))
        spot = Hd2dView.object_spot(_view((0.0, 0.0), world), 0.0, 0.0)
        sx, sy = _snap(x) / PPM, _snap(x + 5.0) / PPM
        assert spot == ((round(sx * PPM, 2), round(sy * PPM, 2), 48.0), (sx, sy, 1.5), "deck"), x
        assert world.asked == [(sx, sy)]
    world = _World((10.3, 4.1, 1.0), blocked=frozenset({(_snap(10.3 * PPM) / PPM, _snap(4.1 * PPM) / PPM)}))
    spot = Hd2dView.object_spot(_view((0.0, 0.0), world), 0.0, 0.0)
    assert spot == ((round(10.3 * PPM, 2), round(4.1 * PPM, 2), 48.0), (10.3, 4.1, 1.5), "deck"), "exactly under the mouse"
