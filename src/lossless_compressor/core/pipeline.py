# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""编排：探测 -> 优化/转换 -> 校验 -> 落盘。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..engines import get_engine
from .convert import CONVERT_TARGETS, LOSSY_TARGETS, convert_bytes
from .detect import detect_format
from .errors import LosslessCompressorError
from .ledger import sha256_bytes
from .output import OutputMode, apply_output
from .verify import frame_count, verify_lossless


class status:
    """处理状态常量。"""

    OK = "ok"
    SKIPPED_NOT_IMAGE = "skipped_not_image"
    SKIPPED_DONE = "skipped_done"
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
    # 可选内容哈希（want_hashes=True 时由流水线填充，供已处理账本使用）
    input_sha256: str | None = None
    output_sha256: str | None = None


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
    want_hashes: bool = False,
    input_sha256: str | None = None,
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
    if not lossy and target != "jxl":
        # 第二道防线：跨格式转换时帧时长属于元数据而不是像素（静态目标格式承载不了
        # 动画时长），只比像素与帧数；同格式转换仍然严格比对帧时长。
        # jxl 例外：Pillow 读不了 JXL，它的强校验（JPEG 字节级还原 / djxl 解码
        # 像素比对）已在 convert_bytes 内部完成，这里重复跑只会误判。
        check = verify_lossless(
            original, produced, fmt=target, check_duration=(target == fmt)
        )
        if not check.identical:
            return FileResult(
                path, fmt, original_size, original_size, 0, status.FAILED,
                f"未通过像素校验: {check.reason}",
            )

    # 转换负收益保护（仅无损跨格式）：无损转换的目的是「更小的等价物」。
    # 产物不比源小时不写盘（实测有损 WebP→JXL 无损膨胀 3 倍），
    # 记账为 in==out，重跑自动跳过。
    # 同格式转换（png→png）是用户显式要目标格式，即使更大也写；
    # 有损 JPEG 目标不是等价物承诺（GUI 已标注有损），也不拦。
    if (
        target != fmt
        and target not in LOSSY_TARGETS
        and len(produced) >= original_size
    ):
        return FileResult(
            path, fmt, original_size, original_size, 0, status.OK,
            f"转换负收益：{target} 产物 ({len(produced)} B) 不小于源文件，已保留原文件",
            input_sha256=input_sha256,
            output_sha256=input_sha256 if want_hashes else None,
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
    elif target == "jxl" and fmt == "jpeg":
        message = "已转换为 jxl（无损转码，djxl 可逐字节还原原 JPEG）"
    elif target == "jxl":
        message = "已转换为 jxl（像素级无损）"
    else:
        message = f"已转换为 {target}（像素级无损）"
    out_sha = sha256_bytes(produced) if want_hashes else None
    return FileResult(
        path, fmt, original_size, len(produced), original_size - len(produced), status.OK, message,
        input_sha256=input_sha256, output_sha256=out_sha,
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
    want_hashes: bool = False,
) -> FileResult:
    """处理单个文件。任何失败都不得损坏原文件。

    target_fmt 为空时走同格式无损优化；非空时走格式转换（不做同格式优化）。

    root 非空时，输出到目录的模式会保留 src 相对 root 的目录结构，
    避免不同子目录下的同名文件写到同一目标造成互相覆盖。

    fmt 非空时直接复用调用方已探测到的格式，不再重复读文件头；
    调用方必须保证它就是该文件当前的真实格式（导入时的探测结果）。

    want_hashes=True 时为 OK 结果计算输入/输出内容的 SHA-256（供已处理账本
    记账）；哈希只在需要时计算，默认关闭避免纯开销。
    """
    path = Path(path)
    fmt = fmt or detect_format(path)
    if fmt is None:
        # detect_format 会吞掉 OSError；文件可能在此刻已被删除/锁定，
        # stat 必须自己兜底，否则 process_file 会违反「失败也返回 FileResult」的契约。
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        return FileResult(path, "", size, size, 0, status.SKIPPED_NOT_IMAGE, "已跳过（非图片或无法读取）")

    try:
        original = path.read_bytes()
    except OSError as exc:
        return FileResult(
            path, fmt, 0, 0, 0, status.FAILED, f"读取失败: {exc}"
        )
    original_size = len(original)
    input_sha256 = sha256_bytes(original) if want_hashes else None

    if target_fmt:
        return _convert_file(
            path, fmt, original, original_size, mode, dst_dir, backup_dir, write,
            target_fmt, root, quality, want_hashes, input_sha256,
        )

    engine = get_engine(fmt)
    if engine is None:
        hint = ""
        if fmt in ("heic", "heif"):
            hint = "；HEIC/HEIF 可转换为 PNG 或 WebP"
        elif fmt in ("psd", "ico"):
            hint = f"；{fmt.upper()} 重写会丢失结构或尺寸条目，可转换为 PNG"
        elif fmt == "jxl":
            hint = "；JXL 已是高压缩无损格式，一般无需再优化，可转换回 PNG/JPEG"
        return FileResult(
            path, fmt, original_size, original_size, 0, status.UNSUPPORTED,
            f"暂无 {fmt} 的无损优化路径{hint}",
        )

    try:
        engine_result = engine.optimize(original, fmt, level=level)
        produced = engine_result.data
    except Exception as exc:
        return FileResult(path, fmt, original_size, original_size, 0, status.FAILED, str(exc))

    # 第二道防线：引擎没有内部校验过时才由流水线校验。
    # JPEG 引擎已在内部完成且只做一次的逐像素校验，避免重复解码 24MP 图。
    if not engine_result.verified:
        check = verify_lossless(original, produced, fmt)
        if not check.identical:
            return FileResult(path, fmt, original_size, original_size, 0, status.FAILED, f"未通过像素校验: {check.reason}")

    if len(produced) >= original_size:
        # 没有压缩空间：产物就是原图，输入/输出哈希相同，账本照样可以记账
        return FileResult(
            path, fmt, original_size, original_size, 0, status.OK, "无压缩空间",
            input_sha256=input_sha256, output_sha256=input_sha256,
        )

    if write:
        apply_output(path, produced, dst_dir, mode, backup_dir, root=root)

    return FileResult(
        path, fmt, original_size, len(produced), original_size - len(produced), status.OK, "",
        input_sha256=input_sha256, output_sha256=sha256_bytes(produced) if want_hashes else None,
    )
