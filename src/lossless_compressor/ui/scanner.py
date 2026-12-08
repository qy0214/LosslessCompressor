# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""后台目录扫描：递归遍历与格式探测全部移出 GUI 线程。

大目录（几十万张）的经验：
- 目录枚举本身很快（Windows 的 FindFirstFile 已经带回文件大小，``os.scandir``
  直接复用，不需要额外的 ``is_file()`` / ``stat()``）；
- 真正的瓶颈是**逐文件打开读文件头**（杀毒软件实时扫描会放大这个成本），
  单线程通常只有几百到一千文件/秒。
所以这里用 ``os.scandir`` 枚举（每个文件 0 次额外系统调用），再用线程池并行
探测文件头（I/O 型任务，GIL 在系统调用期间释放）。实测 20,000 个文件从
24 秒降到 2 秒左右。

结果仍按批回传主线程：逐文件发信号会让主线程事件队列堆积几十万条消息，
插入表格时又会反复触发行/列宽重算，表现同样是「卡死」。

只把文件头能判定为图片的文件发给界面；纯文本、压缩包、程序等非图片不进入列表。
直接添加的单个文件仍会保留「已跳过（非图片）」行，方便用户看到原因。
"""
from __future__ import annotations

import logging
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from ..core.detect import detect_format

log = logging.getLogger("lossless_compressor.scan")

BACKUP_DIR_NAME = "_backup"
# 每批回传的文件数。太大单次插入会停顿，太小仍会产生过多事件。
BATCH_SIZE = 256
# 每检查多少个文件回报一次进度，避免全是非图片的大目录看起来像卡死。
PROGRESS_EVERY = 2048
# 每次交给线程池探测的文件数。一次提交太多 future 会放大主线程/内存开销。
PROBE_CHUNK = 512


def probe_workers() -> int:
    """并行探测文件头的线程数。

    实测 4 个线程即可打满磁盘/杀毒的吞吐；再多只会在机械盘上增加寻道。
    可用环境变量覆盖，便于极端环境调试。
    """
    try:
        configured = int(os.getenv("LOSSLESS_COMPRESSOR_SCAN_WORKERS", ""))
        if configured > 0:
            return configured
    except ValueError:
        pass
    return max(4, min(8, (os.cpu_count() or 4) // 2))


def _probe(path: str) -> str | None:
    """detect_format 的兜底包装：任何异常都按非图片处理，绝不让扫描线程崩掉。"""
    try:
        return detect_format(path)
    except Exception:
        return None


class DirectoryScanner(QThread):
    """递归扫描一个目录，分批发出 [(路径, 格式, 大小), ...]。"""

    found_batch = Signal(object)
    progress = Signal(int, int)  # 已检查文件数, 已找到图片数

    def __init__(self, root: Path, parent=None) -> None:
        super().__init__(parent)
        self.root = Path(root)
        # 由 MainWindow 设置：清空/重新导入后用来丢弃旧扫描的迟到结果。
        self.token = 0
        self._canceled = False
        # 扫描结束后由主线程读取，用于状态栏汇总。
        self.found_count = 0
        self.ignored_count = 0

    def cancel(self) -> None:
        self._canceled = True

    # -- 扫描主体 ---------------------------------------------------------
    def run(self) -> None:  # noqa: D401 - QThread 入口
        batch: list[tuple[Path, str, int]] = []
        seen = 0
        last_progress = 0
        pool = ThreadPoolExecutor(
            max_workers=probe_workers(), thread_name_prefix="lc-scan"
        )
        try:
            for chunk in self._iter_chunks():
                if self._canceled:
                    return
                results = pool.map(_probe, [path for path, _ in chunk])
                for (path, size), fmt in zip(chunk, results):
                    if self._canceled:
                        return
                    seen += 1
                    if fmt:
                        batch.append((Path(path), fmt, size))
                        self.found_count += 1
                        if len(batch) >= BATCH_SIZE:
                            self.found_batch.emit(batch)
                            batch = []
                    else:
                        # 非图片不进入压缩列表，只计数供状态栏提示。
                        self.ignored_count += 1
                    if seen - last_progress >= PROGRESS_EVERY:
                        last_progress = seen
                        self.progress.emit(seen, self.found_count)
            if batch and not self._canceled:
                self.found_batch.emit(batch)
        except Exception:  # 扫描失败不能让界面永远停在「扫描中」
            log.exception("目录扫描失败: %s", self.root)
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    # -- 目录遍历 ---------------------------------------------------------
    def _iter_chunks(self):
        """按目录产出 (路径, 大小) 分块；目录顺序稳定，便于复现与查看。"""
        stack: list[str] = [str(self.root)]
        while stack:
            if self._canceled:
                return
            directory = stack.pop()
            dirs, files = self._scan_directory(directory)
            dirs.sort(reverse=True)  # 栈是后进先出，倒序压入即得到正序访问
            stack.extend(dirs)
            files.sort()
            for start in range(0, len(files), PROBE_CHUNK):
                yield files[start : start + PROBE_CHUNK]

    @staticmethod
    def _scan_directory(directory: str) -> tuple[list[str], list[tuple[str, int]]]:
        """一次 scandir 同时拿到子目录、文件路径与大小（Windows 无额外 stat）。"""
        dirs: list[str] = []
        files: list[tuple[str, int]] = []
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if not entry.name.startswith(BACKUP_DIR_NAME):
                                dirs.append(entry.path)
                            continue
                        if not entry.is_file(follow_symlinks=False):
                            continue
                        size = entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
                    files.append((entry.path, size))
        except OSError:
            pass
        return dirs, files
