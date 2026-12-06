# -*- coding: utf-8 -*-
r"""PyInstaller 打包入口。

为什么不用 src/lossless_compressor/app.py：
app.py 用的是相对导入（from .ui.main_window import MainWindow）。
PyInstaller 以 __main__ 运行脚本时 __package__ 为空，相对导入会直接失败。
本脚本改用绝对导入，模块仍由同一个包 lossless_compressor 提供。

源码运行方式（不打包时）：
    .\.venv\Scripts\python.exe main.py
"""
from __future__ import annotations

import sys
from pathlib import Path

# 未安装成包时也能从仓库根直接跑本脚本。
_SRC = Path(__file__).resolve().parent / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from PySide6.QtWidgets import QApplication

from lossless_compressor.ui.main_window import MainWindow


def main() -> int:
    """启动 GUI，返回进程退出码。"""
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    app.setApplicationName("无损图片压缩大师")
    window = MainWindow()
    window.show()
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
