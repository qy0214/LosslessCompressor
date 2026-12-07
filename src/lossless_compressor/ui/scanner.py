# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""后台目录扫描：把递归遍历与格式探测移出 GUI 线程。

几万个文件的目录如果在 GUI 线程里逐个 `stat` + 读文件头，界面会长时间冻结。
这里用 QThread 扫描，只把结果逐条发回主线程插入表格；主线程不做磁盘 IO。
"""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from ..core.detect import detect_format

BACKUP_DIR_NAME = "_backup"


class DirectoryScanner(QThread):
    """递归扫描一个目录，发出 (路径, 格式, 大小)。"""

    found = Signal(object, str, int)

    def __init__(self, root: Path, parent=None) -> None:
        super().__init__(parent)
        self.root = Path(root)
        # 由 MainWindow 设置：清空/重新导入后用来丢弃旧扫描的迟到结果。
        self.token = 0
        self._canceled = False

    def cancel(self) -> None:
        self._canceled = True

    def run(self) -> None:  # noqa: D401 - QThread 入口
        for dirpath, dirnames, filenames in os.walk(self.root):
            if self._canceled:
                return
            dirnames[:] = sorted(
                d for d in dirnames if not d.startswith(BACKUP_DIR_NAME)
            )
            for name in sorted(filenames):
                if self._canceled:
                    return
                child = Path(dirpath) / name
                try:
                    if not child.is_file():
                        continue
                    size = child.stat().st_size
                except OSError:
                    continue
                fmt = detect_format(child)
                self.found.emit(child, fmt or "", size)
