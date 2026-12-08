# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""后台任务执行器：QThreadPool + QRunnable。

跨线程只通过 Signal 通信：工作线程只调用 worker 的内部回调，
所有对外通知（file_done / progress / finished）都由 Signal 发出。

批次模型：
    每批任务拥有独立的取消事件与计数。取消只影响当前批次；
    已取消批次的任务此后永远不会再执行处理，不会被后续 start() 复活。
    被新批次取代的旧批次在 drain（inflight 归零）时静默结算，
    不污染新批次的 file_done / progress。
"""
from __future__ import annotations

import os
import threading
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from ..core.detect import detect_format
from ..core.ledger import ProcessedLedger, config_fp, should_skip, sha256_file
from ..core.output import OutputMode
from ..core.pipeline import FileResult, process_file, status


def _cpu_count() -> int:
    return os.cpu_count() or 4


def worker_threads() -> int:
    """普通任务的并发线程数。"""
    return max(1, min(8, _cpu_count() - 1))


def png_semaphore() -> int:
    """PNG 任务的并发上限。oxipng 内部已多线程，需限流避免过度订阅。"""
    return max(1, _cpu_count() // 4)


# 超过这个大小视为「大文件」。处理单个大文件时内存占用与文件体积成正比
# （读入的字节 + 解码后的像素 + 产物副本可能同时存在），
# 8 个线程同时处理超大 TIFF/PSD 会把内存打满。
LARGE_FILE_BYTES = 64 * 1024 * 1024


def large_file_semaphore() -> int:
    """大文件任务的并发上限：大文件内存占用大，必须串行化处理。"""
    return 1


class _Batch:
    """一批任务的独立状态。

    取消事件与计数都属于批次本身，批次之间互不影响：
    取消一个批次不会影响其它批次，正在跑的批次也不会被别的批次重置。
    """

    def __init__(self, batch_id: int, total: int) -> None:
        self.id = batch_id
        self.total = total
        self.completed = 0
        self.inflight = total
        self.finished_emitted = False
        self.cancel_event = threading.Event()

    def is_canceled(self) -> bool:
        return self.cancel_event.is_set()

    def cancel(self) -> None:
        self.cancel_event.set()


class _Task(QRunnable):
    """单个文件的处理任务。

    无论成功、失败还是抛异常，run() 都保证只回调 worker 一次：
    result 为 FileResult 表示已处理（成功或失败），
    result 为 None 表示任务被取消（未做任何处理）。
    """

    def __init__(
        self,
        index: int,
        path,
        mode: OutputMode,
        dst_dir,
        backup_dir,
        level: int,
        emit,
        lock: threading.Semaphore,
        batch: _Batch,
        large_lock: threading.Semaphore | None = None,
        target_fmt: str | None = None,
        root=None,
        fmt: str = "",
        quality: int = 90,
        use_ledger: bool = False,
        ledger: ProcessedLedger | None = None,
        cfg: str = "",
        started_emit=None,
    ) -> None:
        super().__init__()
        self.index = index
        self.path = Path(path)
        self.mode = mode
        self.dst_dir = dst_dir
        self.backup_dir = backup_dir
        self.level = level
        self.target_fmt = target_fmt
        self.root = root
        self.fmt = fmt
        self.quality = quality
        self._emit = emit
        self._started_emit = started_emit
        self._lock = lock
        self._large_lock = large_lock
        self._batch = batch
        self._use_ledger = use_ledger
        self._ledger = ledger
        self._cfg = cfg

    def run(self) -> None:
        # 实时状态：任务真正开始处理前先亮灯。emit 是跨线程 Signal，
        # 排队投递到主线程，不涉及锁，放在 try 外安全。
        if self._started_emit is not None:
            self._started_emit(self.index)
        # 顶层兜底：任何异常都不能逃出 run()，
        # 否则 _on_file_done 不会被调用，整批的 inflight 降不到 0，
        # finished 永不发出，界面会永久卡在“处理中”。
        try:
            result = self._process()
        except Exception as exc:
            result = self._failed_result(exc)
        self._safe_emit(result)

    def _process(self) -> FileResult | None:
        if self._batch.is_canceled():
            # 已取消：不做任何处理，交给 worker 记账，保证完成计数仍然闭合。
            return None

        # PNG 任务需要限流：oxipng 内部已多线程，并发过高会过度订阅。
        # 只有「同格式 PNG 优化」会调用 oxipng；转换为 PNG 走 Pillow，不需要限流。
        # 行里已有格式时直接复用，避免重复读文件头。
        fmt = self.fmt or detect_format(self.path) or ""

        # 已处理账本：内容哈希 + 配置指纹都命中，且产物验证通过，则直接跳过。
        # 跳过发生在 PNG 限流与大文件限流之前：跳过的任务不占并发名额。
        if self._use_ledger and self._ledger is not None and fmt:
            if self._try_skip_ledger(fmt):
                return self._skipped_result(fmt)

        needs_png_lock = fmt == "png" and self.target_fmt is None
        acquired = self._lock.acquire() if needs_png_lock else False

        # 超大文件单独限流：内存占用随文件体积线性增长，
        # 多个大文件并发会把内存打满（表现为系统变慢甚至进程被杀）。
        large_acquired = False
        if self._large_lock is not None and self._size() > LARGE_FILE_BYTES:
            self._large_lock.acquire()
            large_acquired = True
        try:
            if self._batch.is_canceled():
                return None
            try:
                kwargs = {
                    "dst_dir": self.dst_dir,
                    "backup_dir": self.backup_dir,
                    "level": self.level,
                    "target_fmt": self.target_fmt,
                    "root": self.root,
                    "quality": self.quality,
                    "fmt": fmt,
                }
                if self._use_ledger:
                    # 只有启用账本时才要求哈希，关闭账本时对 process_file 零侵入
                    kwargs["want_hashes"] = True
                result = process_file(self.path, self.mode, **kwargs)
            except Exception as exc:  # 单个文件失败不能影响整批
                return self._failed_result(exc)
            if (
                self._use_ledger
                and self._ledger is not None
                and result.status == status.OK
                and result.input_sha256
                and result.output_sha256
            ):
                # 账本只是「下次可跳过」的优化：写失败不能让已成功落盘的文件
                # 变成失败行，否则报告与磁盘真实状态矛盾。
                try:
                    self._ledger.record(
                        self._cfg,
                        result.input_sha256,
                        result.output_sha256,
                        self.path,
                        result.saved,
                    )
                except OSError as exc:
                    warning = f"账本未写入（文件已成功处理）: {exc}"
                    message = f"{result.message}；{warning}" if result.message else warning
                    result = replace(result, message=message)
            return result
        finally:
            if large_acquired and self._large_lock is not None:
                self._large_lock.release()
            if acquired:
                self._lock.release()

    def _skipped_result(self, fmt: str) -> FileResult:
        """账本命中的跳过结果：行状态可见、计入进度，但不做任何处理。"""
        size = self._size()
        return FileResult(
            path=self.path,
            fmt=fmt,
            original_size=size,
            new_size=size,
            saved=0,
            status=status.SKIPPED_DONE,
            message="已跳过（账本命中：该配置下已处理且结果未变）",
        )

    def _try_skip_ledger(self, fmt: str) -> bool:
        """账本命中则返回 True（调用方直接返回跳过结果）。任何读取异常都按未命中处理。"""
        try:
            self._ledger.load()
            content_sha = sha256_file(self.path)
            if should_skip(
                self._ledger,
                self._cfg,
                content_sha,
                self.path,
                self.mode,
                dst_dir=self.dst_dir,
                root=self.root,
                target_fmt=self.target_fmt,
            ):
                return True
        except OSError:
            return False
        return False

    def _failed_result(self, exc: BaseException) -> FileResult:
        size = self._size()
        return FileResult(
            path=self.path,
            fmt="",
            original_size=size,
            new_size=size,
            saved=0,
            status=status.FAILED,
            message=str(exc),
        )

    def _safe_emit(self, result) -> None:
        """通知 worker。worker 已被销毁时安静退出，避免线程里抛异常。"""
        try:
            self._emit(self._batch, self.index, result)
        except RuntimeError:
            pass

    def _size(self) -> int:
        try:
            return self.path.stat().st_size
        except Exception:
            # 路径非法（含 NUL）、文件不存在、是目录等一律按 0 处理
            return 0


class CompressWorker(QObject):
    """后台批量处理。

    信号：
        file_started(int)       行号：任务开始处理时发出（实时状态展示）
        file_done(int, object)  行号, FileResult
        progress(int, int)      已完成数, 总数
        finished()              当前批次结束（含被取消）时发出，且至多一次
    """

    file_started = Signal(int)
    file_done = Signal(int, object)
    progress = Signal(int, int)
    finished = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(worker_threads())
        self._state_lock = threading.Lock()
        self._png_lock = threading.Semaphore(png_semaphore())
        self._large_lock = threading.Semaphore(large_file_semaphore())
        self._batch_seq = 0
        self._current: _Batch | None = None
        self._ledger = ProcessedLedger()

    # -- 对外接口 ---------------------------------------------------------
    def shutdown(self, timeout_ms: int = -1) -> bool:
        """关闭窗口/退出前调用：取消当前批次并等待所有任务真正结束。

        正在处理的那个文件无法中断（外部工具调用不可中断），必须等它落盘，
        否则会留下半截输出。返回 True 表示线程池已排空。
        ``timeout_ms=-1`` 表示一直等。
        """
        self.cancel()
        return self._pool.waitForDone(timeout_ms)

    def cancel(self) -> None:
        """请求取消当前批次。

        只设置当前批次的取消事件，其它批次的事件不受影响；
        已取消批次的任务此后永远不会再执行处理，不会被后续 start() 复活。
        """
        with self._state_lock:
            batch = self._current
        if batch is not None:
            batch.cancel()

    def start(
        self,
        items,
        mode: OutputMode,
        dst_dir=None,
        backup_dir=None,
        level: int = 2,
        target_fmt: str | None = None,
        quality: int = 90,
        use_ledger: bool = False,
    ) -> None:
        """提交一批任务。

        items 的元素支持三种形状：
            (行号, 路径)                  —— root=None，输出到目录时平铺
            (行号, 路径, 根目录)          —— root 用于保留输出时的相对目录结构
            (行号, 路径, 根目录, 格式)    —— 复用导入时已探测的格式，避免重复读文件

        use_ledger=True 时启用已处理账本：内容哈希与配置指纹命中的文件直接跳过，
        失败/取消/新文件照常处理，因此天然支持断点续跑。

        新批次会取代旧批次：旧批次 drain 时静默结算，
        不会污染新批次的 file_done / progress。
        """
        items = list(items)
        cfg = ""
        if use_ledger:
            self._ledger.load()
            cfg = config_fp(mode, level, target_fmt, quality, dst_dir)
        self._use_ledger = bool(use_ledger)
        with self._state_lock:
            self._batch_seq += 1
            batch = _Batch(self._batch_seq, len(items))
            self._current = batch

        if not items:
            self._drain(batch)
            return

        for item in items:
            index, path = item[0], item[1]
            # root 是按文件的：不同文件可能来自不同的导入根目录
            root = item[2] if len(item) > 2 else None
            fmt = item[3] if len(item) > 3 else ""
            task = _Task(
                index,
                path,
                mode,
                dst_dir,
                backup_dir,
                level,
                self._on_file_done,
                self._png_lock,
                batch,
                self._large_lock,
                target_fmt,
                root,
                fmt,
                quality,
                use_ledger,
                self._ledger,
                cfg,
                started_emit=self.file_started.emit,
            )
            self._pool.start(task)

    # -- 内部实现 ---------------------------------------------------------
    def _on_file_done(self, batch: _Batch, index: int, result) -> None:
        """工作线程回调。计数与判定都在锁保护下完成。"""
        with self._state_lock:
            batch.completed += 1
            batch.inflight -= 1
            completed = batch.completed
            total = batch.total
            drained = batch.inflight <= 0 and not batch.finished_emitted
            if drained:
                batch.finished_emitted = True
            is_current = self._current is batch

        if not is_current:
            # 已被新批次取代的旧批次：静默结算，不污染新批次的信号
            return

        if result is not None:
            self.file_done.emit(index, result)
        self.progress.emit(completed, total)
        if drained:
            if self._use_ledger:
                self._ledger.flush()
            self.finished.emit()

    def _drain(self, batch: _Batch) -> None:
        """批次结算。当前批次恰好发一次 finished，旧批次静默结束。"""
        with self._state_lock:
            if batch.inflight > 0 or batch.finished_emitted:
                return
            batch.finished_emitted = True
            is_current = self._current is batch
        if is_current:
            self.finished.emit()
