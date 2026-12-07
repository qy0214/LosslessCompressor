import sys, time, threading, subprocess
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import window_probe

from lossless_compressor.core.pipeline import process_file
from lossless_compressor.core.output import OutputMode

SRC = Path(r"D:\迅雷下载\云盘缓存\hegre-archives 2002-2009 by gonso (v2)\2009\[Hegre-Art] 2009-04-14 - Mia - Mud (x52)")
OUT = Path(r"C:\Users\Admin\AppData\Local\Temp\lc_window_test")
files = sorted(p for p in SRC.rglob("*.jpg"))[:12]
print("files:", len(files))

baseline = window_probe._visible_console_pids()
seen = set(baseline)
peak = 0
stop = False

def watcher():
    global peak
    while not stop:
        try:
            cur = window_probe._visible_console_pids()
            seen.update(cur)
            peak = max(peak, len(cur - baseline))
        except Exception:
            pass
        time.sleep(0.01)

t = threading.Thread(target=watcher, daemon=True)
t.start()

for p in files:
    process_file(p, OutputMode.TO_DIRECTORY, dst_dir=OUT, root=SRC, level=2)

stop = True
t.join(timeout=2)

new = seen - baseline
print("baseline console windows:", len(baseline))
print("NEW console windows during compression:", len(new))
print("peak concurrent new windows:", peak)
if new:
    for pid in new:
        try:
            name = subprocess.run(["tasklist","/FI",f"PID eq {pid}","/FO","CSV","/NH"],
                                 capture_output=True, text=True, timeout=20).stdout.strip()
            print("  ", name)
        except Exception as e:
            print("  pid", pid, "?", e)
print("VERDICT:", "PASS - no console popup" if not new else "FAIL - console windows appeared")