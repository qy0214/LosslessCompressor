"""后台任务执行器：QThreadPool + QRunnable。

跨线程只通过 Signal 通信：工作线程只调用 worker 的内部回调，
所有对外通知（file_done / progress / finished）都由 Signal 发出。
"""
from __future__ import annotations

import os
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from ..core.detect import detect_format
from ..core.output import OutputMode
from ..core.pipeline import FileResult, process_file


def _cpu_count() -> int:
    return os.cpu_count() or 4


def worker_threads() -> int:
    """普通任务的并发线程数。"""
    return max(1, min(8, _cpu_count() - 1))


def png_semaphore() -> int:
    """PNG 任务的并发上限。oxipng 内部已多线程，需限流避免过度订阅。"""
    return max(1, _cpu_count() // 4)


class _Task(QRunnable):
    """单个文件的处理任务。

    emit(index, result): result 为 FileResult 表示真正处理过；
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
        is_canceled,
        batch_id: int = 0,
    ) -> None:
        super().__init__()
        self.batch_id = batch_id
        self.index = index
        self.path = Path(path)
        self.mode = mode
        self.dst_dir = dst_dir
        self.backup_dir = backup_dir
        self.level = level
        self._emit = emit
        self._lock = lock
        self._is_canceled = is_canceled

    def run(self) -> None:
        if self._is_canceled():
            # 已取消：不做任何处理，交给 worker 记账，保证完成计数仍然闭合。
            self._safe_emit(None)
            return

        # PNG 任务需要限流：oxipng 内部已多线程，并发过高会过度订阅。
        # 格式判定只认魔数，扩展名不参与。
        is_png = detect_format(self.path) == "png"
        acquired = self._lock.acquire() if is_png else False
        try:
            if self._is_canceled():
                result = None
            else:
                try:
                    result: FileResult = process_file(
                        self.path,
                        self.mode,
                        dst_dir=self.dst_dir,
                        backup_dir=self.backup_dir,
                        level=self.level,
                    )
                except Exception as exc:  # 单个文件失败不能影响整批
                    result = FileResult(
                        path=self.path,
                        fmt="",
                        original_size=self._size(),
                        new_size=self._size(),
                        saved=0,
                        status="failed",
                        message=str(exc),
                    )
        finally:
            if acquired:
                self._lock.release()
        self._safe_emit(result)

    def _safe_emit(self, result) -> None:
        """通知 worker。worker 已被销毁时安静退出，避免线程里抛异常。"""
        try:
            self._emit(self.batch_id, self.index, result)
        except RuntimeError:
            pass

    def _size(self) -> int:
        try:
            return self.path.stat().st_size
        except OSError:
            return 0


class CompressWorker(QObject):
    """后台批量处理。

    信号：
        file_done(int, object)  行号, FileResult
        progress(int, int)      已完成数, 总数
        finished()              一批任务全部结束（含被取消）时发出，且至多一次
    """

    file_done = Signal(int, object)
    progress = Signal(int, int)
    finished = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(worker_threads())
        self._state_lock = threading.Lock()
        self._png_lock = threading.Semaphore(png_semaphore())
        self._canceled = False
        self._completed = 0
        self._total = 0
        self._inflight = 0
        self._finished_emitted = False
        self._batch_id = 0

    # -- 对外接口 ---------------------------------------------------------
    def cancel(self) -> None:
        """请求取消。

        已在运行的任务跑完当前文件后停止；排队中的任务会被跳过处理，
        但仍计入完成数，保证 finished 一定会发出且只发一次。
        """
        with self._state_lock:
            self._canceled = True

    def start(self, items, mode: OutputMode, dst_dir=None, backup_dir=None, level: int = 2) -> None:
        """提交一批任务。items 为 (行号, 路径) 列表。"""
        items = list(items)
        with self._state_lock:
            self._batch_id += 1
            batch_id = self._batch_id
            self._canceled = False
            self._completed = 0
            self._total = len(items)
            self._inflight = len(items)
            self._finished_emitted = False

        if not items:
            self._emit_finished()
            return

        for index, path in items:
            task = _Task(
                index,
                path,
                mode,
                dst_dir,
                backup_dir,
                level,
                self._on_file_done,
                self._png_lock,
                self._is_canceled,
                batch_id,
            )
            self._pool.start(task)

    # -- 内部实现 ---------------------------------------------------------
    def _is_canceled(self) -> bool:
        with self._state_lock:
            return self._canceled

    def _on_file_done(self, batch_id: int, index: int, result) -> None:
        """工作线程回调。计数与判定都在锁保护下完成。"""
        with self._state_lock:
            if batch_id != self._batch_id:
                # 上一批任务的迟到回调，丢弃，避免污染当前批次计数
                return
            self._completed += 1
            completed = self._completed
            total = self._total
            self._inflight -= 1
            last = self._inflight <= 0 and not self._finished_emitted
            if last:
                self._finished_emitted = True

        if result is not None:
            self.file_done.emit(index, result)
        self.progress.emit(completed, total)
        if last:
            self.finished.emit()

    def _emit_finished(self) -> None:
        """保证一批任务结束时 finished 至多发出一次。"""
        with self._state_lock:
            if self._finished_emitted:
                return
            self._finished_emitted = True
        self.finished.emit()
