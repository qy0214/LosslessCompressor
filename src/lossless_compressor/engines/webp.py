"""WebP 无损优化：必须 lossless=True + exact=True。"""
from __future__ import annotations

import io

from PIL import Image

from ..core.errors import EngineError
from ..core.verify import assert_lossless
from .base import Engine, EngineResult


def optimize_webp(data: bytes, level: int = 2) -> bytes:
    """对 WebP 做无损优化。exact=True 是像素一致性的必要条件。"""
    try:
        src = Image.open(io.BytesIO(data))
        src.load()
    except Exception as exc:
        raise EngineError(f"WebP 解析失败: {exc}") from exc

    buf = io.BytesIO()
    try:
        src.save(
            buf,
            format="WEBP",
            lossless=True,
            exact=True,
            quality=100,
            method=4,
        )
    except Exception as exc:
        raise EngineError(f"WebP 编码失败: {exc}") from exc

    out = buf.getvalue()
    if len(out) >= len(data):
        return data

    # 兜底：像素不一致则拒绝产出
    assert_lossless(data, out)
    return out


class WebpEngine(Engine):
    """WebP 无损引擎。"""

    formats = ("webp",)

    def optimize(self, data: bytes, fmt: str, level: int = 2) -> EngineResult:
        out = optimize_webp(data, level=level)
        return EngineResult(data=out, saved=len(data) - len(out))