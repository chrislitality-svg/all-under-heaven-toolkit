"""The hex / tile / height-pixel coordinate helpers that every map gate relies on."""

import numpy as np
import pytest

mc = pytest.importorskip("mc_common")


@pytest.mark.parametrize("c,r", [(0, 1), (940, 400), (2039, 879), (1335, 516)])
def test_hex_pixel_round_trip(c, r):
    py, px = mc.hex_to_px(c, r)
    assert tuple(int(v) for v in mc.px_to_hex(py, px)) == (c, r)


@pytest.mark.parametrize("c,r", [(0, 1), (940, 400), (2039, 879)])
def test_hex_tile_round_trip(c, r):
    ty, tx = mc.hex_to_tile(c, r)
    assert tuple(int(v) for v in mc.tile_to_hex(ty, tx)) == (c, r)


def test_grid_sizes_are_consistent():
    # 1 hex = 2 tiles = 8 height pixels in each direction
    assert mc.TW == 2 * mc.W
    assert abs(mc.TH - 2 * mc.H) <= 1


def test_clusters_sorted_by_size():
    m = np.zeros((10, 10), bool)
    m[0:2, 0:2] = True  # 4 px
    m[5:9, 5:9] = True  # 16 px
    m[0, 9] = True  # 1 px
    _, cl = mc.clusters(m, min_size=2)
    assert [c["size"] for c in cl] == [16, 4]
    assert cl[0]["cy"] == pytest.approx(6.5) and cl[0]["cx"] == pytest.approx(6.5)


def test_hex_kernel_is_symmetric():
    k = mc.hex_kernel(3)
    assert k.shape == (7, 7) and k[3, 3]
    assert (k == k[::-1, ::-1]).all()
