# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""PNG 无损优化：基于 oxipng（pyoxipng 轮子）。

性能实测（8 张、约 10 MB，i7-12700H）：oxipng 的耗时几乎全部由 deflate 决定。
level 2 默认用 deflate 11 时约 0.9 MB/s；降到 deflate 10 可到 1.35 MB/s，
节省只从 9.83% 降到 9.23%。因此档位映射按「速度优先、仍保持无损」重新划分：

- 1：快速（oxipng level 1 + deflate 9），约 2.4 MB/s；
- 2：默认（oxipng level 2 + deflate 10），约 1.35 MB/s；
- 3-4：更激进的滤波搜索 + deflate 11；
- 5-6：Zopfli，仅适合离线批处理。
"""
from __future__ import annotations

import oxipng

from ..core.errors import EngineError
from .base import Engine, EngineResult

# level -> oxipng 内部 level。1 快速，2-4 标准，5-6 极致。
_LEVEL_MAP = {1: 1, 2: 2, 3: 3, 4: 4, 5: 6, 6: 6}

# level -> libdeflate 压缩级别。实测 9/10/11 是速度与压缩率的主要分界。
_DEFLATE_LEVEL = {1: 9, 2: 10, 3: 11, 4: 11}

# 极致档使用 Zopfli，实测仅多省约 2.5% 但慢 150 倍。
_ZOPFLI_ITERATIONS = 15


def optimize_png(data: bytes, level: int = 2) -> bytes:
    """对 PNG 做无损重压缩。返回的字节解码后与输入像素完全一致。"""
    oxipng_level = _LEVEL_MAP.get(level, 2)
    kwargs: dict[str, object] = {"level": oxipng_level}
    if level >= 5:
        kwargs["deflate"] = oxipng.Deflaters.zopfli(_ZOPFLI_ITERATIONS)
    else:
        kwargs["deflate"] = oxipng.Deflaters.libdeflater(
            _DEFLATE_LEVEL.get(level, 10)
        )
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
