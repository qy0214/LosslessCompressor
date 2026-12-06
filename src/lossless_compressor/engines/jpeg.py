"""JPEG 无损优化：优先 libjpeg-turbo jpegtran，回退 mozjpeg wheel。"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from ..core.errors import EngineError
from ..core.paths import find_tool
from ..core.verify import assert_lossless
from .base import Engine, EngineResult


def find_jpegtran() -> str | None:
    """定位 jpegtran 可执行文件。"""
    return find_tool("jpegtran")


def _optimize_with_jpegtran(data: bytes, level: int) -> bytes | None:
    """用 jpegtran 做无损优化。失败或无输出时返回 None。"""
    exe = find_jpegtran()
    if exe is None:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        src_path = Path(tmp) / "in.jpg"
        out_path = Path(tmp) / "out.jpg"
        src_path.write_bytes(data)
        cmd = [exe, "-optimize", "-progressive", "-outfile", str(out_path), str(src_path)]
        try:
            result = subprocess.run(cmd, capture_output=True, timeout=120, check=False)
        except subprocess.TimeoutExpired:
            return None
        if result.returncode != 0 or not out_path.is_file() or out_path.stat().st_size == 0:
            return None
        return out_path.read_bytes()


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
    """对 JPEG 做无损优化。像素若有任何变化则抛异常，不产出结果。"""
    candidates: list[bytes] = []
    jpegtran_out = _optimize_with_jpegtran(data, level)
    if jpegtran_out is not None:
        candidates.append(jpegtran_out)
    mozjpeg_out = _optimize_with_mozjpeg(data)
    if mozjpeg_out is not None:
        candidates.append(mozjpeg_out)
    if not candidates:
        raise EngineError("JPEG 无损优化失败：jpegtran 与 mozjpeg 均不可用")
    best = data
    for candidate in candidates:
        if len(candidate) >= len(best):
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