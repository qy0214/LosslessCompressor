"""检测：批量压缩期间不得新出现控制台窗口进程。

Windows 上 jpegtran/gifsicle/avifenc 是控制台程序，
普通 subprocess 启动会为每个子进程弹一个黑框。
这里在压缩前后对比「有控制台窗口的进程数」，必须有增长。
"""
import subprocess
import sys
import time


def _console_windows():
    """列出当前所有带控制台窗口的进程（Windows 才有意义）。"""
    if sys.platform != "win32":
        return []
    # 纯 Python 查询窗口列表：枚举所有顶层窗口并取其所属进程
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    result = []

    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd, lparam):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value:
            result.append((pid.value, hwnd))
        return True

    user32.EnumWindows(WNDENUMPROC(callback), 0)
    return result


def _visible_console_pids():
    """返回拥有可见控制台窗口的进程 PID 集合。"""
    if sys.platform != "win32":
        return set()
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.windll.kernel32
    pids = set()
    for pid, _hwnd in _console_windows():
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            continue
        try:
            # 枚举该进程的所有窗口，检查是否有 WS_VISIBLE 且类名是 ConsoleWindowClass
            user32 = ctypes.windll.user32
            found = [False]

            WNDENUMPROC = ctypes.WINFUNCTYPE(
                ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

            def cb(hwnd, lparam):
                wpid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
                if wpid.value == pid:
                    buf = ctypes.create_unicode_buffer(256)
                    user32.GetClassNameW(hwnd, buf, 256)
                    if buf.value == "ConsoleWindowClass":
                        style = user32.GetWindowLongW(hwnd, -16)  # GWL_STYLE
                        if style & 0x10000000:  # WS_VISIBLE
                            found[0] = True
                return True

            user32.EnumWindows(WNDENUMPROC(cb), 0)
            if found[0]:
                pids.add(pid)
        finally:
            kernel32.CloseHandle(handle)
    return pids
