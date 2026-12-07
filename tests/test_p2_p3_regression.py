"""P2 / P3 缺陷的回归测试。

对应审计报告第六节：账本写失败被误报为处理失败、跨进程同名输出冲突、
``BM`` 文本误判成 BMP、``process_file`` 异常契约、账本 ``len()`` 语义。
每条都应在修复前失败、修复后通过。
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

from lossless_compressor.core.detect import detect_format
from lossless_compressor.core.ledger import ProcessedLedger
from lossless_compressor.core.output import OutputMode, _output_lock
from lossless_compressor.core.pipeline import process_file, status
from tests.fixtures import encode, make_image

ROOT = Path(__file__).resolve().parents[1]
MAIN = str(ROOT / "main.py")


def _run_cli(args: list[str], ledger: Path) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["LOSSLESS_COMPRESSOR_LEDGER"] = str(ledger)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, MAIN, "--cli", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=120,
    )


# --- BUG-5：账本写失败不能把已成功落盘的文件记成失败 ----------------------

def test_cli_ledger_write_failure_does_not_fail_the_file(tmp_path: Path):
    """账本路径不可写时，文件已成功处理，退出码仍应为 0，只给出警告。"""
    src = tmp_path / "in"
    src.mkdir()
    make_image("RGB", (256, 192)).save(src / "a.jpg", "JPEG", quality=94)

    # 把账本路径指成目录：record() 打开文件时抛 OSError。
    ledger_as_dir = tmp_path / "ledger-is-a-dir"
    ledger_as_dir.mkdir()

    r = _run_cli([str(src), "--mode", "overwrite"], ledger_as_dir)

    assert r.returncode == 0, r.stderr
    assert "失败 0" in r.stdout, r.stdout
    assert "账本未写入" in r.stderr, r.stderr


# --- BUG-6：跨进程写同名输出必须串行，不能互相覆盖 ------------------------

def test_output_lock_serializes_across_processes(tmp_path: Path):
    """父进程持锁时，子进程的 _output_lock 必须阻塞到锁释放。"""
    target = tmp_path / "out"
    target.mkdir()
    code = (
        "import sys, time\n"
        "from pathlib import Path\n"
        f"sys.path.insert(0, {str(ROOT / 'src')!r})\n"
        "from lossless_compressor.core.output import _output_lock\n"
        "start = time.monotonic()\n"
        "with _output_lock(Path(sys.argv[1])):\n"
        "    print(time.monotonic() - start, flush=True)\n"
    )
    with _output_lock(target):
        child = subprocess.Popen(
            [sys.executable, "-c", code, str(target)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        time.sleep(0.6)
        # 父进程仍持锁时，子进程必须还没拿到锁。
        assert child.poll() is None, "子进程没有等待锁，跨进程互斥失效"
    out, err = child.communicate(timeout=60)
    assert child.returncode == 0, err
    waited = float(out.strip())
    assert waited >= 0.4, f"子进程只等了 {waited:.2f}s，锁没有跨进程生效"


# --- BUG-7：``BM`` 开头的文本不能被识别成 BMP ----------------------------

def test_text_starting_with_bm_is_not_bmp(tmp_path: Path):
    path = tmp_path / "notes.txt"
    path.write_bytes(b"BMW is a car brand, not a bitmap.\n" + b"x" * 64)
    assert detect_format(path) is None


# --- BUG-8：``process_file`` 对缺失/不可读文件也必须返回 FileResult ------

def test_process_file_missing_path_returns_result_instead_of_raising(tmp_path: Path):
    missing = tmp_path / "gone.png"
    result = process_file(missing, mode=OutputMode.OVERWRITE)

    assert result.status == status.SKIPPED_NOT_IMAGE
    assert result.original_size == 0


def test_process_file_read_error_returns_failed_result(tmp_path: Path, monkeypatch):
    path = tmp_path / "a.png"
    path.write_bytes(encode(make_image("RGB", (8, 8)), "PNG"))

    def boom(self):
        raise PermissionError("locked by another process")

    monkeypatch.setattr(Path, "read_bytes", boom)

    result = process_file(path, mode=OutputMode.OVERWRITE, fmt="png")

    assert result.status == status.FAILED
    assert "读取失败" in result.message


# --- BUG-9：``len(ProcessedLedger)`` 必须按记录数计 -----------------------

def test_ledger_length_counts_records_not_index_keys(tmp_path: Path):
    ledger = ProcessedLedger(tmp_path / "ledger.jsonl")
    ledger.record("cfg", "in-1", "out-1", Path("a.png"), 10)
    ledger.record("cfg", "same", "same", Path("b.png"), 0)

    assert len(ledger) == 2

    reloaded = ProcessedLedger(tmp_path / "ledger.jsonl")
    reloaded.load()
    assert len(reloaded) == 2
