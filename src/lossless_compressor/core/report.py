# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""批次报告导出：把一次批次的逐文件结果与汇总生成为 Markdown。

纯函数、不依赖 Qt：主窗口把表格行转成 ReportRow 后调用，
单测可以直接构造数据验证结构与数字。

口径：
- 所有行都进明细表（成功/跳过/不支持/失败），失败行加 ❌ 标记并附原因，
  「只重跑失败行」的依据就是这份清单；
- 汇总从 rows 现算，不信任外部传入的计数；
- 字节数同时给出人类可读与原始字节数，方便表格软件再加工。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


# 状态 -> 明细表里的展示文本
_STATUS_TEXT = {
    "ok": "✅ 成功",
    "skipped_done": "⏭️ 已跳过（账本命中）",
    "skipped_not_image": "⏭️ 非图片",
    "unsupported": "⚠️ 不支持",
    "failed": "❌ 失败",
}


def human_size(num: int) -> str:
    """把字节数格式化成人类可读字符串。

    结果变大时 saved 为负数，必须保留负号，否则报告会显示「节省 -1.2 MB」
    却看起来像正数。
    """
    step = 1024.0
    sign = "-" if num < 0 else ""
    value = float(abs(num))
    for unit in ("B", "KB", "MB", "GB"):
        if value < step or unit == "GB":
            body = f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
            return sign + body
        value /= step
    return f"{sign}{value:.1f} GB"



@dataclass
class ReportRow:
    """报告的一行。字段与 ui.table.ItemRow / pipeline.FileResult 对齐。"""

    path: str
    fmt: str
    original_size: int
    new_size: int
    saved: int
    status: str
    message: str


def build_markdown_report(
    rows: list[ReportRow],
    title: str = "无损压缩批次报告",
    started: datetime | None = None,
    finished: datetime | None = None,
) -> str:
    """把批次行数据生成为 Markdown 报告。rows 为空时也返回合法结构。"""
    started = started or datetime.now()
    finished = finished or datetime.now()

    total = len(rows)
    by_status: dict[str, int] = {}
    total_original = 0
    total_new = 0
    for row in rows:
        by_status[row.status] = by_status.get(row.status, 0) + 1
        total_original += row.original_size
        total_new += row.new_size
    total_saved = total_original - total_new
    pct = (total_saved / total_original * 100) if total_original else 0.0

    lines: list[str] = []
    lines.append(f"# {title}")
    lines.append("")
    lines.append(
        f"- 批次时间: {started:%Y-%m-%d %H:%M:%S} ~ {finished:%H:%M:%S}"
        f"（{(finished - started).total_seconds():.1f} 秒）"
    )
    lines.append("")

    lines.append("## 汇总")
    lines.append("")
    lines.append("| 指标 | 数值 |")
    lines.append("|---|---|")
    lines.append(f"| 文件总数 | {total} |")
    ok_count = by_status.get("ok", 0)
    failed_count = by_status.get("failed", 0)
    lines.append(f"| 成功 | {ok_count} |")
    skipped_total = sum(
        n for s, n in by_status.items() if s.startswith("skipped")
    )
    lines.append(f"| 跳过（含非图片/账本命中） | {skipped_total} |")
    lines.append(f"| 不支持 | {by_status.get('unsupported', 0)} |")
    lines.append(f"| 失败 | {failed_count} |")
    lines.append(f"| 原始总计 | {human_size(total_original)}（{total_original} 字节） |")
    lines.append(f"| 结果总计 | {human_size(total_new)}（{total_new} 字节） |")
    lines.append(
        f"| 总节省 | {human_size(total_saved)}（{total_saved} 字节，{pct:.2f}%） |"
    )
    lines.append("")

    lines.append("## 逐文件明细")
    lines.append("")
    lines.append(
        "| 文件 | 格式 | 原始 | 结果 | 节省 | 节省率 | 状态 | 备注 |"
    )
    lines.append("|---|---|---:|---:|---:|---:|:---:|---|")
    for row in rows:
        status_text = _STATUS_TEXT.get(row.status, row.status or "—")
        row_pct = (
            row.saved / row.original_size * 100 if row.original_size else 0.0
        )
        note = row.message.replace("|", "\\|").replace("\n", " ")
        if row.status == "failed" and note:
            note = f"**{note}**"
        lines.append(
            f"| {row.path} | {row.fmt or '—'} | {row.original_size} |"
            f" {row.new_size} | {row.saved} | {row_pct:.2f}% |"
            f" {status_text} | {note} |"
        )
    lines.append("")
    return "\n".join(lines)
