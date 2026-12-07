# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""命令行批量模式：与 GUI 完全共用 core 流水线与账本，不依赖 Qt。

设计要点：
- 复用 process_file / ProcessedLedger / config_fp / build_markdown_report，
  CLI 与 GUI 的账本天然互通：同配置下 GUI 压过的文件 CLI 直接跳过，反之亦然。
- 并发复用 GUI 的线程数与限流口径（PNG 限流 + 大文件串行），行为一致。
- 进度用单行刷新（\\r），结束时输出汇总；-q/--quiet 只输出汇总。
- 退出码：0 = 全部成功/跳过；1 = 至少一个失败。供计划任务/脚本判断。
- 文件收集：目录递归（跳过 _backup），只收 detect_format 认得的图片。

用法示例（打包 exe 与源码一致）：
    LosslessCompressor.exe --cli D:/photos --mode to-directory ^
        --dst D:/out --target jxl --report D:/out/report.md
"""
from __future__ import annotations

import argparse
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from .detect import detect_format
from .ledger import ProcessedLedger, config_fp, default_ledger_path, sha256_bytes, should_skip
from .output import OutputMode
from .pipeline import process_file, status
from .report import ReportRow, build_markdown_report

_BACKUP_DIR = "_backup"

_MODE_MAP = {
    "overwrite": OutputMode.OVERWRITE,
    "to-directory": OutputMode.TO_DIRECTORY,
    "overwrite-with-backup": OutputMode.OVERWRITE_WITH_BACKUP,
}


def _default_threads() -> int:
    """与 GUI 同口径的默认并发数（不 import ui.worker，避免拉起 Qt）。"""
    import os

    return max(1, min(8, (os.cpu_count() or 4) - 1))


def _default_png_limit() -> int:
    import os

    return max(1, (os.cpu_count() or 4) // 4)


def _collect_files(
    inputs: list[Path],
) -> tuple[list[Path], list[tuple[Path, str]], list[Path]]:
    """收集输入：目录递归，返回 (图片列表, 跳过列表[路径, 原因], 不存在路径列表)。"""
    images: list[Path] = []
    skipped: list[tuple[Path, str]] = []
    missing: list[Path] = []
    seen: set[str] = set()
    for item in inputs:
        if item.is_dir():
            for dirpath, dirnames, filenames in item.walk():
                dirnames[:] = sorted(d for d in dirnames if not d.startswith(_BACKUP_DIR))
                for name in sorted(filenames):
                    p = Path(dirpath) / name
                    if str(p) in seen:
                        continue
                    seen.add(str(p))
                    if detect_format(p):
                        images.append(p)
                    else:
                        skipped.append((p, "非图片"))
        elif item.is_file():
            if str(item) in seen:
                continue
            seen.add(str(item))
            if detect_format(item):
                images.append(item)
            else:
                skipped.append((item, "非图片"))
        else:
            missing.append(item)
    return images, skipped, missing


def _short(name: str, width: int = 42) -> str:
    return name if len(name) <= width else "…" + name[-(width - 1):]


def run_cli(argv: list[str]) -> int:
    """CLI 主流程，返回进程退出码。"""
    parser = argparse.ArgumentParser(
        prog="LosslessCompressor",
        description="无损图片批量压缩/转换（命令行模式，与 GUI 共享账本）",
    )
    parser.add_argument("inputs", nargs="+", help="输入文件或目录（目录递归）")
    parser.add_argument(
        "--mode", choices=sorted(_MODE_MAP), default="to-directory",
        help="输出模式（默认 to-directory）",
    )
    parser.add_argument("--dst", help="输出目录（to-directory 模式必需）")
    parser.add_argument(
        "--target", choices=["png", "webp", "jpeg", "avif", "jxl"],
        help="转换目标格式（缺省=同格式无损优化）",
    )
    parser.add_argument("--level", type=int, choices=range(1, 7), default=2, help="压缩档位 1-6")
    parser.add_argument("--quality", type=int, default=90, help="JPEG 目标质量 1-100")
    parser.add_argument("--threads", type=int, default=_default_threads(), help="并发线程数")
    parser.add_argument("--no-ledger", action="store_true", help="禁用已处理账本（默认启用）")
    parser.add_argument("--report", help="批次 Markdown 报告输出路径")
    parser.add_argument("-q", "--quiet", action="store_true", help="不刷新逐文件进度")
    args = parser.parse_args(argv)

    mode = _MODE_MAP[args.mode]
    if mode is OutputMode.TO_DIRECTORY and not args.dst:
        print("错误：to-directory 模式需要 --dst 指定输出目录", file=sys.stderr)
        return 2
    if args.target and mode is not OutputMode.TO_DIRECTORY:
        # 与 GUI 同规则：跨格式转换不允许覆盖
        print("错误：格式转换只能用 to-directory 模式（不能覆盖原文件）", file=sys.stderr)
        return 2
    dst_dir = Path(args.dst) if args.dst else None

    inputs = [Path(p) for p in args.inputs]
    images, skipped, missing = _collect_files(inputs)
    if missing:
        for p in missing:
            print(f"错误：输入路径不存在: {p}", file=sys.stderr)
        return 2
    if not images and not skipped:
        print("错误：输入路径为空", file=sys.stderr)
        return 2
    if not images:
        print("没有可处理的图片（所有输入都被跳过）")
        return 0

    # 账本：与 GUI 同一路径与指纹口径，跨端互通
    use_ledger = not args.no_ledger
    ledger = ProcessedLedger(default_ledger_path()) if use_ledger else None
    if ledger is not None:
        ledger.load()
    cfg = config_fp(mode, args.level, args.target, args.quality, dst_dir)

    results: dict[Path, object] = {}
    ledger_hits: set[Path] = set()
    png_lock = threading.Semaphore(_default_png_limit())
    # 大文件串行：与 GUI 同口径（内存保护），实现为全批大文件互斥
    large_lock = threading.Lock()
    started_at = time.monotonic()
    done_count = 0
    total = len(images)
    lock = threading.Lock()

    def work(path: Path):
        nonlocal done_count
        content_sha = sha256_bytes(path.read_bytes()) if use_ledger else None
        if use_ledger and content_sha and should_skip(
            ledger, cfg, content_sha, path, mode, dst_dir=dst_dir, target_fmt=args.target
        ):
            with lock:
                ledger_hits.add(path)
                done_count += 1
                _progress(path)
            return None

        fmt = detect_format(path)
        size = path.stat().st_size
        kwargs = {}
        if use_ledger:
            kwargs["want_hashes"] = True
        if fmt == "png" and not args.target:
            with png_lock:
                result = process_file(
                    path, mode, dst_dir=dst_dir, level=args.level,
                    target_fmt=args.target, quality=args.quality, fmt=fmt, **kwargs,
                )
        elif size >= 64 * 1024 * 1024:
            with large_lock:
                result = process_file(
                    path, mode, dst_dir=dst_dir, level=args.level,
                    target_fmt=args.target, quality=args.quality, fmt=fmt, **kwargs,
                )
        else:
            result = process_file(
                path, mode, dst_dir=dst_dir, level=args.level,
                target_fmt=args.target, quality=args.quality, fmt=fmt, **kwargs,
            )
        if use_ledger and content_sha and result.status == status.OK:
            out_sha = getattr(result, "output_sha256", None)
            try:
                ledger.record(cfg, content_sha, out_sha or content_sha, path, result.saved)
            except OSError as exc:
                # 账本写失败不影响已经落盘的产物；只提示，不把成功记为失败。
                with lock:
                    print(
                        f"\n[警告] 账本未写入（文件已成功处理）: {path}: {exc}",
                        file=sys.stderr,
                    )
        with lock:
            results[path] = result
            done_count += 1
            _progress(path)
        return result

    def _progress(current: Path) -> None:
        if args.quiet:
            return
        sys.stdout.write(
            f"\r[{done_count}/{total}] {_short(current.name)}   "
        )
        sys.stdout.flush()

    print(f"待处理 {total} 个文件  模式={args.mode}  档位={args.level}  目标={args.target or '保持原格式'}")
    print(f"账本: {'开' if use_ledger else '关'}  并发: {args.threads}")
    failures = 0
    with ThreadPoolExecutor(max_workers=max(1, args.threads)) as pool:
        futures = {pool.submit(work, p): p for p in images}
        for future in as_completed(futures):
            exc = future.exception()
            if exc is not None:
                p = futures[future]
                with lock:
                    failures += 1
                print(f"\n[异常] {p.name}: {exc}", file=sys.stderr)

    elapsed = time.monotonic() - started_at
    ok = sum(1 for r in results.values() if r.status == status.OK)
    failed = sum(1 for r in results.values() if r.status == status.FAILED)
    failed += failures
    skipped_done = len(ledger_hits)
    total_saved = sum(r.saved for r in results.values())

    print()
    print(f"完成：成功 {ok}  账本跳过 {skipped_done}  失败 {failed}  "
          f"非图片跳过 {len(skipped)}  节省 {total_saved} 字节  耗时 {elapsed:.1f}s")

    if args.report:
        rows = [
            ReportRow(path=str(p), fmt=r.fmt or "", original_size=r.original_size,
                      new_size=r.new_size, saved=r.saved, status=r.status, message=r.message)
            for p, r in results.items()
        ]
        rows += [
            ReportRow(path=str(p), fmt="", original_size=0, new_size=0, saved=0,
                      status="skipped_done", message="账本命中")
            for p in ledger_hits
        ]
        rows += [
            ReportRow(path=str(p), fmt="", original_size=0, new_size=0, saved=0,
                      status="skipped_not_image", message=reason)
            for p, reason in skipped
        ]
        report_path = Path(args.report)
        report_path.write_text(build_markdown_report(rows), encoding="utf-8")
        print(f"报告: {report_path}")

    return 1 if failed else 0
