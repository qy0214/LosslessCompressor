# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""mozjpeg 隔离工作进程：把可能 exit() 的 C 代码放进独立进程。

为什么必须隔离：mozjpeg_lossless_optimization 底层的 libjpeg 在遇到
「DCT 系数越界 / 文件截断」等损坏 JPEG 时会直接调用 exit()。这是 C 层的
进程退出，Python 的 try/except 与 BaseException 都拦不住，整个程序会立刻
消失（v1.0.2 及以前版本「压缩中途闪退」的根因）。放到子进程后，最坏情况
也只是这个子进程死掉，主程序回退到 jpegtran 并继续。

进程间用本机 TCP 环回套接字通信（不用 stdout：PyInstaller 窗口模式会把
sys.stdout 置为 None）。协议为一问一答：

    父 -> 子:  u64 长度(大端) + 原始 JPEG 字节
    子 -> 父:  u8 状态(0 成功 / 1 普通错误) + u64 长度(大端) + 数据

子进程启动参数与环境变量见 mozjpeg_pool.py；本模块只负责「连接 + 服务」。
"""
from __future__ import annotations

import os
import socket

_U64 = 8
_MAX_INPUT = 512 * 1024 * 1024  # 512MB，防御异常长度
_TOKEN_LIMIT = 256


def _read_exact(sock: socket.socket, size: int) -> bytes | None:
    """读满 size 字节；对端正常关闭时返回 None。"""
    chunks: list[bytes] = []
    remaining = size
    while remaining:
        chunk = sock.recv(min(remaining, 1 << 20))
        if not chunk:
            return None
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _pack(payload: bytes, status: int = 0) -> bytes:
    return bytes([status]) + len(payload).to_bytes(_U64, "big") + payload


def _optimize(data: bytes) -> tuple[int, bytes]:
    """返回 (状态, 负载)。普通异常变成状态 1，进程保持存活。"""
    try:
        import mozjpeg_lossless_optimization as mlo
    except Exception as exc:  # 依赖缺失：让父进程回退 jpegtran
        return 1, f"mozjpeg 不可用: {exc}".encode("utf-8", "replace")

    kwargs: dict[str, object] = {}
    markers = getattr(mlo, "COPY_MARKERS", None)
    copy_all = getattr(markers, "ALL", None)
    if copy_all is not None:
        kwargs["copy"] = copy_all
    try:
        return 0, mlo.optimize(data, **kwargs)
    except TypeError:
        # 旧版本不接受 copy 关键字
        try:
            return 0, mlo.optimize(data)
        except Exception as exc:
            return 1, str(exc).encode("utf-8", "replace")
    except Exception as exc:
        return 1, str(exc).encode("utf-8", "replace")


def serve(port: int, token: str) -> int:
    """连接父进程并循环处理请求，直到父进程关闭连接。"""
    try:
        sock = socket.create_connection(("127.0.0.1", int(port)), timeout=30)
    except OSError:
        return 3
    try:
        sock.settimeout(None)
        try:
            sock.sendall(token.encode("utf-8") + b"\n")
        except OSError:
            return 3
        while True:
            header = _read_exact(sock, _U64)
            if header is None:
                return 0
            size = int.from_bytes(header, "big")
            if size == 0 or size > _MAX_INPUT:
                return 2
            data = _read_exact(sock, size)
            if data is None:
                return 0
            status, payload = _optimize(data)
            sock.sendall(_pack(payload, status))
    except (OSError, ValueError):
        return 0
    finally:
        try:
            sock.close()
        except OSError:
            pass


def main() -> int:
    """从环境变量读取端口与令牌（避免命令行解析干扰打包入口）。"""
    try:
        port = int(os.environ["LC_MOZJPEG_PORT"])
        token = os.environ.get("LC_MOZJPEG_TOKEN", "")
    except (KeyError, ValueError):
        return 2
    if not token or len(token) > _TOKEN_LIMIT:
        return 2
    return serve(port, token)


if __name__ == "__main__":  # pragma: no cover - 由父进程拉起
    raise SystemExit(main())
