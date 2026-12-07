# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""后台目录扫描：把递归遍历与格式探测移出 GUI 线程。

几万个文件的目录如果在 GUI 线程里逐个 `stat` + 读文件头，界面会长时间冻结。
这里用 QThread 扫描，并成批把结果发回主线程：逐文件发信号会让主线程的事件队列
堆积几万条消息，插入表格时又会反复触发行/列宽重算，表现同样是「卡死」。

只把文件头能判定为图片的文件发给界面；纯文本、压缩包、程序等非图片不再进入列表。
直接添加的单个文件仍会保留「已跳过（非图片）」行，方便用户看到原因。
"""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from ..core.detect import detect_format

BACKUP_DIR_NAME = "_backup"
# 每批回传的文件数。太大单次插入会停顿，太小仍会产生过多事件；
# 256 在「几万张」量级下通常只需几十到几百次批量插入。
BATCH_SIZE = 256
# 每检查多少个文件回报一次进度，避免全是非图片的大目录看起来像卡死。
PROGRESS_EVERY = 512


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

    def run(self) -> None:  # noqa: D401 - QThread 入口
        batch: list[tuple[Path, str, int]] = []
        seen = 0
        for dirpath, dirnames, filenames in os.walk(self.root):
            if self._canceled:
                return
            dirnames[:] = sorted(
                d for d in dirnames if not d.startswith(BACKUP_DIR_NAME)
            )
            for name in sorted(filenames):
                if self._canceled:
                    return
                seen += 1
                child = Path(dirpath) / name
                try:
                    if not child.is_file():
                        continue
                    size = child.stat().st_size
                except OSError:
                    continue
                fmt = detect_format(child)
                if not fmt:
                    # 非图片不进入压缩列表，只计数供状态栏提示。
                    self.ignored_count += 1
                else:
                    batch.append((child, fmt, size))
                    self.found_count += 1
                    if len(batch) >= BATCH_SIZE:
                        self.found_batch.emit(batch)
                        batch = []
                        self.progress.emit(seen, self.found_count)
                if seen % PROGRESS_EVERY == 0:
                    self.progress.emit(seen, self.found_count)

        if batch and not self._canceled:
            self.found_batch.emit(batch)
