# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""路径解析：定位 vendor 目录，兼容源码运行、pip 安装与 PyInstaller 打包。"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def vendor_dir() -> Path:
    """返回 vendor/engines 目录。"""
    # PyInstaller 打包后资源解压在 _MEIPASS 下
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
        return base / "vendor" / "engines"

    # 从本文件向上查找含 vendor 目录的祖先
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "vendor" / "engines"
        if candidate.is_dir():
            return candidate

    # 回退：按源码布局 src/lossless_compressor/core/paths.py 推导项目根
    return here.parents[3] / "vendor" / "engines"


def find_tool(name: str) -> str | None:
    """在 vendor 目录与 PATH 中查找可执行文件。"""
    import shutil

    vendor = vendor_dir()
    for candidate in (name, name + ".exe"):
        path = vendor / candidate
        if path.is_file():
            return str(path)
    for candidate in (name, name + ".exe"):
        found = shutil.which(candidate)
        if found:
            return found
    return None

# ---------------------------------------------------------------------------
# 无窗口执行外部引擎
# ---------------------------------------------------------------------------

# Windows 上 jpegtran / gifsicle / avifenc 都是控制台程序。
# 用普通 subprocess 启动它们时，Windows 会为每个子进程新建一个控制台窗口，
# 批量处理时就会不停闪黑框（任务栏还会堆积一堆窗口）。
#
# CREATE_NO_WINDOW 让子进程不分配控制台窗口，直接静默运行。
# 该标志只在 Windows 上存在，其它平台必须传 0。
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def run_hidden(cmd, timeout: int = 120) -> subprocess.CompletedProcess:
    """静默运行外部引擎，不弹控制台窗口。

    返回 CompletedProcess；调用方仍需自行检查「输出文件存在且非空」
    （这些工具失败时可能仍返回退出码 0）。
    """
    kwargs: dict = {
        "capture_output": True,
        "timeout": timeout,
        "check": False,
    }
    if os.name == "nt":
        kwargs["creationflags"] = CREATE_NO_WINDOW
    return subprocess.run(cmd, **kwargs)
