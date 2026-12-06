"""GIF 无损优化：优先 gifsicle（正确处理多帧动画），回退 Pillow。"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image

from ..core.errors import EngineError
from ..core.paths import find_tool
from ..core.verify import assert_lossless
from .base import Engine, EngineResult


def find_gifsicle() -> str | None:
    """定位 gifsicle 可执行文件。"""
    return find_tool("gifsicle")


def _optimize_with_gifsicle(data: bytes, level: int) -> bytes | None:
    """用 gifsicle 优化 GIF。失败或无输出时返回 None。"""

    exe = find_gifsicle()
    if exe is None:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        src_path = Path(tmp) / "in.gif"
        out_path = Path(tmp) / "out.gif"
        src_path.write_bytes(data)
        # level 1=只改文件头 2=合并相同帧 3=额外裁剪每帧
        opt = "-O1" if level <= 1 else "-O2"
        try:
            result = subprocess.run(
                [exe, opt, str(src_path), "-o", str(out_path)],
                capture_output=True,
                timeout=120,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return None
        # 必须检查输出文件是否存在且非空，不能只看退出码
        if result.returncode != 0 or not out_path.is_file() or out_path.stat().st_size == 0:
            return None
        return out_path.read_bytes()


def _optimize_with_pillow(data: bytes) -> bytes | None:
    """Pillow 回退方案。仅适用于帧模式一致的简单 GIF。"""
    try:
        src = Image.open(__import__("io").BytesIO(data))
    except Exception:
        return None
    frame_count = getattr(src, "n_frames", 1)
    frames = []
    durations = []
    try:
        for index in range(frame_count):
            src.seek(index)
            durations.append(src.info.get("duration", 0))
            frames.append(src.copy())
    except Exception:
        return None
    if not frames:
        return None
    import io
    buf = io.BytesIO()
    try:
        frames[0].save(
            buf,
            format="GIF",
            save_all=True,
            append_images=frames[1:],
            duration=durations,
            loop=src.info.get("loop", 0),
            optimize=True,
            disposal=2,
        )
    except Exception:
        return None
    return buf.getvalue()


def optimize_gif(data: bytes, level: int = 2) -> bytes:
    """对 GIF 做无损优化。保留帧内容与播放时长。"""
    candidates: list[bytes] = []

    gifsicle_out = _optimize_with_gifsicle(data, level)
    if gifsicle_out is not None:
        candidates.append(gifsicle_out)

    pillow_out = _optimize_with_pillow(data)
    if pillow_out is not None:
        candidates.append(pillow_out)

    if not candidates:
        raise EngineError("GIF 无损优化失败：gifsicle 与 Pillow 均不可用")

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


class GifEngine(Engine):
    """GIF 无损引擎。"""

    formats = ("gif",)

    def optimize(self, data: bytes, fmt: str, level: int = 2) -> EngineResult:
        out = optimize_gif(data, level=level)
        return EngineResult(data=out, saved=len(data) - len(out))