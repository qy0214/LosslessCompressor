# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""输出策略：覆盖 / 输出到目录 / 覆盖并备份。写入使用原子重命名。"""
from __future__ import annotations

import enum
import hashlib
import os
import shutil
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from .detect import FORMAT_EXTENSIONS, detect_format
from .errors import LosslessCompressorError


class OutputMode(enum.Enum):
    OVERWRITE = "overwrite"
    TO_DIRECTORY = "to_directory"
    OVERWRITE_WITH_BACKUP = "overwrite_with_backup"


# 平铺输出（root=None）时，不同目录的同名文件会解析到同一目标路径。
# 检测到「目标已存在且内容不同」时自动改名，用锁把「检测 -> 写入」
# 串行化，否则并发时都检测不到冲突（TOCTOU）。_NAME_LOCK 负责同进程线程，
# _output_lock 再叠加 OS 文件锁覆盖多进程；锁只覆盖写盘段，吞吐不受影响。
_NAME_LOCK = threading.Lock()


def _lock_path_for(directory: Path) -> Path:
    """同一输出目录在所有进程间共享一把锁；锁文件放在临时目录，不污染输出。"""
    key = hashlib.sha256(
        str(Path(directory).resolve()).replace("\\", "/").lower().encode("utf-8")
    ).hexdigest()[:16]
    return Path(tempfile.gettempdir()) / f"lossless-compressor-{key}.lock"


_LOCK_PREFIX = "lossless-compressor-"
_STALE_LOCK_SECONDS = 7 * 24 * 3600


def cleanup_stale_locks() -> int:
    """清理临时目录里长期未使用的输出锁文件，返回删除数量。

    锁文件按输出目录哈希命名，长期使用会累积（每个不同输出目录一个）。
    只有「最后使用时间超过 7 天」且「当前没被任何进程持有」的才删除：
    先用非阻塞文件锁确认无人持有，再删除；持有中的锁文件一律跳过。
    任何异常都静默忽略（清理失败不影响主流程）。
    """
    removed = 0
    now = time.time()
    temp = Path(tempfile.gettempdir())
    try:
        candidates = list(temp.glob(f"{_LOCK_PREFIX}*.lock"))
    except OSError:
        return 0
    for path in candidates:
        try:
            if now - path.stat().st_mtime < _STALE_LOCK_SECONDS:
                continue
            with path.open("a+b") as fh:
                fh.seek(0)
                if os.name == "nt":
                    import msvcrt

                    try:
                        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                    except OSError:
                        continue  # 正被其它进程使用
                    try:
                        fh.seek(0)
                        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                    except OSError:
                        pass
                else:  # pragma: no cover - 产品目标是 Windows
                    import fcntl

                    try:
                        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except OSError:
                        continue
                    try:
                        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                    except OSError:
                        pass
            path.unlink()
            removed += 1
        except OSError:
            continue
    return removed


@contextmanager
def _output_lock(directory: Path):
    """进程内 + 跨进程的输出目录锁。

    只用 threading.Lock 挡不住两个 CLI 进程同时向同一 --dst 平铺输出：
    「检测同名 -> 改名 -> 写入」仍会交错。这里再叠加一把操作系统文件锁，
    进程崩溃时由系统自动释放。
    """
    with _NAME_LOCK:
        lock_path = _lock_path_for(directory)
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        fh = lock_path.open("a+b")
        try:
            if fh.seek(0, os.SEEK_END) == 0:
                fh.write(b"\x00")
                fh.flush()
            fh.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
            else:  # pragma: no cover - 产品目标是 Windows，保留 POSIX 可测性
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            # 记录「最后使用时间」，stale 清理据此判断是否可以删除
            try:
                os.utime(lock_path, None)
            except OSError:
                pass
            try:
                yield
            finally:
                try:
                    fh.seek(0)
                    if os.name == "nt":
                        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                    else:  # pragma: no cover
                        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
        finally:
            fh.close()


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


def _backup_destination(src_path: Path, backup_dir: Path) -> Path | None:
    """为备份选择一个不会覆盖既有原始副本的路径。

    已存在同名备份且内容与当前源文件相同 => 无需重复复制，返回 None；
    内容不同 => 依次尝试 ``<stem>-1<suffix>``、``<stem>-2<suffix>``…
    必须在 _BACKUP_LOCK 内调用（与复制段串行，消除 TOCTOU）。
    """
    candidate = backup_dir / src_path.name
    if not candidate.exists():
        return candidate
    try:
        if candidate.is_file() and _sha256_of(candidate) == _sha256_of(src_path):
            return None  # 同一份内容已经备份过
    except OSError:
        pass
    serial = 0
    while True:
        serial += 1
        candidate = backup_dir / f"{src_path.stem}-{serial}{src_path.suffix}"
        if not candidate.exists():
            return candidate


def write_atomic(target: Path, data: bytes) -> None:
    """写入文件。先写临时文件，成功后原子重命名。

    临时文件用 mkstemp 生成唯一名字：同名源文件并发输出到同一个目标目录时，
    固定的 `<name>.tmp` 会被两个线程同时写坏。

    重命名带退避重试：Windows 上多个线程同时 replace 到同一个目标文件时，
    系统可能瞬时返回「拒绝访问」（WinError 5，共享冲突）。这是操作系统层面的
    瞬时状态而非真实失败，退避后重试即可；重试耗尽才向上抛错。
    """
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=target.name + ".", suffix=".tmp", dir=str(target.parent)
    )
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        _replace_with_retry(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _replace_with_retry(tmp_name: str, target: Path, attempts: int = 20) -> None:
    """原子重命名，遇到 Windows 瞬时共享冲突时退避重试。"""
    delay = 0.005
    last: OSError | None = None
    for attempt in range(attempts):
        try:
            os.replace(tmp_name, target)
            return
        except PermissionError as exc:  # WinError 5：目标文件被瞬时占用
            last = exc
            time.sleep(delay)
            delay = min(delay * 2, 0.2)
    # 不用 assert：python -O 会剥掉 assert，这里必须始终抛出真实原因
    raise last if last is not None else OSError(f"原子重命名失败: {tmp_name}")


def _sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _resolve_name_collision(target: Path, produced: bytes) -> Path:
    """平铺输出的同名冲突处理。

    目标已存在且内容与产物相同 => 重跑，直接覆盖（无害）；
    目标已存在且内容不同 => 另一个文件的真实产物，绝不能覆盖：
    自动改成 <stem>-1.<ext>、<stem>-2.<ext>… 直到无冲突。
    必须在 _NAME_LOCK 内调用（与写入段串行，消除 TOCTOU）。
    """
    produced_sha = hashlib.sha256(produced).hexdigest()
    candidate = target
    serial = 0
    while candidate.is_file():
        try:
            if _sha256_of(candidate) == produced_sha:
                return candidate  # 重跑：同内容，覆盖无害
        except OSError:
            return candidate  # 读不了就按原路径写，失败会向上报
        serial += 1
        candidate = target.with_name(
            f"{target.stem}-{serial}{target.suffix}"
        )
    return candidate


def apply_output(src, data, dst_dir, mode, backup_dir=None, root=None, target_fmt=None) -> Path:
    """按策略写入结果，返回最终文件路径。

    时间戳口径：输出文件的 mtime 沿用源文件（归档场景里 mtime 是元数据：
    拍摄/下载时间不因压缩而改变）。覆盖模式在写入前先取源时间戳
    （覆盖后就没了）；备份副本用 copy2，本就保留 mtime。
    时间戳还原失败不算业务失败（只影响元数据，不影响像素）。
    """
    src_path = Path(src)
    target = plan_output(src_path, dst_dir, mode, backup_dir, root, target_fmt)
    if mode is OutputMode.OVERWRITE_WITH_BACKUP:
        if backup_dir is None:
            backup_dir = src_path.parent / "_backup"
        backup_dir = Path(backup_dir)
        backup_dir.mkdir(parents=True, exist_ok=True)
        with _output_lock(backup_dir):
            backup_path = _backup_destination(src_path, backup_dir)
            if backup_path is not None:
                shutil.copy2(src_path, backup_path)

    # 必须在覆盖之前读源时间戳；TO_DIRECTORY 模式下源文件不会被改写，
    # 但同样要在写盘前取好，统一一条路径。
    try:
        src_stat = src_path.stat()
        # ns 级精度：浮点秒会在高位丢失纳秒，ntfs 时间戳对比会失败
        keep_times = (src_stat.st_atime_ns, src_stat.st_mtime_ns)
    except OSError:
        keep_times = None

    if mode is OutputMode.TO_DIRECTORY:
        # 平铺模式（root=None）下不同目录的同名文件解析到同一目标：
        # 检测+改名+写入必须在锁内串行，否则并发同名任务互相覆盖。
        with _output_lock(target.parent):
            target = _resolve_name_collision(target, data)
            write_atomic(target, data)
            if keep_times is not None:
                try:
                    os.utime(target, ns=keep_times)
                except OSError:
                    pass
            return target

    write_atomic(target, data)

    if keep_times is not None:
        try:
            os.utime(target, ns=keep_times)
        except OSError:
            pass
    return target