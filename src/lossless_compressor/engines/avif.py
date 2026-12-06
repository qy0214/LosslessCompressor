"""AVIF 引擎：需要 libavif 原生库，缺失时禁用而非降级为有损。"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from ..core.errors import EngineError, UnsupportedFormatError
from ..core.verify import assert_lossless
from .base import Engine, EngineResult

# libavif 原生库的可执行文件名，按平台区分。
_AVIFENC_NAMES = ("avifenc.exe", "avifenc")


def _find_avifenc() -> str | None:
    """在 vendor/ 与 PATH 中查找 avifenc。"""
    vendor = Path(__file__).resolve().parents[3] / "vendor"
    for name in _AVIFENC_NAMES:
        candidate = vendor / name
        if candidate.is_file():
            return str(candidate)
    for name in _AVIFENC_NAMES:
        found = shutil.which(name)
        if found:
            return found
    return None


def is_avif_lossless_available() -> bool:
    """libavif 原生库是否可用。"""
    return _find_avifenc() is not None


def optimize_avif(data: bytes, level: int = 2) -> bytes:
    """用 avifenc --lossless 重编码 AVIF。"""
    exe = _find_avifenc()
    if exe is None:
        raise UnsupportedFormatError(
            "AVIF 真无损需要 libavif 原生库（avifenc），当前未安装。"
            "已禁用该格式，以免产出有损文件冒充无损。"
        )

    with tempfile.TemporaryDirectory() as tmp:
        src_path = Path(tmp) / "in.avif"
        out_path = Path(tmp) / "out.avif"
        src_path.write_bytes(data)
        cmd = [exe, "--lossless", str(src_path), str(out_path)]
        if level >= 4:
            cmd.insert(1, "--speed")
        try:
            result = subprocess.run(cmd, capture_output=True, timeout=120, check=False)
        except subprocess.TimeoutExpired as exc:
            raise EngineError("AVIF 编码超时") from exc
        if result.returncode != 0 or not out_path.is_file():
            detail = result.stderr.decode("utf-8", "replace")[:300]
            raise EngineError(f"AVIF 编码失败: {detail}")
        out = out_path.read_bytes()

    if len(out) >= len(data):
        return data

    assert_lossless(data, out)
    return out


class AvifEngine(Engine):
    """AVIF 无损引擎。需要 libavif 原生库。"""

    formats = ("avif",)

    def optimize(self, data: bytes, fmt: str, level: int = 2) -> EngineResult:
        out = optimize_avif(data, level=level)
        return EngineResult(data=out, saved=len(data) - len(out))