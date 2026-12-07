import sys, time, threading, subprocess, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import window_probe

# 对照组：裸 subprocess.run（修复前的写法），应弹出控制台窗口
from lossless_compressor.core.paths import find_tool
exe = find_tool("jpegtran")
print("jpegtran:", exe)

tmp = Path(tempfile.mkdtemp())
src = tmp / "in.jpg"
from PIL import Image
Image.new("RGB", (256,256), (120,30,200)).save(src, "JPEG", quality=90)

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
        time.sleep(0.005)

t = threading.Thread(target=watcher, daemon=True)
t.start()

for i in range(15):
    subprocess.run([exe, "-optimize", "-progressive", "-outfile", str(tmp/f"o{i}.jpg"), str(src)],
                   capture_output=True, timeout=60, check=False)

stop = True
t.join(timeout=2)
new = seen - baseline
print("NEW console windows (bare subprocess.run):", len(new))
print("peak:", peak)
print("VERDICT:", "探针有鉴别力 - 旧写法确实弹窗" if new else "探针无效 - 旧写法也没检测到")