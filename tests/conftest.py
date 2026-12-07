"""pytest 全局配置。"""
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


@pytest.fixture(autouse=True)
def _isolated_ledger(tmp_path, monkeypatch):
    """每个测试用独立的临时账本：测试图片是确定性的，内容哈希在测试间完全相同，
    共享全局账本会让后面的测试直接命中「已处理」而断言失败。"""
    monkeypatch.setenv("LOSSLESS_COMPRESSOR_LEDGER", str(tmp_path / "ledger.jsonl"))
    monkeypatch.setenv("LOSSLESS_COMPRESSOR_SETTINGS", str(tmp_path / "settings.ini"))
