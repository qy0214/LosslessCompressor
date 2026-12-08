# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""mozjpeg 子进程池：隔离 libjpeg 的 exit()，并保持并行吞吐。

设计要点：
- 每个工作线程最多配对一个子进程；子进程按需创建（第一次真正要优化 JPEG 时才
  启动），空闲时复用，避免每个文件都付一次进程启动成本。
- 子进程若被 libjpeg 的 exit() 杀掉，本次调用返回 None（调用方回退 jpegtran），
  池子随后可以再拉起新的子进程；主程序不会受影响。
- 通信带超时；子进程卡死时杀掉它并回退，不会把界面拖住。
- 进程随父进程退出：父进程的套接字关闭后子进程读到 EOF 自动结束。

可用环境变量调整：
    LOSSLESS_COMPRESSOR_MOZJPEG=0        禁用 mozjpeg（只走 jpegtran）
    LOSSLESS_COMPRESSOR_MOZJPEG_HELPERS 子进程上限（默认与工作线程数一致）
"""
from __future__ import annotations

import atexit
import logging
import os
import queue
import secrets
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from ..core.paths import CREATE_NO_WINDOW

log = logging.getLogger("lossless_compressor.mozjpeg")

_U64 = 8
_MAX_INPUT = 512 * 1024 * 1024
_CALL_TIMEOUT = 300.0      # 单次优化最长等待（秒）
_HANDSHAKE_TIMEOUT = 20.0  # 子进程启动 + 连接
_DISABLE_AFTER_SPAWN_FAILURE = 30.0


class _HelperError(RuntimeError):
    """子进程崩溃、超时或协议异常。"""


def _default_size() -> int:
    try:
        configured = int(os.getenv("LOSSLESS_COMPRESSOR_MOZJPEG_HELPERS", ""))
        if configured > 0:
            return configured
    except ValueError:
        pass
    return max(1, min(8, (os.cpu_count() or 4) - 1))


def _helper_command() -> list[str]:
    """打包版重新拉起自身；源码版用 -c 启动同一模块。"""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--mozjpeg-helper"]
    return [
        sys.executable,
        "-c",
        "from lossless_compressor.engines.mozjpeg_helper import main; raise SystemExit(main())",
    ]


def _helper_env(port: int, token: str) -> dict[str, str]:
    env = os.environ.copy()
    env["LC_MOZJPEG_PORT"] = str(port)
    env["LC_MOZJPEG_TOKEN"] = token
    if not getattr(sys, "frozen", False):
        # 源码运行时子进程需要一个能找到 lossless_compressor 包的 sys.path
        src_root = Path(__file__).resolve().parents[2]
        old = env.get("PYTHONPATH")
        env["PYTHONPATH"] = str(src_root) + (os.pathsep + old if old else "")
    return env


class _Helper:
    def __init__(self, proc: subprocess.Popen, sock: socket.socket) -> None:
        self.proc = proc
        self.sock = sock

    @property
    def alive(self) -> bool:
        return self.proc.poll() is None and self.sock.fileno() >= 0

    def call(self, data: bytes) -> bytes | None:
        """返回优化结果；普通失败（返回状态 1）返回 None。崩溃抛 _HelperError。"""
        try:
            self.sock.sendall(len(data).to_bytes(_U64, "big") + data)
            head = self._recv_exact(1 + _U64)
            status = head[0]
            size = int.from_bytes(head[1:], "big")
            if size > _MAX_INPUT:
                raise _HelperError("子进程返回了异常长度")
            payload = self._recv_exact(size) if size else b""
        except (OSError, socket.timeout) as exc:
            raise _HelperError(f"{type(exc).__name__}: {exc}") from exc
        if status != 0:
            # 普通失败（例如 mozjpeg 判定无法处理），子进程仍然存活
            log.info("mozjpeg 跳过本次优化: %s", payload.decode("utf-8", "replace")[:200])
            return None
        return payload

    def _recv_exact(self, size: int) -> bytes:
        chunks: list[bytes] = []
        remaining = size
        while remaining:
            chunk = self.sock.recv(min(remaining, 1 << 20))
            if not chunk:
                raise _HelperError("子进程已退出（libjpeg 致命错误或崩溃）")
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass
        if self.proc.poll() is None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    self.proc.kill()
                except OSError:
                    pass
        try:
            self.proc.wait(timeout=1)
        except (OSError, subprocess.TimeoutExpired):
            pass


class MozjpegPool:
    def __init__(self, size: int | None = None) -> None:
        self.size = max(1, size or _default_size())
        self._idle: queue.LifoQueue[_Helper] = queue.LifoQueue()
        self._lock = threading.Lock()
        self._created = 0
        self._closed = False
        self._spawn_blocked_until = 0.0

    # -- 对外接口 ---------------------------------------------------------
    def optimize(self, data: bytes) -> bytes | None:
        """优化一张 JPEG。任何异常都返回 None，由调用方回退 jpegtran。"""
        if self._closed or len(data) < 12:
            return None
        helper = self._checkout()
        if helper is None:
            return None
        ok = False
        try:
            result = helper.call(data)
            ok = helper.alive
            return result
        except _HelperError as exc:
            log.warning("mozjpeg 子进程异常，已回退 jpegtran：%s", exc)
            return None
        finally:
            self._checkin(helper, keep=ok)

    def shutdown(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        while True:
            try:
                helper = self._idle.get_nowait()
            except queue.Empty:
                break
            helper.close()

    # -- 内部实现 ---------------------------------------------------------
    def _checkout(self) -> _Helper | None:
        while True:
            try:
                helper = self._idle.get_nowait()
            except queue.Empty:
                helper = None
            if helper is not None:
                if helper.alive:
                    return helper
                self._discard(helper)
                continue
            with self._lock:
                if self._closed:
                    return None
                if self._created < self.size:
                    self._created += 1
                    break
            # 已达上限：等其它线程归还（归还方会 put）；超时醒来重新检查是否已关闭
            try:
                helper = self._idle.get(timeout=1.0)
            except queue.Empty:
                if self._closed:
                    return None
                continue
            if self._closed:
                self._discard(helper)
                return None
            if helper.alive:
                return helper
            self._discard(helper)
        try:
            return self._spawn()
        except (OSError, _HelperError) as exc:
            with self._lock:
                self._created = max(0, self._created - 1)
                self._spawn_blocked_until = time.monotonic() + _DISABLE_AFTER_SPAWN_FAILURE
            log.warning("无法启动 mozjpeg 子进程，暂时改用 jpegtran：%s", exc)
            return None

    def _spawn(self) -> _Helper:
        with self._lock:
            if time.monotonic() < self._spawn_blocked_until:
                raise _HelperError("子进程启动暂时被禁用")
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        proc = None
        try:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            listener.settimeout(_HANDSHAKE_TIMEOUT)
            port = listener.getsockname()[1]
            token = secrets.token_hex(16)
            kwargs: dict = {
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
                "env": _helper_env(port, token),
                "close_fds": True,
            }
            if os.name == "nt":
                kwargs["creationflags"] = CREATE_NO_WINDOW
            proc = subprocess.Popen(_helper_command(), **kwargs)
            conn, _ = listener.accept()
            conn.settimeout(_CALL_TIMEOUT)
            greeting = self._recv_line(conn)
            if greeting != token:
                raise _HelperError("子进程握手失败")
            return _Helper(proc, conn)
        except (OSError, _HelperError):
            if proc is not None and proc.poll() is None:
                try:
                    proc.kill()
                except OSError:
                    pass
            raise
        finally:
            listener.close()

    @staticmethod
    def _recv_line(sock: socket.socket, limit: int = 256) -> str:
        data = b""
        while len(data) < limit:
            chunk = sock.recv(1)
            if not chunk:
                break
            if chunk == b"\n":
                break
            data += chunk
        return data.decode("utf-8", "replace")

    def _checkin(self, helper: _Helper, keep: bool) -> None:
        if keep and helper.alive and not self._closed:
            self._idle.put(helper)
        else:
            self._discard(helper)

    def _discard(self, helper: _Helper | None) -> None:
        if helper is not None:
            helper.close()
        with self._lock:
            self._created = max(0, self._created - 1)


_pool: MozjpegPool | None = None
_pool_lock = threading.Lock()


def get_pool() -> MozjpegPool:
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = MozjpegPool()
        return _pool


def optimize(data: bytes) -> bytes | None:
    """供 JPEG 引擎调用；禁用时直接返回 None。"""
    if os.getenv("LOSSLESS_COMPRESSOR_MOZJPEG", "1").strip() in ("0", "false", "False"):
        return None
    return get_pool().optimize(data)


def shutdown() -> None:
    global _pool
    with _pool_lock:
        pool, _pool = _pool, None
    if pool is not None:
        pool.shutdown()


atexit.register(shutdown)
