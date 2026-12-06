"""P2 优化项的回归测试。

覆盖：格式探测透传（不重复读文件头）、超大文件内存限流、
requirements 拆分、human_size 负数、avif 模块分层、gif 的 io 导入。
"""
from pathlib import Path

from lossless_compressor.ui.table import human_size


# --- P2：格式探测不应重复读文件头 --------------------------------------

def test_process_file_accepts_pre_detected_format(tmp_path: Path, monkeypatch):
    """调用方已探测到格式时，process_file 不应再读一次文件头。"""
    from lossless_compressor.core import pipeline
    from tests.fixtures import encode, make_image

    src = tmp_path / "a.png"
    src.write_bytes(encode(make_image("RGBA", (64, 64)), "PNG", compress_level=0))

    calls = []
    original = pipeline.detect_format

    def counting_detect(path):
        calls.append(path)
        return original(path)

    monkeypatch.setattr(pipeline, "detect_format", counting_detect)

    result = pipeline.process_file(src, OutputModeOverwrite(), fmt="png")

    assert result.status == "ok"
    assert calls == [], "传入 fmt 时不应再调用 detect_format"


def test_process_file_without_fmt_still_detects(tmp_path: Path):
    """不传 fmt 时仍然自己探测，行为不变。"""
    from lossless_compressor.core import pipeline
    from tests.fixtures import encode, make_image

    src = tmp_path / "a.png"
    src.write_bytes(encode(make_image("RGB", (32, 32)), "PNG"))

    result = pipeline.process_file(src, OutputModeOverwrite())

    assert result.fmt == "png"


def OutputModeOverwrite():
    from lossless_compressor.core.output import OutputMode

    return OutputMode.OVERWRITE


# --- P2：超大文件必须单独限流 ------------------------------------------

def test_large_file_threshold_and_semaphore():
    from lossless_compressor.ui import worker

    assert worker.LARGE_FILE_BYTES > 0
    # 大文件必须串行处理，否则内存峰值会线性叠加
    assert worker.large_file_semaphore() == 1


def test_worker_threads_still_bounded():
    from lossless_compressor.ui import worker

    assert worker.worker_threads() >= 1
    assert worker.png_semaphore() >= 1


# --- P2：human_size 必须正确处理负数 ------------------------------------

def test_human_size_keeps_negative_sign():
    assert human_size(-1234567).startswith("-")
    assert human_size(0) == "0 B"
    assert human_size(1024) == "1.0 KB"


# --- P2：avif 引擎不应跨层引用 core.convert 的私有函数 ------------------

def test_avif_engine_uses_public_isobmff_module():
    """位深解析走 core.isobmff 公共模块，不再 import 私有 _isobmff_bit_depth。"""
    from lossless_compressor.engines import avif

    assert hasattr(avif, "isobmff_bit_depth")
    source = Path(avif.__file__).read_text(encoding="utf-8")
    assert "_isobmff_bit_depth" not in source


# --- P2：gif 引擎应使用常规 import io -----------------------------------

def test_gif_engine_uses_normal_io_import():
    from lossless_compressor.engines import gif

    source = Path(gif.__file__).read_text(encoding="utf-8")
    assert "__import__" not in source


# --- P2：requirements 必须拆分运行时与开发依赖 --------------------------

def test_requirements_split_runtime_and_dev():
    root = Path(__file__).resolve().parents[1]

    runtime = (root / "requirements.txt").read_text(encoding="utf-8")
    dev = (root / "requirements-dev.txt").read_text(encoding="utf-8")

    # 运行依赖里不能有构建/测试工具
    assert "pyinstaller" not in runtime.lower()
    assert "pytest" not in runtime.lower()

    # 开发依赖文件必须存在并覆盖构建/测试工具
    assert "pyinstaller" in dev.lower()
    assert "pytest" in dev.lower()

    # 运行依赖不能缺失任何一个真实运行时依赖
    for name in ("PySide6", "Pillow", "pyoxipng", "mozjpeg", "pillow-heif"):
        assert name in runtime
