# 项目状态（唯一权威索引）

> 最后核对：2026-12-07
> 本文件是进度状态的**唯一权威入口**。计划文档里的 checkbox 只记录步骤是否执行，
> 与真实验收结果冲突时以本文件为准。

## 结论

功能开发、回归测试、端到端自检、打包验收**全部完成**，当前无已知缺陷阻塞发布。

| 验收项 | 命令 | 结果 |
|---|---|---|
| 单元测试 | `.\.venv\Scripts\python.exe -m pytest tests` | **138 passed, 2 skipped** |
| 端到端自检 | `.\.venv\Scripts\python.exe scripts\e2e_check.py` | **通过**（`端到端自检通过`） |
| 打包 | `.\.venv\Scripts\python.exe -m PyInstaller build.spec --noconfirm --clean` | **成功**，退出码 0 |
| 打包产物自检 | `Start-Process -Wait` 运行 exe（`LOSSLESS_COMPRESSOR_SELFTEST=1`） | **PASS**，退出码 0 |

两个 skip 均为「libavif 已可用，跳过缺失分支断言」，属于有意跳过，不是失败。

## 构建产物

| 项目 | 值 |
|---|---|
| 路径 | `dist/LosslessCompressor/LosslessCompressor.exe` |
| 构建时间 | 2026-12-07 00:39 |
| exe 大小 | 4,705,917 字节 |
| exe SHA-256 | `82C5D1101D50A5DC1AF4545BA50F34F1AFACCD65A0ACC551145F917297B319E7` |
| 整个目录 | 153.3 MB / 187 个文件 |
| 随包引擎 | `jpegtran.exe` + `jpeg62.dll`、`gifsicle.exe`、`avifenc.exe`（libavif 1.4.2）、`oxipng.exe`、`cwebp.exe` |

打包产物自检实际覆盖：模块导入 → 离屏构造主窗口 → JPEG 无损压缩（jpegtran）→
PNG 无损压缩（oxipng）→ **PNG→AVIF 转换 + AVIF 再优化**（avifenc）→ mozjpeg 回退路径。
AVIF 环节像素逐字节比对通过。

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
| Task 19 | 格式转换（PNG/WebP/AVIF/JPEG） | 完成 |

## 2026-12-07 修复

1. **AVIF 再优化链路**：`avifenc` 只是编码器，不能解码 AVIF。改为
   Pillow 解码 → 临时 PNG → `avifenc --lossless` → 像素校验；多帧与 >8 位源显式拒绝。
2. **跨格式转换二次校验**：跨格式只比像素与帧数，不再因帧时长（元数据）误判失败；
   同格式优化仍严格比对帧时长。
3. **打包自检覆盖 AVIF**：自检新增 PNG→AVIF 转换与再优化，回归能在打包产物上被抓住。
4. **进度文档同步**：新增本文件；计划文档 checkbox 已按实际执行情况勾选。

## 已知限制（非缺陷）

- 多帧 AVIF 与 >8 位 AVIF 不做无损重编码，显式拒绝并给出原因，不会静默降级。
- gifsicle（GPL-2.0-or-later）与 pillow-heif 传递依赖的 libx265（GPL-2.0-or-later）
  随包分发需要满足 GPL 义务，商业分发前需做合规评估（详见 README）。
- 仓库未配置远程；所有提交均在本地 `main`。

## 复现验收

```powershell
cd D:\软件\图片压缩大师\LosslessCompressor
.\.venv\Scripts\python.exe -m pytest tests
.\.venv\Scripts\python.exe scripts\e2e_check.py
.\.venv\Scripts\python.exe -m PyInstaller build.spec --noconfirm --clean

$env:QT_QPA_PLATFORM='offscreen'
$env:LOSSLESS_COMPRESSOR_SELFTEST='1'
$env:LOSSLESS_COMPRESSOR_SELFTEST_REPORT="$env:TEMP\lc_selftest.log"
$p = Start-Process -FilePath '.\dist\LosslessCompressor\LosslessCompressor.exe' -PassThru -Wait
"EXITCODE=$($p.ExitCode)"   # 0 = 通过
```
