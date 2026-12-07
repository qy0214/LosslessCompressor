"""批次报告生成器测试。"""
from __future__ import annotations

from datetime import datetime

from lossless_compressor.core.report import ReportRow, build_markdown_report, human_size


def _row(path="a.jpg", fmt="jpeg", orig=1000, new=800, saved=200, status="ok", msg=""):
    return ReportRow(path=path, fmt=fmt, original_size=orig, new_size=new,
                     saved=saved, status=status, message=msg)


def test_summary_numbers_count_all_rows():
    """汇总必须从 rows 现算：成功/跳过/失败计数与字节总计。"""
    rows = [
        _row(orig=1000, new=800, saved=200, status="ok"),
        _row(path="b.jpg", orig=2000, new=2000, saved=0, status="skipped_done"),
        _row(path="c.jpg", orig=500, new=500, saved=0, status="failed", msg="boom"),
        _row(path="d.txt", orig=10, new=10, saved=0, status="skipped_not_image"),
    ]
    report = build_markdown_report(rows, started=datetime(2026, 12, 7, 12, 0, 0))

    assert "| 文件总数 | 4 |" in report
    assert "| 成功 | 1 |" in report
    assert "| 失败 | 1 |" in report
    assert "| 跳过（含非图片/账本命中） | 2 |" in report
    # 总节省 = (1000-800) + 0 + 0 + 0；总原始 = 3510 → 5.70%
    assert "| 总节省 | 200 B（200 字节，5.70%） |" in report
    # 批次时间含日期与耗时
    assert "2026-12-07 12:00:00" in report


def test_failed_row_marked_with_reason():
    """失败行要有 ❌ 标记且原因加粗，方便「只重跑失败行」时一眼定位。"""
    rows = [_row(path="bad.jpg", status="failed", msg="解码失败")]
    report = build_markdown_report(rows)
    assert "❌ 失败" in report
    assert "**解码失败**" in report
    assert "bad.jpg" in report


def test_message_pipes_escaped():
    """message 里的 `|` 会破坏 Markdown 表格，必须转义。"""
    rows = [_row(status="failed", msg="a | b")]
    report = build_markdown_report(rows)
    assert "a \\| b" in report


def test_empty_rows_still_valid_report():
    """空批次也要返回合法结构（汇总 0，无明细行）。"""
    report = build_markdown_report([])
    assert "| 文件总数 | 0 |" in report
    assert "| 总节省 | 0 B（0 字节，0.00%） |" in report


def test_negative_saved_keeps_sign():
    """产物变大时节省为负，human_size 必须带负号。"""
    assert human_size(-150).startswith("-")


def test_every_row_present_in_details():
    """所有行都要出现在明细表里，一行不落。"""
    rows = [
        _row(path=f"f{i}.jpg", status="ok" if i % 2 else "failed")
        for i in range(5)
    ]
    report = build_markdown_report(rows)
    for i in range(5):
        assert f"f{i}.jpg" in report
