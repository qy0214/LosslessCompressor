"""编排：探测 -> 优化/转换 -> 校验 -> 落盘。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..engines import get_engine
from .convert import CONVERT_TARGETS, LOSSY_TARGETS, convert_bytes
from .detect import detect_format
from .errors import LosslessCompressorError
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


def _convert_file(
    path: Path,
    fmt: str,
    original: bytes,
    original_size: int,
    mode: OutputMode,
    dst_dir,
    backup_dir,
    write: bool,
    target_fmt: str,
) -> FileResult:
    """格式转换路径：解码 -> 目标编码 -> 落盘。"""
    target = (target_fmt or "").strip().lower()
    if target not in CONVERT_TARGETS:
        return FileResult(
            path, fmt, original_size, original_size, 0, status.FAILED,
            f"不支持的转换目标格式: {target_fmt}",
        )

    cross_format = target != fmt
    effective_mode = mode
    if cross_format and mode in (OutputMode.OVERWRITE, OutputMode.OVERWRITE_WITH_BACKUP):
        # 换了格式还覆盖等于把原图弄没了：必须指定输出目录，按输出到目录处理。
        if dst_dir is None:
            return FileResult(
                path, fmt, original_size, original_size, 0, status.FAILED,
                "格式转换需要指定输出目录，不能覆盖原文件",
            )
        effective_mode = OutputMode.TO_DIRECTORY

    try:
        produced = convert_bytes(original, fmt, target)
    except LosslessCompressorError as exc:
        return FileResult(path, fmt, original_size, original_size, 0, status.FAILED, str(exc))
    except Exception as exc:
        return FileResult(path, fmt, original_size, original_size, 0, status.FAILED, f"格式转换失败: {exc}")

    if not produced:
        return FileResult(path, fmt, original_size, original_size, 0, status.FAILED, "转换未产出有效数据")

    lossy = target in LOSSY_TARGETS
    if not cross_format and not lossy and len(produced) >= original_size:
        # 「结果不比原文件小就保留原文件」只适用于同格式。
        return FileResult(path, fmt, original_size, original_size, 0, status.OK, "无压缩空间")

    if write:
        try:
            apply_output(path, produced, dst_dir, effective_mode, backup_dir, target_fmt=target)
        except Exception as exc:
            return FileResult(path, fmt, original_size, original_size, 0, status.FAILED, f"写入失败: {exc}")

    if lossy:
        message = f"已转换为 {target}（有损转换，未做像素一致性校验）"
    else:
        message = f"已转换为 {target}（像素级无损）"
    return FileResult(
        path, fmt, original_size, len(produced), original_size - len(produced), status.OK, message
    )


def process_file(
    path,
    mode: OutputMode,
    dst_dir=None,
    backup_dir=None,
    level: int = 2,
    write: bool = True,
    target_fmt: str | None = None,
) -> FileResult:
    """处理单个文件。任何失败都不得损坏原文件。

    target_fmt 为空时走同格式无损优化；非空时走格式转换（不做同格式优化）。
    """
    path = Path(path)
    fmt = detect_format(path)
    if fmt is None:
        size = path.stat().st_size
        return FileResult(path, "", size, size, 0, status.SKIPPED_NOT_IMAGE, "已跳过（非图片）")

    original = path.read_bytes()
    original_size = len(original)

    if target_fmt:
        return _convert_file(
            path, fmt, original, original_size, mode, dst_dir, backup_dir, write, target_fmt
        )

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
