"""输出策略：覆盖 / 输出到目录 / 覆盖并备份。写入使用原子重命名。"""
from __future__ import annotations

import enum
import os
import shutil
from pathlib import Path

from .errors import LosslessCompressorError


class OutputMode(enum.Enum):
    OVERWRITE = "overwrite"
    TO_DIRECTORY = "to_directory"
    OVERWRITE_WITH_BACKUP = "overwrite_with_backup"


def plan_output(src, dst_dir, mode, backup_dir=None, root=None) -> Path:
    """计算输出目标路径。

    TO_DIRECTORY 模式下，若给出 root（用户导入的根目录），
    则保留 src 相对 root 的目录结构。
    """
    if mode in (OutputMode.OVERWRITE, OutputMode.OVERWRITE_WITH_BACKUP):
        return src
    if dst_dir is None:
        raise LosslessCompressorError("输出目录未指定")
    if root is not None:
        try:
            rel = Path(src).resolve().relative_to(Path(root).resolve())
        except ValueError:
            rel = Path(Path(src).name)
        return Path(dst_dir) / rel
    return Path(dst_dir) / Path(src).name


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


def apply_output(src, data, dst_dir, mode, backup_dir=None, root=None) -> Path:
    """按策略写入结果，返回最终文件路径。"""
    target = plan_output(src, dst_dir, mode, backup_dir, root)
    if mode is OutputMode.OVERWRITE_WITH_BACKUP:
        if backup_dir is None:
            backup_dir = Path(src).parent / "_backup"
        backup_dir = Path(backup_dir)
        backup_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, backup_dir / Path(src).name)
    write_atomic(target, data)
    return target