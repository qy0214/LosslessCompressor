"""打包产物（dist/dist2 exe）弹窗验证。

用法: pythonw window_check_packaged.py <exe路径> <标签>
跑产物自检模式（LOSSLESS_COMPRESSOR_SELFTEST=1，不开主窗口，
内部会真实压缩 JPEG/PNG/AVIF，覆盖 jpegtran/oxipng/avifenc 全链路），
期间用宽口径窗口探针监视。结果写报告文件。
"""
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import ctypes
from ctypes import wintypes

EXE = sys.argv[1]
LABEL = sys.argv[2] if len(sys.argv) > 2 else Path(EXE).parent.parent.name
REPORT = Path(tempfile.gettempdir()) / f"lc_packaged_{LABEL}_report.txt"

user32 = ctypes.windll.user32


def visible_windows():
    cur = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, lparam):
        wpid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
        if wpid.value and user32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, buf, 256)
            cur.append((wpid.value, buf.value, hwnd))
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return cur


baseline_hwnds = {h for _, _, h in visible_windows()}
new_dict: dict[str, set[int]] = {}
concurrent_peak = 0
stop = threading.Event()


def watcher():
    global concurrent_peak
    while not stop.is_set():
        alive_new = 0
        for pid, cls, hwnd in visible_windows():
            if hwnd not in baseline_hwnds:
                new_dict.setdefault(cls or "(no-class)", set()).add(pid)
                alive_new += 1
        concurrent_peak = max(concurrent_peak, alive_new)
        time.sleep(0.003)


tw = threading.Thread(target=watcher, daemon=True)
tw.start()

tmp = Path(tempfile.mkdtemp(prefix="lc_packaged_"))
selftest_report = tmp / "selftest.log"
env = dict(os.environ)
env["LOSSLESS_COMPRESSOR_SELFTEST"] = "1"
env["LOSSLESS_COMPRESSOR_SELFTEST_REPORT"] = str(selftest_report)
env["LOSSLESS_COMPRESSOR_SELFTEST_OUT"] = str(tmp / "out")

proc = subprocess.run([EXE], env=env, timeout=180, capture_output=True)
stop.set()
tw.join(timeout=2)

counts = {cls: len(pids) for cls, pids in new_dict.items()}
CONSOLE_CLASSES = {"ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS", "PseudoConsoleWindow"}
console_counts = {cls: n for cls, n in counts.items() if cls in CONSOLE_CLASSES}
noise = {cls: n for cls, n in counts.items() if cls not in CONSOLE_CLASSES}
total_console = sum(console_counts.values())
selftest_log = selftest_report.read_text(encoding="utf-8", errors="replace") if selftest_report.is_file() else "(no log)"
tail = "\n".join(selftest_log.strip().splitlines()[-6:])
lines = [
    f"exe={EXE} label={LABEL}",
    f"selftest_exitcode={proc.returncode}",
    f"console_windows={total_console} classes={console_counts} peak_concurrent={concurrent_peak}",
    f"desktop_noise(非判定项)={noise}",
    "--- selftest log tail ---",
    tail,
    "VERDICT: " + ("FAIL console windows popped" if total_console else "PASS 0 console windows"),
]
REPORT.write_text("\n".join(lines), encoding="utf-8")
