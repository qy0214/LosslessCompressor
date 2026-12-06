"""BMP / TIFF 的无损重编码。

只保留真正能安全重写的格式：
- PSD：Pillow 没有写入器，且重写会压平图层，不能声称无损；
- ICO：Pillow 只暴露最大的一帧，重写会改变 ICONDIR 里的尺寸集合。
  两者都交给「暂无无损优化路径」处理，避免悄悄丢数据。
"""
from __future__ import annotations

import io

from PIL import Image, ImageSequence

from ..core.errors import EngineError
from ..core.verify import assert_lossless
from .base import Engine, EngineResult

# 各格式的输出编码参数，统一选无损压缩方式。
_SAVE_KWARGS: dict[str, dict[str, object]] = {
    "bmp": {"format": "BMP"},
    "tiff": {"format": "TIFF", "compression": "tiff_deflate"},
}


def _frames_of(src: Image.Image) -> list[Image.Image]:
    """逐帧复制；多页 TIFF 不能只保存第一页。"""
    frames = [frame.copy() for frame in ImageSequence.Iterator(src)]
    return frames or [src.copy()]


def optimize_raster(data: bytes, fmt: str, level: int = 2) -> bytes:
    """对光栅格式做无损重编码。"""
    if fmt not in _SAVE_KWARGS:
        raise EngineError(f"不支持的光栅格式: {fmt}")

    try:
        src = Image.open(io.BytesIO(data))
        src.load()
        frames = _frames_of(src)
    except Exception as exc:
        raise EngineError(f"{fmt} 解析失败: {exc}") from exc

    kwargs = dict(_SAVE_KWARGS[fmt])
    buf = io.BytesIO()
    try:
        if len(frames) == 1:
            frames[0].save(buf, **kwargs)
        else:
            frames[0].save(
                buf,
                save_all=True,
                append_images=frames[1:],
                **kwargs,
            )
    except Exception as exc:
        raise EngineError(f"{fmt} 编码失败: {exc}") from exc

    out = buf.getvalue()
    if len(out) >= len(data):
        return data

    assert_lossless(data, out)
    return out


class RasterEngine(Engine):
    """BMP / TIFF 无损引擎。"""

    formats = ("bmp", "tiff")

    def optimize(self, data: bytes, fmt: str, level: int = 2) -> EngineResult:
        out = optimize_raster(data, fmt, level=level)
        return EngineResult(data=out, saved=len(data) - len(out))
