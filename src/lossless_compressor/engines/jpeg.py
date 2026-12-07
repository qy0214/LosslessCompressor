# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""JPEG 无损优化：优先 libjpeg-turbo jpegtran，回退 mozjpeg wheel。"""
from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from ..core import metadata
from ..core.errors import EngineError
from ..core.paths import find_tool, run_hidden
from ..core.verify import assert_lossless
from .base import Engine, EngineResult


def find_jpegtran() -> str | None:
    """定位 jpegtran 可执行文件。"""
    return find_tool("jpegtran")


def _run_jpegtran(data: bytes, copy_all: bool) -> bytes | None:
    """用 jpegtran 做无损优化。失败或无输出时返回 None。

    copy_all=True 时保留 EXIF/ICC/XMP 等标记；但它在个别文件上会静默失败
    （退出码 0、无输出），因此调用方需要用 False 再兜底一次。
    """
    exe = find_jpegtran()
    if exe is None:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        src_path = Path(tmp) / "in.jpg"
        out_path = Path(tmp) / "out.jpg"
        src_path.write_bytes(data)
        cmd = [exe]
        if copy_all:
            cmd += ["-copy", "all"]
        cmd += ["-optimize", "-progressive", "-outfile", str(out_path), str(src_path)]
        try:
            result = run_hidden(cmd, timeout=120)
        except (subprocess.TimeoutExpired, OSError):
            return None
        # jpegtran 失败时可能仍返回 0，必须检查输出文件是否存在且非空
        if result.returncode != 0 or not out_path.is_file() or out_path.stat().st_size == 0:
            return None
        return out_path.read_bytes()


def _optimize_with_jpegtran(data: bytes) -> bytes | None:
    """用 jpegtran 优化，优先保留元数据的 -copy all。

    只有 -copy all 真正失败（无输出）时才回退到不复制标记的参数，
    避免每个文件都跑两次子进程。回退结果仍会经过元数据检查。
    """
    with_copy = _run_jpegtran(data, copy_all=True)
    if with_copy is not None:
        return with_copy
    return _run_jpegtran(data, copy_all=False)


def _optimize_with_mozjpeg(data: bytes) -> bytes | None:
    """mozjpeg 回退路径。

    mozjpeg-lossless-optimization 依赖 cffi，是**可选**依赖：
    必须在函数内惰性导入，否则它缺席时（PyInstaller 打包漏掉 _cffi_backend 等场景）
    整个模块在 import 期就炸掉，连 jpegtran 主路径都跟着失效。
    导入失败或执行失败都返回 None，表示「这条候选不可用」，由调用方忽略。
    """
    try:
        import mozjpeg_lossless_optimization as mlo
    except ImportError:
        return None
    try:
        return mlo.optimize(data)
    except Exception:
        return None


def optimize_jpeg(data: bytes, level: int = 2) -> bytes:
    """对 JPEG 做无损优化。像素或元数据有任何变化都不采用该候选。"""
    original_meta = metadata.read(data)

    candidates: list[bytes] = []
    jpegtran_out = _optimize_with_jpegtran(data)
    if jpegtran_out is not None:
        candidates.append(jpegtran_out)
    mozjpeg_out = _optimize_with_mozjpeg(data)
    if mozjpeg_out is not None:
        candidates.append(mozjpeg_out)

    best = data
    for candidate in candidates:
        if len(candidate) >= len(best):
            continue
        # 元数据必须完整保留：EXIF Orientation 丢失会让照片方向改变。
        if metadata.lost_keys(original_meta, metadata.read(candidate)):
            continue
        try:
            assert_lossless(data, candidate)
        except Exception:
            continue
        best = candidate

    if best is data:
        assert_lossless(data, data)
    return best


class JpegEngine(Engine):
    """JPEG 无损引擎。"""

    formats = ("jpeg",)

    def optimize(self, data: bytes, fmt: str, level: int = 2) -> EngineResult:
        out = optimize_jpeg(data, level=level)
        return EngineResult(data=out, saved=len(data) - len(out))
