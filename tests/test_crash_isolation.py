# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""闪退回归：损坏/截断 JPEG 绝不能把整个进程带走。

历史缺陷：mozjpeg 的 C 扩展遇到截断 JPEG 会直接 exit()，Python 层拦不住，
整个程序瞬间消失。修复后 mozjpeg 在独立子进程里运行，子进程死掉只影响本次
优化（回退 jpegtran 或原样保留），主进程必须继续正常工作。
"""
from __future__ import annotations

import os
import time

import pytest

from lossless_compressor.core.errors import LosslessCompressorError
from lossless_compressor.engines import mozjpeg_pool
from lossless_compressor.engines.jpeg import optimize_jpeg
from tests.fixtures import encode, make_image


def _valid_jpeg(quality: int = 90) -> bytes:
    return encode(make_image("RGB", (64, 64), variant=3), "JPEG", quality=quality)


def _truncated_jpeg() -> bytes:
    """截掉尾部一半：libjpeg 会报 Premature end of JPEG file。"""
    data = _valid_jpeg()
    return data[: len(data) // 2]


def test_truncated_jpeg_does_not_kill_optimizer():
    """处理截断 JPEG 后进程仍存活，后续正常图片照样能优化。"""
    pytest.importorskip("mozjpeg_lossless_optimization", reason="mozjpeg 未安装")
    pool = mozjpeg_pool.MozjpegPool(size=1)
    try:
        bad = _truncated_jpeg()
        # 子进程可能直接退出（返回 None），也可能返回普通错误；都允许。
        result = pool.optimize(bad)
        assert result is None or isinstance(result, bytes)

        good = _valid_jpeg(quality=85)
        optimized = pool.optimize(good)
        assert optimized is not None, "截断文件之后子进程没有恢复"
        assert len(optimized) < len(good)
    finally:
        pool.shutdown()


def test_optimize_jpeg_never_raises_system_exit_on_truncated_input():
    bad = _truncated_jpeg()
    try:
        out = optimize_jpeg(bad)
    except LosslessCompressorError:
        # 无法解码就无法承诺无损：报错是正确结果（流水线会保留原文件）。
        return
    # 若两路候选都不可用，按契约返回原字节。
    assert out == bad


def test_mozjpeg_disabled_by_env(monkeypatch):
    """允许用环境变量彻底关掉 mozjpeg（打包环境排障兜底）。"""
    monkeypatch.setenv("LOSSLESS_COMPRESSOR_MOZJPEG", "0")
    assert mozjpeg_pool.optimize(_valid_jpeg()) is None


def test_cleanup_stale_locks_skips_recent_and_locked(tmp_path, monkeypatch):
    from lossless_compressor.core import output

    monkeypatch.setattr(output.tempfile, "gettempdir", lambda: str(tmp_path))
    stale = tmp_path / "lossless-compressor-aaaaaaaaaaaaaaaa.lock"
    stale.write_bytes(b"\x00")
    old = time.time() - 30 * 24 * 3600
    os.utime(stale, (old, old))

    fresh = tmp_path / "lossless-compressor-bbbbbbbbbbbbbbbb.lock"
    fresh.write_bytes(b"\x00")

    assert output.cleanup_stale_locks() == 1
    assert not stale.exists()
    assert fresh.exists()


def test_output_lock_refreshes_mtime(tmp_path, monkeypatch):
    """锁文件 mtime 反映「最后使用时间」，避免清理逻辑误删常用锁。"""
    from lossless_compressor.core import output

    monkeypatch.setattr(output.tempfile, "gettempdir", lambda: str(tmp_path))
    target = tmp_path / "out"
    target.mkdir()
    lock_path = output._lock_path_for(target)
    old = time.time() - 30 * 24 * 3600
    with output._output_lock(target):
        pass
    fresh = lock_path.stat().st_mtime
    assert fresh > old

    # 故意回拨 mtime 后再取锁，应被刷新到当前时间附近
    os.utime(lock_path, (old, old))
    with output._output_lock(target):
        pass
    assert time.time() - lock_path.stat().st_mtime < 60
