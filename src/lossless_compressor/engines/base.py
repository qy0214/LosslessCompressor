# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""引擎抽象与注册表。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True)
class EngineResult:
    data: bytes
    saved: int
    verified: bool = False
    """引擎是否已在内部完成逐像素校验。为 True 时流水线不再重复校验。"""


class Engine(ABC):
    """一个格式的无损优化器。"""

    formats: tuple[str, ...] = ()
    """本引擎能处理的格式名。"""

    @abstractmethod
    def optimize(self, data: bytes, fmt: str, level: int = 2) -> EngineResult:
        """返回优化后的字节。实现必须保证解码后像素与输入一致。"""
        raise NotImplementedError


_REGISTRY: dict[str, Engine] = {}

DEFAULT_LEVELS: dict[str, int] = {
    "png": 2,
    "jpeg": 2,
    "gif": 2,
    "webp": 2,
    "bmp": 2,
    "tiff": 2,
    "jp2": 2,
    "heif": 2,
    "heic": 2,
    "avif": 2,
    "svg": 2,
}


def register(engine: Engine) -> None:
    """把引擎登记到全局表。"""
    for fmt in engine.formats:
        _REGISTRY[fmt] = engine


def get_engine(fmt: str) -> Engine | None:
    """按格式取引擎；无对应引擎时返回 None。"""
    return _REGISTRY.get(fmt)