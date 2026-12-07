"""PNG 档位映射与无损性回归。

P0/P1 优化后档位 1 是快速档、档位 2 是默认档。这里锁定映射，避免以后
误把默认档改回 deflate 11 或把快速档做得比默认档还慢。
"""
from __future__ import annotations

import pytest
from PIL import Image

from lossless_compressor.core.verify import verify_lossless
from lossless_compressor.engines import png as png_engine
from lossless_compressor.engines.png import optimize_png
from tests.fixtures import encode, make_image


def _png_bytes() -> bytes:
    """未压缩 PNG，确保优化一定有效。"""
    return encode(make_image("RGB", (96, 96)), "PNG", compress_level=0)


def test_png_level_map_matches_documented_speed_tiers():
    assert png_engine._LEVEL_MAP == {1: 1, 2: 2, 3: 3, 4: 4, 5: 6, 6: 6}
    assert png_engine._DEFLATE_LEVEL == {1: 9, 2: 10, 3: 11, 4: 11}


@pytest.mark.parametrize("level", [1, 2, 3, 6])
def test_png_each_level_is_lossless_and_shrinks(level):
    src = _png_bytes()
    out = optimize_png(src, level=level)

    assert len(out) < len(src)
    assert verify_lossless(src, out, fmt="png").identical is True
