# 手工验证脚本（不属于自动化验收）

这些脚本是在真实样例/真实打包产物上做人工验证时使用的一次性探针，
**不进入 pytest / e2e 自动验收**。其中部分脚本仍包含本机样例路径或需要
人工观察 GUI，运行前请按需修改路径与参数。

| 脚本 | 用途 |
|---|---|
| `window_probe.py` | 枚举带控制台窗口的进程，供其它脚本比较压缩前后是否弹窗 |
| `window_check.py` | 批量处理一小批 JPEG，统计控制台窗口增量 |
| `window_check2.py` | 控制台窗口检查的另一种场景（并发/回退路径） |
| `window_check_concurrent.py` | 多线程并发压缩时检查子进程弹窗 |
| `window_check_e2e.py` | 走完整流水线并检查窗口 |
| `window_check_gui_parent.py` | 从 GUI 父进程启动时检查子进程窗口 |
| `window_check_packaged.py` | 在打包产物环境里检查窗口行为 |
| `ledger_e2e.py` | 两次独立进程运行，验证账本跨进程续跑/跳过 |

自动化验收请使用仓库根目录下的：

```powershell
.\.venv\Scripts\python.exe -m pytest tests
.\.venv\Scripts\python.exe scripts\e2e_check.py
```
