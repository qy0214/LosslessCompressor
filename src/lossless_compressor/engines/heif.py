"""HEIF / HEIC 引擎：pillow-heif 负责解码。"""
from __future__ import annotations

import io

from PIL import Image

from ..core.errors import EngineError
from ..core.verify import assert_lossless
from .base import Engine, EngineResult


def _register_heif() -> None:
    """注册 pillow-heif 的解码器（幂等）。"""
    try:
        import pillow_heif
    except ImportError as exc:
        raise EngineError("缺少 pillow-heif，无法解码 HEIC/HEIF") from exc
    pillow_heif.register_heif_opener()


def optimize_heif(data: bytes, fmt: str, level: int = 2) -> bytes:
    """HEIC/HEIF 转存为 PNG 字节以消除容器冗余（像素不变）。"""
    _register_heif()
    try:
        src = Image.open(io.BytesIO(data))
        src.load()
    except Exception as exc:
        raise EngineError(f"HEIF 解析失败: {exc}") from exc

    buf = io.BytesIO()
    try:
        src.save(buf, format="PNG", compress_level=9)
    except Exception as exc:
        raise EngineError(f"HEIF 转 PNG 失败: {exc}") from exc

    out = buf.getvalue()
    if len(out) >= len(data):
        return data

    assert_lossless(data, out)
    return out


class HeifEngine(Engine):
    """HEIF / HEIC 无损引擎。"""

    formats = ("heif", "heic")

    def optimize(self, data: bytes, fmt: str, level: int = 2) -> EngineResult:
        out = optimize_heif(data, fmt, level=level)
        return EngineResult(data=out, saved=len(data) - len(out))