"""CLI 模式端到端测试：真实 subprocess 跑完整流程。

覆盖：压缩与产物、账本第二轮跳过、非图片跳过、--report 导出、
退出码语义（0=成功 1=失败 2=参数错误）、--target 转换路径。
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
PY = str(ROOT / ".venv" / "Scripts" / "python.exe")
MAIN = str(ROOT / "main.py")


def _make_jpeg(path: Path, size: tuple[int, int] = (256, 192), seed: int = 0) -> None:
    img = Image.new("RGB", size)
    px = img.load()
    for y in range(size[1]):
        for x in range(size[0]):
            px[x, y] = ((x * 7 + seed) % 256, (y * 5 + seed * 3) % 256, (x + y + seed) % 256)
    img.save(path, "JPEG", quality=94)


def _run_cli(args: list[str], ledger: Path, cwd: Path | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["LOSSLESS_COMPRESSOR_LEDGER"] = str(ledger)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, MAIN, "--cli", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        cwd=str(cwd or ROOT),
        timeout=300,
    )


def test_cli_compress_then_ledger_skip(tmp_path: Path):
    """第一轮压缩产出文件；第二轮同参数全部账本跳过，退出码 0。"""
    src = tmp_path / "photos"
    src.mkdir()
    for i in range(3):
        _make_jpeg(src / f"p{i}.jpg", seed=i)
    dst = tmp_path / "out"
    ledger = tmp_path / "ledger.jsonl"

    r1 = _run_cli(
        [str(src), "--mode", "to-directory", "--dst", str(dst), "--threads", "2"],
        ledger,
    )
    assert r1.returncode == 0, r1.stderr
    produced = list(dst.rglob("*.jpg"))
    assert len(produced) == 3
    assert "成功 3" in r1.stdout

    r2 = _run_cli(
        [str(src), "--mode", "to-directory", "--dst", str(dst), "--threads", "2"],
        ledger,
    )
    assert r2.returncode == 0, r2.stderr
    assert "账本跳过 3" in r2.stdout, r2.stdout
    # 第二轮不产生重复产物
    assert len(list(dst.rglob("*.jpg"))) == 3


def test_cli_skips_non_images_and_reports(tmp_path: Path):
    """非图片被跳过并进报告；--report 产出含汇总与明细的 Markdown。"""
    src = tmp_path / "mix"
    src.mkdir()
    _make_jpeg(src / "a.jpg")
    (src / "notes.txt").write_bytes(b"plain text")
    report = tmp_path / "report.md"

    r = _run_cli(
        [str(src), "--mode", "to-directory", "--dst", str(tmp_path / "o"), "--report", str(report)],
        tmp_path / "ledger.jsonl",
    )
    assert r.returncode == 0, r.stderr
    assert "非图片跳过 1" in r.stdout
    text = report.read_text(encoding="utf-8")
    assert "# 无损压缩批次报告" in text
    assert "notes.txt" in text
    assert "a.jpg" in text


def test_cli_returns_1_when_a_file_fails(tmp_path: Path):
    """至少一个文件失败时退出码必须是 1（供计划任务判断），不能默默返回 0。"""
    src = tmp_path / "in"
    src.mkdir()
    # PNG 魔数正确但内容损坏：会被识别为 png，再在解码阶段失败。
    (src / "broken.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 40)
    ledger = tmp_path / "ledger.jsonl"

    r = _run_cli([str(src), "--mode", "overwrite"], ledger)

    assert r.returncode == 1, r.stderr
    assert "失败" in r.stdout


def test_cli_exit_code_semantics(tmp_path: Path):
    """参数错误 -> 2；全部非图片 -> 0。"""
    # 缺 --dst
    r = _run_cli([str(tmp_path), "--mode", "to-directory"], tmp_path / "l.jsonl")
    assert r.returncode == 2
    # 输入不存在
    r = _run_cli([str(tmp_path / "nope"), "--mode", "to-directory", "--dst", str(tmp_path / "o")], tmp_path / "l.jsonl")
    assert r.returncode == 2
    # 只有一个非图片文件
    only_txt = tmp_path / "onlytxt"
    only_txt.mkdir()
    (only_txt / "x.txt").write_bytes(b"hi")
    r = _run_cli([str(only_txt), "--mode", "to-directory", "--dst", str(tmp_path / "o")], tmp_path / "l.jsonl")
    assert r.returncode == 0
    assert "没有可处理的图片" in r.stdout


def test_cli_target_conversion_jxl(tmp_path: Path):
    """--target jxl：产物为 .jxl 且魔数可识别。"""
    src = tmp_path / "s"
    src.mkdir()
    _make_jpeg(src / "conv.jpg")
    dst = tmp_path / "d"

    r = _run_cli(
        [str(src), "--mode", "to-directory", "--dst", str(dst), "--target", "jxl"],
        tmp_path / "ledger.jsonl",
    )
    assert r.returncode == 0, r.stderr
    jxls = list(dst.rglob("*.jxl"))
    assert len(jxls) == 1
    assert jxls[0].read_bytes()[:2] == b"\xff\x0a" or jxls[0].read_bytes()[:12].startswith(b"\x00\x00\x00\x0cJXL ")


def test_cli_overwrite_mode_ledger_roundtrip(tmp_path: Path):
    """覆盖模式：处理后原文件形态入账（out==in），第二轮跳过。"""
    src = tmp_path / "w"
    src.mkdir()
    _make_jpeg(src / "w.jpg")
    ledger = tmp_path / "ledger.jsonl"

    r1 = _run_cli([str(src), "--mode", "overwrite", "--threads", "1"], ledger)
    assert r1.returncode == 0, r1.stderr

    r2 = _run_cli([str(src), "--mode", "overwrite", "--threads", "1"], ledger)
    assert r2.returncode == 0, r2.stderr
    # 已优化文件再优化是「无压缩空间」，账本记 in==out，第二轮命中跳过
    assert "账本跳过 1" in r2.stdout, r2.stdout
