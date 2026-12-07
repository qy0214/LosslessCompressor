# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""已处理账本：记录「某配置下某内容的文件已成功处理」，支持断点续跑与重跑跳过。

设计要点：
- 键是 (配置指纹, 内容 SHA-256)，命中即认为「该文件在该配置下已处理完成」。
  用内容哈希而不是路径做主键：文件移动/重命名/重复内容都能正确命中，
  文件内容变化（重新导出、编辑）则自动失效重新处理。
- 配置指纹包含输出模式、档位、目标格式、JPEG 质量与输出目录（输出到目录时）：
  换任何一个参数都属于新配置，账本不会误跳过（更深的档位仍会重新尝试）。
- 存储为 JSONL 追加写：每完成一个文件就落一行，进程崩溃最多丢最后一行，
  长批次随时可停，重启加载后继续。坏行（崩溃残留的半行）直接跳过，
  不会废掉整个账本。
- 覆盖类模式下，处理会改写原文件：账本同时记录处理前与处理后的内容哈希，
  两者都能命中——重跑时文件已是「处理后的形态」，同样可以跳过。

性能口径：SHA-256 在 NVMe 上约 5-20ms/张（2-5MB），远低于一次无效的
mozjpeg 回退重压（秒级）；几十万张分摊到 8 个工作线程约几十秒。
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from dataclasses import dataclass
from pathlib import Path

from .output import OutputMode, plan_output

_READ_CHUNK = 1024 * 1024


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path, chunk: int = _READ_CHUNK) -> str:
    """流式计算文件 SHA-256，不把整个文件读进内存。"""
    digest = hashlib.sha256()
    with Path(path).open("rb") as fh:
        while True:
            block = fh.read(chunk)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def default_ledger_path() -> Path:
    """账本默认放在 %LOCALAPPDATA%/LosslessCompressor/ 下（机器级复用）。

    可用环境变量 LOSSLESS_COMPRESSOR_LEDGER 重定向：测试隔离、
    便携部署（账本跟着程序目录走）都用得上。
    """
    override = os.getenv("LOSSLESS_COMPRESSOR_LEDGER")
    if override:
        return Path(override)
    base = os.getenv("LOCALAPPDATA")
    root = Path(base) if base else Path.home() / "AppData" / "Local"
    return root / "LosslessCompressor" / "processed_ledger.jsonl"


def config_fp(mode: OutputMode, level: int, target_fmt: str | None, quality: int, dst_dir=None) -> str:
    """配置指纹：任何一个会影响产出的参数变化都必须产生不同的指纹。"""
    parts = [
        mode.value,
        str(int(level)),
        (target_fmt or "").strip().lower(),
        str(int(quality)),
    ]
    if mode is OutputMode.TO_DIRECTORY and dst_dir is not None:
        # Windows 路径大小写与分隔符不敏感，统一归一化后再比较
        parts.append(str(Path(dst_dir).resolve()).replace("\\", "/").lower())
    return "|".join(parts)


@dataclass(frozen=True)
class LedgerEntry:
    input_sha: str
    output_sha: str
    path: str
    saved: int


class ProcessedLedger:
    """进程内共享的账本。record 会被多个工作线程并发调用，全部走锁。"""

    def __init__(self, path=None) -> None:
        self.path = Path(path) if path else default_ledger_path()
        self._lock = threading.Lock()
        self._index: dict[tuple[str, str], LedgerEntry] = {}
        # 索引里一条记录会占两个键（输入/输出哈希），len() 必须按记录数计。
        self._records = 0
        self._fh = None
        self._loaded = False

    # -- 加载 -------------------------------------------------------------
    def load(self) -> None:
        """流式加载 JSONL。幂等：重复调用只加载一次。"""
        with self._lock:
            if self._loaded:
                return
            try:
                with self.path.open("r", encoding="utf-8") as fh:
                    for line in fh:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            obj = json.loads(line)
                            entry = LedgerEntry(
                                input_sha=str(obj["in"]),
                                output_sha=str(obj["out"]),
                                path=str(obj.get("p", "")),
                                saved=int(obj.get("saved", 0)),
                            )
                        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
                            continue
                        cfg = str(obj.get("cfg", ""))
                        self._index.setdefault((cfg, entry.input_sha), entry)
                        self._index.setdefault((cfg, entry.output_sha), entry)
                        self._records += 1
            except FileNotFoundError:
                pass
            except OSError:
                pass
            self._loaded = True

    # -- 查询 -------------------------------------------------------------
    def lookup(self, cfg: str, content_sha: str) -> LedgerEntry | None:
        """查 (配置, 内容哈希) 是否已记录。load() 之后才有效。"""
        with self._lock:
            return self._index.get((cfg, content_sha))

    def __len__(self) -> int:
        with self._lock:
            return self._records

    # -- 记录 -------------------------------------------------------------
    def record(self, cfg: str, input_sha: str, output_sha: str, path, saved: int) -> None:
        """追加一行并 flush 到 OS。进程崩溃最多丢这一行。"""
        entry = LedgerEntry(
            input_sha=input_sha, output_sha=output_sha, path=str(path), saved=int(saved)
        )
        line = json.dumps(
            {
                "cfg": cfg,
                "in": input_sha,
                "out": output_sha,
                "p": str(path),
                "saved": int(saved),
            },
            ensure_ascii=False,
        )
        with self._lock:
            self._index.setdefault((cfg, input_sha), entry)
            self._index.setdefault((cfg, output_sha), entry)
            self._records += 1
            if self._fh is None:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self._fh = self.path.open("a", encoding="utf-8")
            self._fh.write(line + "\n")
            self._fh.flush()

    def flush(self) -> None:
        """批次结束时 fsync，把数据真正落到磁盘。"""
        with self._lock:
            if self._fh is not None:
                try:
                    self._fh.flush()
                    os.fsync(self._fh.fileno())
                except OSError:
                    pass

    def close(self) -> None:
        with self._lock:
            if self._fh is not None:
                try:
                    self._fh.close()
                finally:
                    self._fh = None

    def clear(self) -> None:
        """清空账本（删除文件并重置内存索引）。"""
        with self._lock:
            self._index.clear()
            self._records = 0
            if self._fh is not None:
                self._fh.close()
                self._fh = None
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass


def should_skip(
    ledger: ProcessedLedger,
    cfg: str,
    content_sha: str,
    path,
    mode: OutputMode,
    dst_dir=None,
    root=None,
    target_fmt: str | None = None,
) -> bool:
    """判断是否可以跳过该文件。

    覆盖类模式：当前内容等于账本里的「处理后哈希」（或未变化的输入哈希）
    => 已处理过且未被改动，跳过。

    输出到目录模式：还必须验证目标产物确实存在且内容等于产物哈希——
    内容命中但目标缺失（换了新目录、产物被删）时不能跳过，否则会漏产文件。
    """
    entry = ledger.lookup(cfg, content_sha)
    if entry is None:
        return False

    if mode is OutputMode.TO_DIRECTORY:
        if entry.output_sha == entry.input_sha:
            # 「无压缩空间」：产物就是原文件本身，目标目录不会有产物，
            # 当前内容未变即可跳过
            return content_sha == entry.input_sha
        try:
            target = plan_output(
                path, dst_dir, mode, backup_dir=None, root=root, target_fmt=target_fmt
            )
        except Exception:
            return False
        if not target.is_file():
            return False
        try:
            return sha256_file(target) == entry.output_sha
        except OSError:
            return False

    # 覆盖类模式：当前内容已经是处理后的形态（或产出与输入相同的未变化形态）
    return content_sha == entry.output_sha or content_sha == entry.input_sha
