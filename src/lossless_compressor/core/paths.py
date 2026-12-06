"""路径解析：定位 vendor 目录，兼容源码运行、pip 安装与 PyInstaller 打包。"""
from __future__ import annotations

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