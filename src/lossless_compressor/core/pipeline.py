"""编排：探测 -> 优化/转换 -> 校验 -> 落盘。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..engines import get_engine
from .convert import CONVERT_TARGETS, LOSSY_TARGETS, convert_bytes
from .detect import detect_format
from .errors import LosslessCompressorError
from .output import OutputMode, apply_output
from .verify import frame_count, verify_lossless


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
    root=None,
    quality: int = 90,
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
        produced = convert_bytes(original, fmt, target, quality=quality)
    except LosslessCompressorError as exc:
        return FileResult(path, fmt, original_size, original_size, 0, status.FAILED, str(exc))
    except Exception as exc:
        return FileResult(path, fmt, original_size, original_size, 0, status.FAILED, f"格式转换失败: {exc}")

    if not produced:
        return FileResult(path, fmt, original_size, original_size, 0, status.FAILED, "转换未产出有效数据")

    lossy = target in LOSSY_TARGETS
    if not lossy:
        # 第二道防线：跨格式转换时帧时长属于元数据而不是像素（静态目标格式承载不了
        # 动画时长），只比像素与帧数；同格式转换仍然严格比对帧时长。
        check = verify_lossless(
            original, produced, fmt=target, check_duration=(target == fmt)
        )
        if not check.identical:
            return FileResult(
                path, fmt, original_size, original_size, 0, status.FAILED,
                f"未通过像素校验: {check.reason}",
            )

    if write:
        try:
            apply_output(
                path, produced, dst_dir, effective_mode, backup_dir,
                root=root, target_fmt=target,
            )
        except Exception as exc:
            return FileResult(path, fmt, original_size, original_size, 0, status.FAILED, f"写入失败: {exc}")

    if lossy:
        message = f"已转换为 {target}（有损转换，未做像素一致性校验）"
        if frame_count(original) > 1:
            message += "；注意：动画只保留了第一帧"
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
    root=None,
    quality: int = 90,
    fmt: str | None = None,
) -> FileResult:
    """处理单个文件。任何失败都不得损坏原文件。

    target_fmt 为空时走同格式无损优化；非空时走格式转换（不做同格式优化）。

    root 非空时，输出到目录的模式会保留 src 相对 root 的目录结构，
    避免不同子目录下的同名文件写到同一目标造成互相覆盖。

    fmt 非空时直接复用调用方已探测到的格式，不再重复读文件头；
    调用方必须保证它就是该文件当前的真实格式（导入时的探测结果）。
    """
    path = Path(path)
    fmt = fmt or detect_format(path)
    if fmt is None:
        size = path.stat().st_size
        return FileResult(path, "", size, size, 0, status.SKIPPED_NOT_IMAGE, "已跳过（非图片）")

    original = path.read_bytes()
    original_size = len(original)

    if target_fmt:
        return _convert_file(
            path, fmt, original, original_size, mode, dst_dir, backup_dir, write,
            target_fmt, root, quality,
        )

    engine = get_engine(fmt)
    if engine is None:
        hint = ""
        if fmt in ("heic", "heif"):
            hint = "；HEIC/HEIF 可转换为 PNG 或 WebP"
        elif fmt in ("psd", "ico"):
            hint = f"；{fmt.upper()} 重写会丢失结构或尺寸条目，可转换为 PNG"
        return FileResult(
            path, fmt, original_size, original_size, 0, status.UNSUPPORTED,
            f"暂无 {fmt} 的无损优化路径{hint}",
        )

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
        apply_output(path, produced, dst_dir, mode, backup_dir, root=root)

    return FileResult(path, fmt, original_size, len(produced), original_size - len(produced), status.OK, "")
