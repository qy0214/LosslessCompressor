# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""运行期诊断：把「无声退出」变成可追查的日志。

背景：打包后的 GUI（console=False）没有 stdout/stderr，任何未捕获异常、线程异常
或进程级致命错误（段错误、abort）都不会留下现场。v1.0.2 及以前版本的闪退就是
这样查不到原因的。

这里做三件事，全部失败时静默跳过，绝不影响主流程：
1. 轮转日志文件：Python 未捕获异常（主线程 / 工作线程）；
2. faulthandler：段错误、abort 等致命信号写进 crash.log；
3. 启动时记录版本、Python、平台等环境信息。
"""
from __future__ import annotations

import faulthandler
import logging
import os
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOGGER_NAME = "lossless_compressor"
LOG_DIR_ENV = "LOSSLESS_COMPRESSOR_LOG_DIR"

_configured = False
_crash_stream = None


def log_dir() -> Path:
    """日志目录：默认 %LOCALAPPDATA%/LosslessCompressor/logs。"""
    override = os.getenv(LOG_DIR_ENV)
    if override:
        return Path(override)
    base = os.getenv("LOCALAPPDATA")
    if base:
        return Path(base) / "LosslessCompressor" / "logs"
    return Path.home() / ".lossless_compressor" / "logs"


def logger() -> logging.Logger:
    return logging.getLogger(LOGGER_NAME)


def _open_crash_log(directory: Path) -> None:
    """faulthandler 需要独占的文件对象；轮转日志的 fd 会被换掉，不能共用。"""
    global _crash_stream
    try:
        directory.mkdir(parents=True, exist_ok=True)
        _crash_stream = open(directory / "crash.log", "a", encoding="utf-8", buffering=1)
        faulthandler.enable(file=_crash_stream, all_threads=True)
    except (OSError, ValueError):
        _crash_stream = None


def setup() -> Path | None:
    """初始化日志；重复调用只生效一次。返回日志目录，失败时返回 None。"""
    global _configured
    if _configured:
        return log_dir()
    _configured = True

    directory = log_dir()
    try:
        directory.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            directory / "app.log",
            maxBytes=2 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
    except OSError:
        return None
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)-7s [%(threadName)s] %(name)s: %(message)s")
    )
    root = logging.getLogger(LOGGER_NAME)
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    root.propagate = False

    _open_crash_log(directory)

    def _excepthook(exc_type, exc_value, exc_tb) -> None:
        try:
            root.error(
                "未捕获异常",
                exc_info=(exc_type, exc_value, exc_tb),
            )
        finally:
            # 窗口模式下 stderr 为 None，直接调默认钩子会再抛一次
            if sys.stderr is not None:
                sys.__excepthook__(exc_type, exc_value, exc_tb)

    def _thread_excepthook(args) -> None:
        if args.exc_type is SystemExit:
            return
        try:
            root.exception(
                "工作线程未捕获异常（%s）",
                getattr(args.thread, "name", "?"),
                exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
            )
        finally:
            if sys.stderr is not None:
                threading.__excepthook__(args)

    sys.excepthook = _excepthook
    threading.excepthook = _thread_excepthook

    frozen = getattr(sys, "frozen", False)
    root.info(
        "启动：python=%s frozen=%s platform=%s exe=%s",
        sys.version.split()[0],
        frozen,
        sys.platform,
        sys.executable,
    )
    return directory


def shutdown() -> None:
    """关闭 faulthandler 与日志句柄（主要给测试和进程正常退出用）。"""
    global _crash_stream
    try:
        faulthandler.disable()
    except Exception:
        pass
    if _crash_stream is not None:
        try:
            _crash_stream.close()
        except OSError:
            pass
        _crash_stream = None
    logging.shutdown()
