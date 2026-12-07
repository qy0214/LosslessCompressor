"""端到端批量弹窗验证（GUI 父进程 pythonw）。

用法: pythonw window_check_e2e.py bare|hidden
  bare   : 把四个引擎模块的 run_hidden 换成裸 subprocess.run，复现修复前的弹窗
  hidden : 使用修复后的 run_hidden，验证批量全程 0 新窗口

复用生产代码 CompressWorker（QThreadPool 8 线程）跑真实批量，
宽口径窗口探针（任何新出现的可见顶层窗口）。结果写报告文件。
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

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

MODE = sys.argv[1] if len(sys.argv) > 1 else "hidden"
REPORT = Path(tempfile.gettempdir()) / f"lc_e2e_{MODE}_report.txt"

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
            tbuf = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, tbuf, 256)
            cur.append((wpid.value, buf.value, hwnd, tbuf.value))
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return cur


def make_synthetic(tmp: Path):
    from PIL import Image
    import io
    out = []
    frames = []
    for i in range(6):
        img = Image.new("RGB", (320, 200), (i * 40 % 256, (i * 80) % 256, 30))
        for x in range(0, 320, 8):
            for y in range(0, 200, 8):
                img.putpixel((x, y), ((x + i * 13) % 256, y, 90))
        frames.append(img)
    gif = tmp / "synthetic.gif"
    frames[0].save(gif, save_all=True, append_images=frames[1:], duration=80, loop=0)
    out.append(gif)
    try:
        from lossless_compressor.core.convert import convert_bytes
        base = Image.new("RGB", (256, 256), (200, 30, 120))
        for x in range(0, 256, 6):
            for y in range(0, 256, 6):
                base.putpixel((x, y), ((x * 3) % 256, (y * 7) % 256, 60))
        b = io.BytesIO()
        base.save(b, "PNG", compress_level=1)
        avif_bytes = convert_bytes(b.getvalue(), "png", "avif")
        avif = tmp / "synthetic.avif"
        avif.write_bytes(avif_bytes)
        out.append(avif)
    except Exception as exc:
        report_lines.append(f"AVIF synthetic skipped: {exc}")
    return out


report_lines = [f"mode={MODE}"]

if MODE == "bare":
    # 把各引擎里绑定的 run_hidden 名字换成裸 subprocess.run（复现修复前行为）
    def _bare_run(cmd, timeout: int = 120):
        return subprocess.run(cmd, capture_output=True, timeout=timeout, check=False)

    import lossless_compressor.core.convert as _convert
    import lossless_compressor.engines.avif as _avif
    import lossless_compressor.engines.gif as _gif
    import lossless_compressor.engines.jpeg as _jpeg
    _convert.run_hidden = _bare_run
    _avif.run_hidden = _bare_run
    _gif.run_hidden = _bare_run
    _jpeg.run_hidden = _bare_run
    report_lines.append("patched: engines use bare subprocess.run (pre-fix behavior)")

# 素材
sample_src = ROOT / "对比测试输出" / "6000"
jpgs = sorted(sample_src.glob("*.jpg"))[:12]
tmp = Path(tempfile.mkdtemp(prefix="lc_e2e_"))
inputs = list(jpgs) + make_synthetic(tmp)
out_dir = tmp / "out"
report_lines.append(f"files={len(inputs)} (jpg={len(jpgs)} + gif/avif/png synthetic)")

# 批量（生产链路）
from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer  # noqa: E402

app = QCoreApplication.instance() or QCoreApplication(sys.argv)
from lossless_compressor.core.output import OutputMode  # noqa: E402
from lossless_compressor.core.pipeline import status as _status  # noqa: E402
from lossless_compressor.ui.worker import CompressWorker, worker_threads  # noqa: E402

baseline_hwnds = {h for _, _, h, _t in visible_windows()}
new: dict[str, set[int]] = {}
new_titles: dict[str, set[str]] = {}
concurrent_peak = 0
stop = threading.Event()


def watcher():
    global concurrent_peak
    while not stop.is_set():
        alive_new = 0
        for pid, cls, hwnd, title in visible_windows():
            if hwnd not in baseline_hwnds:
                new.setdefault(cls or "(no-class)", set()).add(pid)
                if title:
                    new_titles.setdefault(cls or "(no-class)", set()).add(title)
                alive_new += 1
        concurrent_peak = max(concurrent_peak, alive_new)
        time.sleep(0.003)


tw = threading.Thread(target=watcher, daemon=True)
tw.start()

worker = CompressWorker()
results = []
ok = 0
failed = 0
lock = threading.Lock()


def on_file_done(index, result):
    global ok, failed
    with lock:
        results.append(result)
        if result.status == _status.OK:
            ok += 1
        elif result.status == _status.FAILED:
            failed += 1


worker.file_done.connect(on_file_done)
loop = QEventLoop()
worker.finished.connect(loop.quit)
QTimer.singleShot(180_000, loop.quit)
worker.start(
    [(i, p, None, "") for i, p in enumerate(inputs)],
    OutputMode.TO_DIRECTORY,
    dst_dir=out_dir,
    level=2,
)
loop.exec()
stop.set()
tw.join(timeout=2)

counts = {cls: len(pids) for cls, pids in new.items()}
total_new = sum(counts.values())
CONSOLE_CLASSES = {"ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS", "PseudoConsoleWindow"}
console_counts = {cls: n for cls, n in counts.items() if cls in CONSOLE_CLASSES}
noise = {cls: n for cls, n in counts.items() if cls not in CONSOLE_CLASSES}
total_console = sum(console_counts.values())
report_lines.append(f"threads={worker_threads()} done={len(results)} ok={ok} failed={failed}")
report_lines.append(f"console_windows={total_console} classes={console_counts} peak_concurrent={concurrent_peak}")
report_lines.append(f"desktop_noise(非判定项, 用户桌面活动)={noise}")
report_lines.append(f"new_window_titles={dict(new_titles) or '{}'}")
report_lines.append("VERDICT: " + ("FAIL console windows popped" if total_console else "PASS 0 console windows"))
REPORT.write_text("\n".join(report_lines), encoding="utf-8")
