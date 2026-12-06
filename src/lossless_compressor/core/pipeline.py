"""编排：探测 -> 优化 -> 校验 -> 落盘。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..engines import get_engine
from .detect import detect_format
from .output import OutputMode, apply_output
from .verify import verify_lossless


class status:
    """处理状态常量。"""

    OK = "ok"
    SKIPPED_NOT_IMAGE = "skipped_not_image"
    FAILED = "failed"
    UNSUPPORTED = "unsupported"


@dataclass(frozen=True)
class FileResult:
    path: Path
    fmt: str
    original_size: int
    new_size: int
    saved: int
    status: str
    message: str


def process_file(path, mode: OutputMode, dst_dir=None, backup_dir=None, level: int = 2, write: bool = True) -> FileResult:
    """处理单个文件。任何失败都不得损坏原文件。"""
    path = Path(path)
    fmt = detect_format(path)
    if fmt is None:
        size = path.stat().st_size
        return FileResult(path, "", size, size, 0, status.SKIPPED_NOT_IMAGE, "已跳过（非图片）")

    original = path.read_bytes()
    original_size = len(original)
    engine = get_engine(fmt)
    if engine is None:
        return FileResult(path, fmt, original_size, original_size, 0, status.UNSUPPORTED, f"暂无 {fmt} 的无损优化路径")

    try:
        produced = engine.optimize(original, fmt, level=level).data
    except Exception as exc:
        return FileResult(path, fmt, original_size, original_size, 0, status.FAILED, str(exc))

    # 第二道防线：引擎已校验过，这里再确认一次
    check = verify_lossless(original, produced, fmt)
    if not check.identical:
        return FileResult(path, fmt, original_size, original_size, 0, status.FAILED, f"未通过像素校验: {check.reason}")

    if len(produced) >= original_size:
        return FileResult(path, fmt, original_size, original_size, 0, status.OK, "无压缩空间")

    if write:
        apply_output(path, produced, dst_dir, mode, backup_dir)

    return FileResult(path, fmt, original_size, len(produced), original_size - len(produced), status.OK, "")