"""输出策略：覆盖 / 输出到目录 / 覆盖并备份。写入使用原子重命名。"""
from __future__ import annotations

import enum
import os
import shutil
from pathlib import Path

from .detect import FORMAT_EXTENSIONS, detect_format
from .errors import LosslessCompressorError


class OutputMode(enum.Enum):
    OVERWRITE = "overwrite"
    TO_DIRECTORY = "to_directory"
    OVERWRITE_WITH_BACKUP = "overwrite_with_backup"


def plan_output(src, dst_dir, mode, backup_dir=None, root=None, target_fmt=None) -> Path:
    """计算输出目标路径。

    TO_DIRECTORY 模式下，若给出 root（用户导入的根目录），
    则保留 src 相对 root 的目录结构。

    target_fmt 非空时，结果文件的扩展名换成目标格式对应的扩展名
    （扩展名只用于输出命名提示，格式判定仍然只认魔数）。
    """
    if mode in (OutputMode.OVERWRITE, OutputMode.OVERWRITE_WITH_BACKUP):
        if target_fmt:
            # 覆盖类模式只能在同格式时原地覆盖：跨格式覆盖等于把原图弄没了。
            src_fmt = detect_format(src)
            if src_fmt is None:
                raise LosslessCompressorError(
                    "无法判定源文件格式，不能在覆盖模式下转换，请使用输出到新目录模式"
                )
            if src_fmt != target_fmt:
                raise LosslessCompressorError(
                    "跨格式转换不能覆盖原文件，请使用输出到新目录模式"
                )
            return Path(src)
        target = Path(src)
    elif dst_dir is None:
        raise LosslessCompressorError("输出目录未指定")
    elif root is not None:
        try:
            rel = Path(src).resolve().relative_to(Path(root).resolve())
        except ValueError:
            rel = Path(Path(src).name)
        target = Path(dst_dir) / rel
    else:
        target = Path(dst_dir) / Path(src).name

    if target_fmt:
        ext = FORMAT_EXTENSIONS.get(target_fmt)
        if ext is None:
            raise LosslessCompressorError(f"未知的目标格式: {target_fmt}")
        target = target.with_suffix(ext)
    return target


def write_atomic(target: Path, data: bytes) -> None:
    """写入文件。先写临时文件，成功后原子重命名。"""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
    except Exception:
        if tmp.exists():
            tmp.unlink()
        raise


def apply_output(src, data, dst_dir, mode, backup_dir=None, root=None, target_fmt=None) -> Path:
    """按策略写入结果，返回最终文件路径。"""
    target = plan_output(src, dst_dir, mode, backup_dir, root, target_fmt)
    if mode is OutputMode.OVERWRITE_WITH_BACKUP:
        if backup_dir is None:
            backup_dir = Path(src).parent / "_backup"
        backup_dir = Path(backup_dir)
        backup_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, backup_dir / Path(src).name)
    write_atomic(target, data)
    return target