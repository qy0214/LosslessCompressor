# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""AVIF 引擎：需要 libavif 原生库，缺失时禁用而非降级为有损。

avifenc 只是编码器，不能解码 AVIF：重编码链路必须是
「Pillow 解码 AVIF -> 写临时 PNG -> avifenc --lossless -> 校验像素」。
直接把 AVIF 字节喂给 avifenc 必然失败（Unsupported file format AVIF）。

AVIF 容器与 AV1 编码参数依据 AVIF Specification / AV1 Specification；
规范出处汇总见 docs/REFERENCES.md。
"""
from __future__ import annotations

import io
import subprocess
import tempfile
from pathlib import Path

from PIL import Image

from ..core import metadata
from ..core.errors import EngineError, UnsupportedFormatError
from ..core.isobmff import isobmff_bit_depth
from ..core.paths import find_tool, run_hidden
from ..core.verify import verify_lossless
from .base import Engine, EngineResult


def is_avif_lossless_available() -> bool:
    """libavif 原生库是否可用。查找路径统一走 core.paths.find_tool。"""
    return find_tool("avifenc") is not None


def _decode_avif(data: bytes) -> Image.Image:
    """用 Pillow 解码 AVIF，保留 alpha（不做 RGB 转换）。"""
    try:
        with Image.open(io.BytesIO(data)) as img:
            img.load()
            if getattr(img, "n_frames", 1) > 1:
                # 多帧 AVIF 无法用「单张 PNG -> avifenc」等价重编码，
                # 放行会丢帧，必须显式拒绝而不是悄悄只留首帧。
                raise EngineError("多帧 AVIF 暂不支持无损重编码，已拒绝")
            return img.copy()
    except EngineError:
        raise
    except Exception as exc:
        raise EngineError(f"AVIF 解码失败: {exc}") from exc


def _check_source_bit_depth(data: bytes) -> None:
    """确认源 AVIF 的真实位深能被无损保住。

    Pillow 解码 AVIF 只能得到 8 位像素：源图若是 10/12 位，重新编码成
    8 位 AVIF 会静默丢掉精度却仍能通过像素比对。因此位深超过 8 位时
    必须显式拒绝（与 core.convert 的位深闸门同一口径）。
    """
    depth = isobmff_bit_depth(data)
    if depth is None:
        raise EngineError(
            "无法确认源 AVIF 的真实位深，无法保证无损重编码，已拒绝"
        )
    if depth > 8:
        raise EngineError(
            f"源 AVIF 为 {depth} 位深，重编码会截断成 8 位，无法保证无损，已拒绝"
        )


def optimize_avif(data: bytes, level: int = 2) -> bytes:
    """用 avifenc --lossless 重编码 AVIF（解码 -> 临时 PNG -> 编码 -> 校验）。"""
    exe = find_tool("avifenc")
    if exe is None:
        raise UnsupportedFormatError(
            "AVIF 真无损需要 libavif 原生库（avifenc），当前未安装。"
            "已禁用该格式，以免产出有损文件冒充无损。"
        )

    _check_source_bit_depth(data)
    # avifenc 不能解码 AVIF：必须先解出像素，再写成 PNG 交给它编码。
    decoded = _decode_avif(data)
    original_meta = metadata.read(data)

    with tempfile.TemporaryDirectory() as tmp:
        src_path = Path(tmp) / "in.png"
        out_path = Path(tmp) / "out.avif"
        try:
            decoded.save(src_path, format="PNG")
        except Exception as exc:
            raise EngineError(f"AVIF 中间态 PNG 写入失败: {exc}") from exc

        cmd = [exe, "--lossless", *metadata.avif_encoder_args(original_meta, tmp)]
        if level >= 4:
            # avifenc 的 --speed 必须带取值（默认 6，越大越快）。
            cmd += ["--speed", "8"]
        cmd += [str(src_path), str(out_path)]
        try:
            result = run_hidden(cmd, timeout=120)
        except subprocess.TimeoutExpired as exc:
            raise EngineError("AVIF 编码超时") from exc
        except OSError as exc:
            raise EngineError(f"AVIF 编码失败: {exc}") from exc
        if result.returncode != 0:
            detail = result.stderr.decode("utf-8", "replace")[:300]
            raise EngineError(f"AVIF 编码失败: {detail}")
        # 必须以「输出存在且非空」判定成功，不能只看退出码。
        if not out_path.is_file() or out_path.stat().st_size == 0:
            raise EngineError("AVIF 编码失败: 未产出有效文件")
        out = out_path.read_bytes()

    # 像素一致性校验：逐字节比对解码后的像素。
    # 比对时忽略帧时长：中间态 PNG 没有时长，AVIF 默认 1000ms，时长属于元数据。
    check = verify_lossless(data, out, fmt="avif", check_duration=False)
    if not check.identical:
        raise EngineError(f"AVIF 重编码未通过像素一致性校验，已拒绝产出: {check.reason}")

    # 结果不比原文件小就保留原文件。
    if len(out) >= len(data):
        return data

    return out


class AvifEngine(Engine):
    """AVIF 无损引擎。需要 libavif 原生库。"""

    formats = ("avif",)

    def optimize(self, data: bytes, fmt: str, level: int = 2) -> EngineResult:
        out = optimize_avif(data, level=level)
        return EngineResult(data=out, saved=len(data) - len(out))
