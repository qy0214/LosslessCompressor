# 项目状态（唯一权威索引）

> 最后核对：2026-12-07
> 本文件是进度状态的**唯一权威入口**。计划文档里的 checkbox 只记录步骤是否执行，
> 与真实验收结果冲突时以本文件为准。

## 结论

功能开发、全项目审计修复、回归测试、端到端自检、打包验收**全部完成**，
`fix/full-project-review` 已合入 `main`，当前无已知缺陷阻塞发布。

| 验收项 | 命令 | 结果 |
|---|---|---|
| 单元测试 | `.\.venv\Scripts\python.exe -m pytest tests --no-cov -o addopts=""` | **231 passed, 2 skipped** |
| 端到端自检 | `.\.venv\Scripts\python.exe scripts\e2e_check.py` | **通过**（`端到端自检通过`） |
| 打包 | `.\.venv\Scripts\python.exe -m PyInstaller build.spec --noconfirm --clean` | **成功**，退出码 0 |
| 打包产物自检 | `Start-Process -Wait` 运行 exe（`LOSSLESS_COMPRESSOR_SELFTEST=1`） | **PASS**，退出码 0 |

两个 skip 均为「libavif 已可用，跳过缺失分支断言」，属于有意跳过，不是失败。

## 构建产物

| 项目 | 值 |
|---|---|
| 路径 | `dist/LosslessCompressor/LosslessCompressor.exe` |
| 构建时间 | 2026-12-07 14:43:53 |
| exe 大小 | 4,753,450 字节 |
| exe SHA-256 | `65824FD1E37F26FA86EA5E2CE994607D4DAE477A936B74C323BA0A206CDAA358` |
| 整个目录 | 127.5 MB / 71 个文件 |
| 发布包 | `dist/LosslessCompressor_20261207.7z`，30.2 MB（31,718,282 字节） |
| 发布包 SHA-256 | `04CE68938288514E650826F15097743BB53CCB7014E7146C364B2C0942499208` |
| 随包引擎 | `jpegtran.exe` + `jpeg62.dll`、`gifsicle.exe`、`avifenc.exe`（libavif 1.4.2）、`cjxl.exe` + `djxl.exe`（libjxl 0.13.0） |

打包产物自检实际覆盖：模块导入 → 离屏构造主窗口 → JPEG 无损压缩（jpegtran）→
PNG 无损压缩（oxipng）→ **PNG→AVIF 转换 + AVIF 再优化**（avifenc）→
**JPEG→JXL 转码 / PNG→JXL**（cjxl）→ mozjpeg 回退路径。
AVIF 与 JXL 环节的像素/字节校验全部通过。

## 任务完成情况

计划 `docs/superpowers/plans/2026-12-06-lossless-image-compressor.md` 的 Task 1–19 均已实现：

| 范围 | 内容 | 状态 |
|---|---|---|
| Task 1 | 项目骨架与依赖 | 完成 |
| Task 2 | 魔数格式探测 | 完成 |
| Task 3 | 像素一致性校验 | 完成 |
| Task 4 | vendor 路径解析（dev/安装/冻结三态） | 完成 |
| Task 5 | 引擎抽象与注册表 | 完成 |
| Task 6 | PNG（oxipng） | 完成 |
| Task 7 | JPEG（jpegtran + mozjpeg 回退） | 完成 |
| Task 8 | GIF（gifsicle）/ WebP（Pillow lossless+exact） | 完成 |
| Task 9 | BMP / TIFF / PSD / ICO | 完成 |
| Task 10 | HEIF 解码 / AVIF 无损 | 完成 |
| Task 11 | 三种输出策略 + 原子写入 | 完成 |
| Task 12 | 流水线编排 | 完成 |
| Task 13–15 | GUI 文件表 / 后台执行 / 前后对比预览 | 完成 |
| Task 16–17 | vendor 下载/收集与校验 | 完成 |
| Task 18 | PyInstaller 打包、e2e 自检、README | 完成 |
| Task 19 | 格式转换（PNG/WebP/AVIF/JPEG/JXL） | 完成 |

## 2026-12-07 全项目审计与修复

审计报告见 `docs/reviews/2026-12-07-full-audit.md`，JXL 试点数据见
`docs/reviews/2026-12-07-jxl-pilot.md`。

1. **平铺输出同名覆盖（P1，真实数据丢失）**：`TO_DIRECTORY` 且 `root=None` 时，
   不同目录的同名文件会解析到同一目标。现在目标已存在且内容不同自动改名
   `<stem>-1.<ext>`；检测+改名+写入在 `_NAME_LOCK` 内串行，消除并发 TOCTOU；
   同内容重跑仍原地覆盖。
2. **verify 守卫回归盲区**：新增 `tests/test_verify_guards.py`（9 项），覆盖
   像素不一致、尺寸转置、16 位截断、帧数不一致、透明像素 RGB 差异等失败分支，
   并有优化器式合帧的正向对照。
3. **`assert` 降级**：`_replace_with_retry` 改为显式 `OSError`，`python -O` 下不再失效。
4. **实时状态信号补齐**：`CompressWorker.file_started` 曾在主窗口侧被连接但未定义，
   现已补齐并覆盖。
5. **打包 7z 非 UTF-8 输出**：`build.spec` 不再用 `text=True` 解码 7z 的本地编码输出，
   避免构建尾部线程异常；构建退出码稳定为 0。
6. **AVIF 再优化链路**：`avifenc` 只是编码器，不能解码 AVIF。改为
   Pillow 解码 → 临时 PNG → `avifenc --lossless` → 像素校验；多帧与 >8 位源显式拒绝。
7. **跨格式转换二次校验**：跨格式只比像素与帧数，不再因帧时长（元数据）误判失败；
   同格式优化仍严格比对帧时长。
8. **打包自检覆盖 AVIF 与 JXL**：自检新增 AVIF 转换/再优化与 JXL 转码，回归可在
   打包产物上被抓住。
9. **格式真实能力对齐**：PSD / ICO / HEIC 不再伪装「同格式无损优化」，标记为不支持并
   提示可转换为 PNG/WebP；HEIC 重编码经验证非像素精确。MP4/MOV 等未知 ftyp 品牌
   不再误判为 HEIF。

## 已知限制（非缺陷）

- 多帧 AVIF 与 >8 位 AVIF 不做无损重编码，显式拒绝并给出原因，不会静默降级。
- PSD / ICO / HEIC 不提供同格式无损优化（避免用重写冒充无损），可转换为其它格式。
- gifsicle（GPL-2.0-or-later）与 pillow-heif 传递依赖的 libx265（GPL-2.0-or-later）
  随包分发需要满足 GPL 义务，商业分发前需做合规评估（详见 README）。
- 低危观察（多进程账本行交错、同名改名的账本重跑冗余等）记录在审计报告第五节。

## 复现验收

```powershell
cd D:\软件\图片压缩大师\LosslessCompressor
.\.venv\Scripts\python.exe -m pytest tests --no-cov -o addopts=""
.\.venv\Scripts\python.exe scripts\e2e_check.py
.\.venv\Scripts\python.exe -m PyInstaller build.spec --noconfirm --clean

$env:QT_QPA_PLATFORM='offscreen'
$env:LOSSLESS_COMPRESSOR_SELFTEST='1'
$env:LOSSLESS_COMPRESSOR_SELFTEST_REPORT="$env:TEMP\lc_selftest.log"
$p = Start-Process -FilePath '.\dist\LosslessCompressor\LosslessCompressor.exe' -PassThru -Wait
"EXITCODE=$($p.ExitCode)"   # 0 = 通过
```
