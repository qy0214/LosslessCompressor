# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""PNG 无损优化：基于 oxipng（pyoxipng 轮子）。"""
from __future__ import annotations

import oxipng

from ..core.errors import EngineError
from .base import Engine, EngineResult

# level -> oxipng 内部映射。1-2 快速，3-4 标准，5-6 极致。
_LEVEL_MAP = {1: 1, 2: 2, 3: 3, 4: 4, 5: 6, 6: 6}

# 极致档使用 Zopfli，实测仅多省约 2.5% 但慢 150 倍。
_ZOPFLI_ITERATIONS = 15


def optimize_png(data: bytes, level: int = 2) -> bytes:
    """对 PNG 做无损重压缩。返回的字节解码后与输入像素完全一致。"""
    oxipng_level = _LEVEL_MAP.get(level, 2)
    kwargs: dict[str, object] = {"level": oxipng_level}
    if level >= 5:
        kwargs["deflate"] = oxipng.Deflaters.zopfli(_ZOPFLI_ITERATIONS)
    try:
        return oxipng.optimize_from_memory(data, **kwargs)
    except Exception as exc:
        raise EngineError(f"PNG 优化失败: {exc}") from exc


class PngEngine(Engine):
    """PNG 无损引擎。"""

    formats = ("png",)

    def optimize(self, data: bytes, fmt: str, level: int = 2) -> EngineResult:
        out = optimize_png(data, level=level)
        return EngineResult(data=out, saved=len(data) - len(out))