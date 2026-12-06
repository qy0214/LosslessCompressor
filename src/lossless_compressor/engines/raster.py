"""BMP / TIFF / PSD / ICO 的无损重编码。"""
from __future__ import annotations

import io

from PIL import Image

from ..core.errors import EngineError
from ..core.verify import assert_lossless
from .base import Engine, EngineResult

# 各格式的输出编码参数，统一选无损压缩方式。
_SAVE_KWARGS: dict[str, dict[str, object]] = {
    "bmp": {"format": "BMP"},
    "tiff": {"format": "TIFF", "compression": "tiff_deflate"},
    "psd": {"format": "PSD"},
    "ico": {"format": "ICO"},
}


def optimize_raster(data: bytes, fmt: str, level: int = 2) -> bytes:
    """对光栅格式做无损重编码。"""
    if fmt not in _SAVE_KWARGS:
        raise EngineError(f"不支持的光栅格式: {fmt}")

    try:
        src = Image.open(io.BytesIO(data))
        src.load()
    except Exception as exc:
        raise EngineError(f"{fmt} 解析失败: {exc}") from exc

    buf = io.BytesIO()
    try:
        src.save(buf, **_SAVE_KWARGS[fmt])
    except Exception as exc:
        raise EngineError(f"{fmt} 编码失败: {exc}") from exc

    out = buf.getvalue()
    if len(out) >= len(data):
        return data

    assert_lossless(data, out)
    return out


class RasterEngine(Engine):
    """BMP / TIFF / PSD / ICO 无损引擎。"""

    formats = ("bmp", "tiff", "psd", "ico")

    def optimize(self, data: bytes, fmt: str, level: int = 2) -> EngineResult:
        out = optimize_raster(data, fmt, level=level)
        return EngineResult(data=out, saved=len(data) - len(out))