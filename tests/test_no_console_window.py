"""外部引擎必须静默运行：Windows 上不得弹出控制台窗口。

jpegtran / gifsicle / avifenc 都是控制台程序。用普通 subprocess 启动时，
Windows 会为每个子进程新建控制台窗口，批量处理就会不停闪黑框。
这里断言所有引擎调用都走 run_hidden（带 CREATE_NO_WINDOW）。
"""
import inspect
import subprocess
from pathlib import Path

import pytest

from lossless_compressor.core import paths


def test_run_hidden_uses_create_no_window_on_windows():
    """run_hidden 在 Windows 上必须带 CREATE_NO_WINDOW 标志。"""
    import os

    if os.name != "nt":
        pytest.skip("仅 Windows 适用")

    assert paths.CREATE_NO_WINDOW != 0
    assert paths.CREATE_NO_WINDOW == subprocess.CREATE_NO_WINDOW


def test_run_hidden_returns_completed_process():
    """run_hidden 仍然正常返回 CompletedProcess 与退出码。"""
    import sys

    result = paths.run_hidden([sys.executable, "-c", "print(1)"], timeout=30)

    assert result.returncode == 0
    assert b"1" in result.stdout


def test_run_hidden_swallows_output_and_times_out():
    """输出被捕获（不污染控制台），超时按 TimeoutExpired 抛出。"""
    import sys

    with pytest.raises(subprocess.TimeoutExpired):
        paths.run_hidden([sys.executable, "-c", "import time; time.sleep(30)"], timeout=1)


@pytest.mark.parametrize(
    "module",
    [
        "lossless_compressor.engines.jpeg",
        "lossless_compressor.engines.gif",
        "lossless_compressor.engines.avif",
        "lossless_compressor.core.convert",
    ],
)
def test_no_bare_subprocess_run_in_engines(module: str):
    """引擎里不得再有裸 subprocess.run，必须统一走 run_hidden。"""
    import importlib

    mod = importlib.import_module(module)
    source = Path(inspect.getfile(mod)).read_text(encoding="utf-8")

    # 允许 except subprocess.TimeoutExpired 这类引用，但不允许直接调用 subprocess.run
    assert "subprocess.run(" not in source, f"{module} 仍在直接调用 subprocess.run"
    assert "run_hidden" in source, f"{module} 没有使用 run_hidden"


def test_paths_module_exposes_run_hidden():
    assert callable(paths.run_hidden)