"""GUI 父进程（pythonw，无控制台）下的弹窗鉴别测试——宽口径版。

Windows 规则：
- 控制台父进程（python.exe / Git Bash）spawn 控制台子进程 -> 子进程继承父控制台，不弹窗；
- GUI 父进程（pythonw.exe / console=False 的打包 exe）spawn 控制台子进程
  -> 每次都新建一个控制台窗口（黑框闪烁），除非带 CREATE_NO_WINDOW。

判据（宽口径）：批量期间**任何新出现的可见顶层窗口**（任意窗口类）。
GUI 父进程 + run_hidden 时 jpegtran 不该创建任何窗口，因此宽口径既严谨又能自证探针有效。

对照两组：
  A. 裸 subprocess.run（修复前写法）    -> 预期出现新窗口（探针有效）
  B. run_hidden（修复后写法）           -> 预期 0 新窗口（修复有效）
在 pythonw 下运行；结果写报告文件（pythonw 无 stdout）。
"""
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import ctypes
from ctypes import wintypes

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402

from lossless_compressor.core.paths import find_tool, run_hidden  # noqa: E402

REPORT = Path(tempfile.gettempdir()) / "lc_gui_probe_report.txt"
user32 = ctypes.windll.user32


def visible_windows() -> list[tuple[int, str, int]]:
    """枚举全部可见顶层窗口 -> [(pid, class_name, hwnd)]。"""
    cur: list[tuple[int, str, int]] = []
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


def phase(name: str, runner, n: int = 12) -> tuple[int, dict[str, int], int]:
    """跑一轮 n 次 runner，返回 (新窗口总数, {类名: 次数}, 峰值并发)。"""
    baseline_hwnds = {h for _, _, h in visible_windows()}
    new: dict[str, set[int]] = {}
    concurrent_peak = 0
    stop = threading.Event()

    def watcher():
        nonlocal concurrent_peak
        while not stop.is_set():
            cur = visible_windows()
            alive_new = 0
            for pid, cls, hwnd in cur:
                if hwnd not in baseline_hwnds:
                    new.setdefault(cls or "(no-class)", set()).add(pid)
                    alive_new += 1
            concurrent_peak = max(concurrent_peak, alive_new)
            time.sleep(0.003)

    t = threading.Thread(target=watcher, daemon=True)
    t.start()
    for i in range(n):
        runner(i)
    stop.set()
    t.join(timeout=2)
    counts = {cls: len(pids) for cls, pids in new.items()}
    total = sum(counts.values())
    return total, counts, concurrent_peak


exe = find_tool("jpegtran")
tmp = Path(tempfile.mkdtemp(prefix="lc_gui_probe_"))
src = tmp / "in.jpg"
Image.new("RGB", (256, 256), (50, 90, 200)).save(src, "JPEG", quality=88)

report = [f"jpegtran: {exe}"]


def bare(i: int) -> None:
    subprocess.run(
        [exe, "-optimize", "-progressive", "-outfile", str(tmp / f"b{i}.jpg"), str(src)],
        capture_output=True, timeout=60, check=False,
    )


def hidden(i: int) -> None:
    run_hidden(
        [exe, "-optimize", "-progressive", "-outfile", str(tmp / f"h{i}.jpg"), str(src)],
        timeout=60,
    )


bare_total, bare_cls, bare_peak = phase("A bare subprocess.run", bare)
hidden_total, hidden_cls, hidden_peak = phase("B run_hidden", hidden)

report.append(f"A bare subprocess.run (fix qian): new_windows={bare_total} classes={bare_cls} peak={bare_peak}")
report.append(f"B run_hidden (fix hou): new_windows={hidden_total} classes={hidden_cls} peak={hidden_peak}")
discriminating = bare_total > 0
fixed = hidden_total == 0
report.append(f"probe_discriminating={discriminating}")
report.append(f"fix_verified={fixed and discriminating}")
REPORT.write_text("\n".join(report), encoding="utf-8")
