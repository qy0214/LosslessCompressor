"""并发批量压缩窗口探针：模拟 UI 真实批量链路，验证不弹控制台窗口。

复用生产代码 CompressWorker（QThreadPool，worker_threads() 个线程），
覆盖 jpegtran（JPEG）、pyoxipng（PNG）、gifsicle（GIF）、avifenc（AVIF）
四条引擎路径。窗口探针 5ms 轮询全系统可见控制台窗口。
"""
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import window_probe  # noqa: E402

from PIL import Image  # noqa: E402

from lossless_compressor.core.output import OutputMode  # noqa: E402
from lossless_compressor.ui.worker import CompressWorker, worker_threads  # noqa: E402


def make_synthetic(tmp: Path) -> list[Path]:
    """合成 GIF（动画）与 AVIF，覆盖 gifsicle / avifenc 路径。"""
    out = []

    # 动画 GIF：gifsicle -O2 会跑子进程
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

    # AVIF：PNG -> avifenc --lossless（走 convert_bytes，再进批量被 AvifEngine 再优化）
    from lossless_compressor.core.convert import convert_bytes
    buf = None
    base = Image.new("RGB", (256, 256), (200, 30, 120))
    for x in range(0, 256, 6):
        for y in range(0, 256, 6):
            base.putpixel((x, y), ((x * 3) % 256, (y * 7) % 256, 60))
    import io
    b = io.BytesIO()
    base.save(b, "PNG", compress_level=1)
    png_bytes = b.getvalue()
    try:
        avif_bytes = convert_bytes(png_bytes, "png", "avif")
        avif = tmp / "synthetic.avif"
        avif.write_bytes(avif_bytes)
        out.append(avif)
    except Exception as exc:  # avifenc 不可用时跳过，不影响窗口结论
        print(f"AVIF synthetic skipped: {exc}")
    return out


def main() -> int:
    from PySide6.QtCore import QCoreApplication

    app = QCoreApplication.instance() or QCoreApplication(sys.argv)

    sample_src = ROOT / "对比测试输出" / "6000"
    jpgs = sorted(sample_src.glob("*.jpg"))[:12]
    if not jpgs:
        print("NO SAMPLE IMAGES")
        return 2

    tmp = Path(tempfile.mkdtemp(prefix="lc_concurrent_"))
    inputs = list(jpgs) + make_synthetic(tmp)
    out_dir = tmp / "out"
    print(f"threads={worker_threads()} files={len(inputs)} (jpg={len(jpgs)} + synthetic)")

    # 窗口探针：压缩前记录基线，期间高频轮询
    baseline = window_probe._visible_console_pids()
    seen = set(baseline)
    peak = 0
    stop = threading.Event()

    def watcher():
        nonlocal peak
        while not stop.is_set():
            cur = window_probe._visible_console_pids()
            seen.update(cur)
            peak = max(peak, len(cur - baseline))
            time.sleep(0.005)

    tw = threading.Thread(target=watcher, daemon=True)
    tw.start()

    # 真实生产链路：CompressWorker + QThreadPool
    from lossless_compressor.core.pipeline import status as _status

    worker = CompressWorker()
    results = []
    ok = 0
    failed = 0
    done = threading.Event()
    lock = threading.Lock()

    def on_file_done(index, result):
        nonlocal ok, failed
        with lock:
            results.append(result)
            if result.status == _status.OK:
                ok += 1
            elif result.status == _status.FAILED:
                failed += 1

    def on_finished():
        done.set()

    worker.file_done.connect(on_file_done)
    worker.finished.connect(on_finished)

    # 必须跑 Qt 事件循环，否则跨线程 Signal 无法投递，finished 收不到
    from PySide6.QtCore import QEventLoop, QTimer
    loop = QEventLoop()
    worker.finished.connect(loop.quit)  # 批次结束 -> 退出事件循环
    QTimer.singleShot(180_000, loop.quit)  # 安全阀
    worker.start(
        [(i, p, None, "") for i, p in enumerate(inputs)],
        OutputMode.TO_DIRECTORY,
        dst_dir=out_dir,
        level=2,
    )
    loop.exec()
    if not done.is_set():
        print("TIMEOUT: batch did not finish in 180s")
        stop.set()
        return 3
    stop.set()
    tw.join(timeout=2)

    new = seen - baseline
    print(f"done={len(results)} ok={ok} failed={failed}")
    print(f"baseline console windows: {len(baseline)}")
    print(f"NEW console windows during concurrent batch: {len(new)}")
    print(f"peak concurrent new windows: {peak}")
    if new:
        import subprocess
        for pid in sorted(new):
            try:
                name = subprocess.run(
                    ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                    capture_output=True, text=True, timeout=20,
                ).stdout.strip()
                print("  ", name)
            except Exception:
                print(f"   pid={pid}")
    verdict = "PASS: 0 new console windows" if not new else "FAIL: windows appeared"
    print("VERDICT:", verdict)
    return 0 if not new and failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
