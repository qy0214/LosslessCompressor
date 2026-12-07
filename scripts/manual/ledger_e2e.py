"""已处理账本端到端验证：run1 建账 + 压缩，run2 验证跨进程续跑跳过。

用法: .venv/Scripts/python.exe ledger_e2e.py run1|run2
两次运行共享同一个账本与输出目录（模拟「中断后重启程序继续」）。
"""
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

MODE = sys.argv[1] if len(sys.argv) > 1 else "run1"
STATE = Path(tempfile.gettempdir()) / "lc_ledger_e2e"
LEDGER = STATE / "ledger.jsonl"
OUT_DIR = STATE / "out"
STATE.mkdir(exist_ok=True)
os.environ["LOSSLESS_COMPRESSOR_LEDGER"] = str(LEDGER)

from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer  # noqa: E402

app = QCoreApplication.instance() or QCoreApplication(sys.argv)
from lossless_compressor.core.output import OutputMode  # noqa: E402
from lossless_compressor.core.pipeline import status as _status  # noqa: E402
from lossless_compressor.ui.worker import CompressWorker  # noqa: E402

sample_src = ROOT / "对比测试输出" / "6000"
files = sorted(sample_src.glob("*.jpg"))[:12]

# 素材固定：首轮与次轮完全一致（含 GIF 合成件；已存在则直接复用，保证两轮输入相同）
from PIL import Image
inputs = list(files)
gif = STATE / "synthetic.gif"
if not gif.is_file():
    frames = []
    for i in range(6):
        img = Image.new("RGB", (320, 200), (i * 40 % 256, (i * 80) % 256, 30))
        for x in range(0, 320, 8):
            for y in range(0, 200, 8):
                img.putpixel((x, y), ((x + i * 13) % 256, y, 90))
        frames.append(img)
    frames[0].save(gif, save_all=True, append_images=frames[1:], duration=80, loop=0)
inputs.append(gif)

print(f"{MODE}: files={len(inputs)} ledger={LEDGER}")

worker = CompressWorker()
results = []
lock_ok = {"n": 0, "skip": 0, "fail": 0}
done_flag = {"done": False}
t0 = time.perf_counter()


def on_file_done(index, result):
    results.append(result)
    if result.status == _status.OK:
        lock_ok["n"] += 1
    elif result.status == _status.SKIPPED_DONE:
        lock_ok["skip"] += 1
    elif result.status == _status.FAILED:
        lock_ok["fail"] += 1


worker.file_done.connect(on_file_done)
loop = QEventLoop()
worker.finished.connect(lambda: (done_flag.__setitem__("done", True), loop.quit()))
QTimer.singleShot(300_000, loop.quit)
worker.start(
    [(i, p, None, "") for i, p in enumerate(inputs)],
    OutputMode.TO_DIRECTORY,
    dst_dir=OUT_DIR,
    level=2,
    use_ledger=True,
)
loop.exec()
dt = time.perf_counter() - t0

done = [r for r in results]
print(f"time={dt:.2f}s done={len(done)} ok={lock_ok['n']} skipped={lock_ok['skip']} failed={lock_ok['fail']}")
sizes = {r.path.name: (r.original_size, r.new_size) for r in done}
print(f"ledger_lines={sum(1 for _ in LEDGER.open(encoding='utf-8')) if LEDGER.exists() else 0}")
for name, (o, n) in sorted(sizes.items())[:4]:
    print(f"  {name}: {o} -> {n}")
sys.exit(0 if lock_ok["fail"] == 0 and len(done) == len(inputs) else 1)
