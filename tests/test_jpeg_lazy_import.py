"""mozjpeg 是可选依赖：它缺席时 JPEG 无损优化仍必须能靠 jpegtran 主路径成功。

背景：mozjpeg-lossless-optimization 依赖 cffi，而 PyInstaller 没有内置 hook-cffi，
打包时若漏掉 _cffi_backend，模块级 import 会让整个程序在 import 期就崩掉。
所以 engines/jpeg.py 必须在函数内惰性导入 mozjpeg。
"""
from __future__ import annotations

import importlib
import sys

import pytest

from lossless_compressor.core.verify import verify_lossless
from lossless_compressor.engines import jpeg as jpeg_engine
from lossless_compressor.engines.jpeg import find_jpegtran, optimize_jpeg
from tests.fixtures import encode, make_image


def _jpeg_bytes() -> bytes:
    """构造一张确定性的 JPEG。"""
    return encode(make_image("RGB", (128, 128)), "JPEG", quality=90)


def test_jpeg_module_does_not_import_mozjpeg_at_import_time(monkeypatch):
    """模块顶层不得依赖 mozjpeg：让它不可用后重新加载模块仍必须成功。"""
    # sys.modules[name] = None 会让随后的 `import name` 抛 ImportError
    monkeypatch.setitem(sys.modules, "mozjpeg_lossless_optimization", None)
    importlib.reload(jpeg_engine)
    assert hasattr(jpeg_engine, "optimize_jpeg")


def test_jpeg_optimize_still_works_without_mozjpeg(monkeypatch):
    """mozjpeg 缺席时 JPEG 优化仍必须成功，且结果像素级无损。"""
    if find_jpegtran() is None:
        pytest.skip("本机没有 jpegtran，无法验证主路径")

    # mozjpeg 现在在隔离子进程里运行，父进程的 sys.modules 影响不到它；
    # 用正式开关禁用，才能真的验证 jpegtran 主路径。
    monkeypatch.setenv("LOSSLESS_COMPRESSOR_MOZJPEG", "0")

    data = _jpeg_bytes()
    out = optimize_jpeg(data, level=4)

    assert out, "mozjpeg 缺席时 JPEG 优化没有产出任何结果"
    # 必须**确实变小**：jpeg.py 在「候选不比原文件小」时会原样返回原文件，
    # 只断言 out 非空无法证明 jpegtran 真的产出了压缩结果。
    assert out != data, "mozjpeg 缺席时 JPEG 优化没有产出压缩收益（输出与原图一致）"
    assert len(out) < len(data), f"输出没有变小：{len(out)} >= {len(data)}"
    check = verify_lossless(data, out, fmt="jpeg")
    assert check.identical, check.reason