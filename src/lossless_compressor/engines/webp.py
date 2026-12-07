# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""WebP 无损优化：必须 lossless=True + exact=True。"""
from __future__ import annotations

import io

from PIL import Image

from ..core import metadata
from ..core.errors import EngineError
from ..core.verify import assert_lossless
from .base import Engine, EngineResult


def _frames_of(src: Image.Image) -> tuple[list[Image.Image], list[int]]:
    """逐帧复制图片与时长；动画 WebP 不能只取首帧。"""
    count = getattr(src, "n_frames", 1)
    frames: list[Image.Image] = []
    durations: list[int] = []
    for index in range(count):
        src.seek(index)
        frames.append(src.copy())
        try:
            durations.append(int(src.info.get("duration", 0) or 0))
        except (TypeError, ValueError):
            durations.append(0)
    if not frames:
        frames = [src.copy()]
        durations = [0]
    return frames, durations


def optimize_webp(data: bytes, level: int = 2) -> bytes:
    """对 WebP 做无损优化。exact=True 是像素一致性的必要条件。

    动画 WebP 逐帧保留；EXIF / ICC 原样携带（否则方向与颜色会变）。
    """
    try:
        src = Image.open(io.BytesIO(data))
        src.load()
    except Exception as exc:
        raise EngineError(f"WebP 解析失败: {exc}") from exc

    src_meta = metadata.extract(src)
    loop = src.info.get("loop", 0)
    frames, durations = _frames_of(src)

    kwargs: dict[str, object] = {
        "format": "WEBP",
        "lossless": True,
        "exact": True,
        "quality": 100,
        "method": 4,
        **metadata.pillow_kwargs(src_meta),
    }

    buf = io.BytesIO()
    try:
        if len(frames) == 1:
            frames[0].save(buf, **kwargs)
        else:
            kwargs.update(
                save_all=True,
                append_images=frames[1:],
                duration=durations,
                loop=loop,
            )
            frames[0].save(buf, **kwargs)
    except Exception as exc:
        raise EngineError(f"WebP 编码失败: {exc}") from exc

    out = buf.getvalue()
    if len(out) >= len(data):
        return data

    # 兜底：像素或元数据不一致则保留原文件（不把整行标记为失败）
    try:
        assert_lossless(data, out)
    except Exception:
        return data
    if metadata.lost_keys(src_meta, metadata.read(out)):
        return data
    return out


class WebpEngine(Engine):
    """WebP 无损引擎。"""

    formats = ("webp",)

    def optimize(self, data: bytes, fmt: str, level: int = 2) -> EngineResult:
        out = optimize_webp(data, level=level)
        return EngineResult(data=out, saved=len(data) - len(out))
