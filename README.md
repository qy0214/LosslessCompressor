# 无损图片压缩大师

Windows 桌面批量图片压缩工具。对图片做**像素级无损**压缩：
解码后逐字节比对每个像素，完全一致才算成功，否则原文件保持不动。

---

## 特性

- **只认文件魔数**：格式判定完全依据文件头，扩展名只用于输出文件命名提示。
  扩展名是 `.png` 但内容是 JPEG 的文件，会按 JPEG 处理。
- **非图片绝不进入压缩流程**：被标记为「已跳过（非图片）」，文件的
  hash 与修改时间都保持不变。
- **逐文件像素一致性校验**：每个文件压缩后都会重新解码并与原图逐字节比对，
  校验不通过就保留原文件不动，绝不会输出有损文件冒充无损。
- **三种输出策略**：覆盖原文件 / 输出到指定目录（保留原目录结构）/ 覆盖并自动备份。
- **已处理账本（断点续跑）**：按「内容 SHA-256 + 压缩配置」记录已成功处理的文件，
  重复批量时自动跳过（实测重跑 13 个文件从 16s 降到 0.03s），长批次中断后重启可续跑；
  文件被修改或换用其它压缩配置时仍会正常处理。开关在工具栏
  「跳过已处理（断点续跑）」，默认开启。
- **格式转换**：PNG、WebP、JPEG、AVIF、JPEG XL。
  - **JPEG → JXL 无损转码**（cjxl 直转字节，不走重编码）：实测已优化存量
    再省约 15%，djxl 可逐字节还原原 JPEG；转换时内建还原校验，不可逆则拒绝产出。
- **拖拽导入**，支持文件夹递归导入。
- **逐文件实时进度**：任务开始时行状态实时变「压缩中…」（并发集合可见），
  状态列按语义着色（成功绿 / 失败红 / 跳过灰）。
- **批次报告导出**：一键导出 Markdown 报告（汇总 + 逐文件明细，失败行加粗标注）。
- **保留文件时间戳**：输出文件的 mtime 沿用源文件（归档场景里 mtime 就是元数据）。
- **CLI 模式**：与 GUI 共享账本与流水线，可挂计划任务无人值守批量（见下文）。
- **设置持久化**：输出模式/目录/目标格式/账本开关自动记住，下次启动免重配。
- **PNG 任务并发**上限为 `max(1, CPU 逻辑核数 // 4)`，避免把机器压满。
- JPEG 优先用 libjpeg-turbo `jpegtran`；mozjpeg 只是**可选**回退，
  它缺席时不影响程序启动与 jpegtran 主路径。

## 支持的格式

| 格式 | 无损优化 | 转换目标 | 依赖 |
|---|---|---|---|
| PNG | ✅ pyoxipng（oxipng 轮子） | ✅ | `pyoxipng` |
| JPEG | ✅ jpegtran | ✅（目标） | `vendor/engines/jpegtran.exe`（libjpeg-turbo） |
| GIF | ✅ gifsicle | — | `vendor/engines/gifsicle.exe` |
| WebP | ✅（`lossless=True, exact=True`） | ✅ | Pillow |
| BMP | ✅ | — | Pillow |
| TIFF | ✅（多页 TIFF 保留全部页与 DPI） | — | Pillow |
| PSD | ❌ 无（重写会压平图层） | ✅（转 PNG） | Pillow 仅解码 |
| ICO | ❌ 无（重写会改尺寸条目集合） | ✅（转 PNG） | Pillow 仅解码 |
| HEIC / HEIF | ❌ 无（无无损重写路径） | ✅（转 PNG / WebP） | `pillow-heif` 仅解码 |
| AVIF | ✅（需 `vendor/engines/avifenc.exe`，缺失时禁用） | ✅ | libavif 原生库 |
| JXL | ❌ 无（已是高压缩无损格式） | ✅ | `vendor/engines/cjxl.exe + djxl.exe`（libjxl） |

> **PSD / ICO / HEIC 为什么没有无损优化**：程序**不会**用「能写出来」冒充「无损」。
> - **PSD**：Pillow 没有 PSD 写入器，且任何重写都会压平图层结构；
> - **ICO**：Pillow 只暴露最大的一帧，重写会改变 ICONDIR 里的尺寸集合（多尺寸图标会丢图）；
> - **HEIC / HEIF**：没有可靠的无损重写路径（10/12 位 HEIC 会被静默截断成 8 位）。
>
> **JPEG → JXL 是转码而不是重编码**：cjxl 直接吃 JPEG 字节，jbrd 框保留原始
> 数据，djxl 能逐字节还原原 JPEG（EXIF/ICC/XMP 本就是 JPEG 字节的一部分）。
> 转换时内建还原校验：还原结果与输入逐字节不一致则拒绝产出。
> 注意：浏览器对 JXL 支持有限，看图工具需装 JXL 扩展或用 XnView/IrfanView 等。
>
> 这三种格式会被标记为「**不支持**」，**原文件一个字节都不会动**；
> 需要的话请用**格式转换**把它们导出成 PNG。

> **当前代码实际调用的是哪条实现**：
> PNG 走 **pyoxipng 轮子**（`engines/png.py` 里 `import oxipng`），
> WebP 走 **Pillow**（`engines/webp.py` 里 `save(..., lossless=True, exact=True)`），
> JPEG 走 **`vendor/engines/jpegtran.exe`**，GIF 走 **`vendor/engines/gifsicle.exe`**，
> AVIF 走 **`vendor/engines/avifenc.exe`**，
> JXL 转码走 **`vendor/engines/cjxl.exe` + `djxl.exe`**。
> `vendor/engines/oxipng.exe` 与 `vendor/engines/cwebp.exe` **当前没有被任何代码调用**
> （全仓 `grep cwebp` 零命中，`find_tool` 只用于 jpegtran / gifsicle / avifenc），
> 它们是**随包备用**：保留是为了将来切换到 CLI 实现或做离线兜底，合计约 2.2MB 死重。

### 关于 AVIF（重要）

**AVIF 的真无损必须依赖 libavif 的原生工具 `avifenc`（`avifenc --lossless`）。**
Pillow 自带的 AVIF 支持**没有**无损编码能力，用它只能产出有损文件。

- `vendor/engines/avifenc.exe` **存在** → UI 的 AVIF 选项启用，打包产物也会带上它；
- **缺失** → UI 里的 AVIF 选项自动**禁用**并标注「当前环境不可用」，
  程序**绝不会**用有损路径冒充无损输出 AVIF。

获取 `avifenc` 的方式：

1. 运行 `scripts/fetch_vendor.py` 下载并校验（需要能访问 libavif 发布页）；
2. 或者手动把 `avifenc.exe` 放进 `vendor/engines/`，程序会自动发现并启用 AVIF。

> `vendor/engines/*.exe` 不进版本库（见 `.gitignore`），首次使用需要执行下载脚本或手动放置。
> 2026-12-07 的构建产物已包含 `avifenc.exe`（libavif 1.4.2），AVIF 无损路径可用。

## 「无损」的确切含义

输出图片**解码后的像素与原图逐字节完全一致**（RGBA 四个通道的字节流完全相同）。
这是程序对每个文件实际校验出来的结论，不是估计值，也不是「视觉上看起来一样」。

具体保证：

- 引擎产出结果后，程序会重新解码原图与结果并逐字节比对；
- 校验不通过 → 该文件**保留原文件不动**，状态标记为失败；
- 同格式优化时，如果结果**不比原文件小**，也保留原文件不动；
- JPEG 走 libjpeg-turbo 的 `jpegtran`（只重排 Huffman/量化表，不重编码像素），
  禁止 Pillow 渐进式重编码这类会改变像素的做法；
- WebP 固定使用 `lossless=True, exact=True`；
- GIF 首选 `gifsicle`（Pillow 的 GIF 写出器在混合 P/RGB 帧模式时会丢帧），
  Pillow 回退路径必须逐帧 `seek(i)` + `copy()`。

> 只有**格式转换到 JPEG** 是有损的，UI 里已明确标注「JPEG（有损）」，
> 且该路径不做像素一致性校验。

### 元数据（EXIF / ICC / XMP）

像素一致不等于「文件看起来一样」：**EXIF 里的 Orientation 决定照片朝哪边摆，
ICC 决定颜色**。丢掉它们，用户看到的就是「照片方向反了 / 颜色变了」，
即使像素字节完全一致。

因此程序对元数据有明确要求：

- **同格式优化**：候选结果若丢失或改变了原始的 EXIF / ICC / XMP，**直接弃用该候选**；
- **TIFF 同格式优化**：DPI 等描述性标签原样保留，不会出现「打印尺寸变成 1 DPI」；
  Orientation 在 Pillow 解码时已烘焙进像素，重编码不再写回，避免查看器二次旋转；
- **JPEG**：优先用 `jpegtran -copy all` 保留标记，失败时回退到不复制标记的参数
  （此时元数据校验不通过，结果等同「保留原文件」）；
- **WebP / PNG / AVIF / JXL 转换**：显式透传 `exif` / `icc_profile` / `xmp`
  （PNG 的 XMP 写入标准 iTXt 块，JXL 写入容器元数据盒并在转换后回读校验）；
- **动画转 JPEG**：JPEG 承载不了动画，**只保留第一帧**，结果消息里会明确提示。

另外，**位深与尺寸也参与校验**：16 位图被截断成 8 位、或者 1×2 被写成 2×1
（像素字节数相同）都会被判定为不一致，不会被误报成「无损」。

## 使用

1. 双击 `LosslessCompressor.exe`。
2. 拖入图片，或点击「添加文件 / 添加文件夹」。
3. 选择输出模式（覆盖原文件 / 输出到新目录 / 覆盖并自动备份）与目标格式。
4. 点击「开始压缩」。
5. 双击任意行查看压缩前后对比。

三种输出策略：

| 策略 | 行为 |
|---|---|
| 覆盖原文件 | 直接原地替换原图 |
| 输出到新目录 | 结果写入指定目录，并**保留原目录结构**（同名文件不会互相覆盖） |
| 覆盖并自动备份 | 先把原图复制到同级 `_backup/` 目录，再覆盖 |

格式转换**不能**覆盖原文件，选了目标格式后程序会自动切换到「输出到新目录」。

## 已处理账本（断点续跑）

批量处理完成后，每个成功文件都会以「内容 SHA-256 + 配置指纹」记入账本：

- **重跑跳过**：再次批量相同文件（同配置）时直接跳过，不浪费算力
  （实测：13 个已处理文件重跑从 16s 降到 0.03s，几十万张规模的无效重算完全避免）；
- **断点续跑**：取消或崩溃后重启，未完成的文件继续处理，已完成的自动跳过；
- **自动失效**：文件内容被修改、或换了档位/目标格式/质量/输出目录，
  都会重新处理（配置指纹参与记账，更深的档位仍会重新尝试）；
- **目录模式防漏产**：跳过前会验证目标产物真实存在且内容一致，
  同内容重复文件在目录模式下各自产出，不会因内容命中而漏写；
- **安全写入**：账本为 JSONL 追加式，每完成一个文件落一行，崩溃最多丢最后一行；

账本位置：`%LOCALAPPDATA%\\LosslessCompressor\\processed_ledger.jsonl`
（可用环境变量 `LOSSLESS_COMPRESSOR_LEDGER` 重定向，删除文件即可重置）。

## 命令行模式（CLI）

与 GUI 共享同一流水线、限流口径与账本（GUI 压过的文件 CLI 自动跳过，反之亦然）：

```bat
:: 目录递归压缩到新目录，导出报告
LosslessCompressor.exe --cli D:\photos --mode to-directory --dst D:\out --report D:\out\report.md

:: JPEG 全部无损转码为 JXL（存量实测再省约 15%）
LosslessCompressor.exe --cli D:\photos --dst D:\out --target jxl

:: 覆盖原文件、禁用账本、4 线程
LosslessCompressor.exe --cli D:\photos --mode overwrite --no-ledger --threads 4
```

- 退出码：`0` = 全部成功/跳过；`1` = 至少一个失败；`2` = 参数错误（可被计划任务判断）
- 双击 exe 不会进入 CLI（会弹窗提示用法）；必须从命令行启动
- `--target` 只能配合 `--mode to-directory`（转换不能覆盖原文件，与 GUI 同规则）

## 系统要求

- Windows 10 / 11 x64
- 无需安装 Python（绿色版自带运行时）
- 整个 `dist/LosslessCompressor` 目录一起分发，**不要只拷 exe**
- 分发目录约 **128 MB**；构建时自动产出 7z 发布包约 **30 MB**
  （已裁掉软件 OpenGL 渲染器、未使用的 Qt 网络/图片插件、翻译文件与 vendor 死重）
- 对比参考：caesium 发布包 28.7MB、Krokiet 全后端 27.4MB——同量级

## 从源码运行

```powershell
# 1. 运行时依赖（国内镜像）
pip install -r requirements.txt -i https://mirrors.aliyun.com/pypi/simple/

# 2. 仅开发/打包时需要（pytest、pyinstaller 等）
pip install -r requirements-dev.txt -i https://mirrors.aliyun.com/pypi/simple/

# 3. 以可编辑模式安装本项目
pip install -e . --no-deps --no-build-isolation

# 4. 运行
python -m lossless_compressor.app
```

也可以直接 `python main.py`（`main.py` 是打包入口脚本，使用绝对导入）。

## 构建 exe

```powershell
cd D:\软件\图片压缩大师\LosslessCompressor
.\.venv\Scripts\python.exe -m PyInstaller build.spec --noconfirm --clean
```

产物：`dist/LosslessCompressor/LosslessCompressor.exe`
（`--onedir` + `--noconsole`，双击不会闪黑窗）。

外部引擎二进制通过 `build.spec` 的 `datas` 一起打进
`dist/LosslessCompressor/_internal/vendor/engines/`，其中
`jpeg62.dll` 与 `jpegtran.exe` 必须在同一目录。

> **缺 `vendor/engines` 时构建会直接失败**（`build.spec` 里显式检查并中止），
> 不会静默产出一个没有引擎的坏包。

## 打包产物自检（验收用）

打包产物内置**自检模式**：不开窗口，而是导入全部模块 → 离屏构造主窗口 →
用 vendor 里的 `jpegtran` / `oxipng` **真的压缩一张图** →
（`avifenc` 随包时）再做一次 **PNG → AVIF 转换与 AVIF 再优化** →
校验产物存在且非空、解码后像素与原图逐字节一致 → 打印结果 → 以**退出码 0** 结束。

**判据只认退出码**：`0` = 通过，非 `0` = 失败。

> ⚠️ 不能用 `& '...exe'; $LASTEXITCODE` 来取退出码：打包产物是 GUI 子系统
> （`console=False`），PowerShell 5.1 的 `&` 对 GUI 程序**不等待、也不设置 `$LASTEXITCODE`**，
> 取到的是空值，自检其实还在后台跑。必须用 `Start-Process -Wait`。

```powershell
$env:QT_QPA_PLATFORM='offscreen'
$env:LOSSLESS_COMPRESSOR_SELFTEST='1'
$env:LOSSLESS_COMPRESSOR_SELFTEST_REPORT="$env:TEMP\lc_selftest.log"
$p = Start-Process -FilePath '.\dist\LosslessCompressor\LosslessCompressor.exe' -PassThru -Wait `
     -RedirectStandardOutput "$env:TEMP\lc_out.txt" `
     -RedirectStandardError  "$env:TEMP\lc_err.txt"
Write-Output ("EXITCODE=" + $p.ExitCode)   # 0 = 通过
Get-Content "$env:TEMP\lc_out.txt"
Get-Content "$env:TEMP\lc_selftest.log"
```

可选环境变量：

| 变量 | 作用 |
|---|---|
| `LOSSLESS_COMPRESSOR_SELFTEST=1` | 开启自检模式（不开窗口，成功时退出码 0） |
| `LOSSLESS_COMPRESSOR_SELFTEST_REPORT=<路径>` | 自检输出（含失败时的 traceback）写到这个文件；默认 `%TEMP%\lossless_compressor_selftest.log` |
| `LOSSLESS_COMPRESSOR_SELFTEST_OUT=<目录>` | 自检压缩产物落到该目录，便于外部核对产物路径与大小 |

> 失败现场以**报告文件**为准：GUI 子系统下 `sys.stdout` / `sys.stderr` 可能为 `None`，
> stderr 判据在窗口模式下无法失败，所以不作为判据；自检会把完整输出与 traceback
> 写进报告文件，失败时读它即可。

## 自检

```powershell
# 端到端自检：混合目录批量处理，断言非图片未被触碰、格式只认魔数
.\.venv\Scripts\python.exe scripts\e2e_check.py

# 全量单元测试
.\.venv\Scripts\python.exe -m pytest tests -q --no-cov
```

## 许可

本项目是**自由/开源软件**，以 **GNU General Public License v3.0 or later**
（`GPL-3.0-or-later`）发布：

- 完整许可证文本：[`LICENSE`](LICENSE)
- 版权与授权声明：[`NOTICE`](NOTICE)
- 第三方组件清单与出处：[`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)
- GPL/LGPL 源码提供说明：[`SOURCE_OFFER.md`](SOURCE_OFFER.md)
- 规范与设计参考：[`docs/REFERENCES.md`](docs/REFERENCES.md)

选择 GPL-3.0-or-later 的原因：发布包内含 `gifsicle` 与 `x265`（均为
GPL-2.0-or-later），以及 Qt/PySide6、libheif、libde265（LGPL-3.0）。
把本项目整体置于 GPL-3.0-or-later，可以最清晰地满足这些组件的兼容性与
源码分发义务；同时仍允许任何人自由使用、修改和再分发。

> 本项目不是收费软件。发布包中的第三方二进制、动态库与源码均按各自
> 许可证分发；本项目代码不包含从这些项目复制的源码。

## 许可与第三方组件

完整的组件版本、许可证、上游源码地址与许可证全文索引见
[`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)。下面只列运行时关键组件。

### Python 依赖

| 组件 | 许可 | 用途 |
|---|---|---|
| PySide6-Essentials 6.12.1 | LGPL-3.0 | 界面 |
| Pillow 13.0.0 | MIT-CMU | 编解码 |
| pyoxipng 9.1.1 (oxipng) | MIT | PNG 无损优化 |
| mozjpeg-lossless-optimization 1.3.3 | **BSD-3-Clause** | JPEG 无损优化（**可选**回退路径） |
| pillow-heif 1.9.0 | **BSD-3-Clause**（二进制轮子整体 GPL-2.0） | HEIC/HEIF 解码 |
| PyInstaller 6.22.3 | GPL-2.0-or-later WITH Bootloader-exception | 打包与启动器 |
| CPython 3.12.10 | PSF-2.0 | Python 运行时 |
| OpenSSL 3.0.16 | Apache-2.0 | CPython TLS 依赖 |

### 随包分发的第三方二进制（`vendor/engines/`）

| 组件 | 版本 | 许可 | 上游源码 | 当前是否被调用 |
|---|---|---|---|---|
| `jpegtran.exe` + `jpeg62.dll` | libjpeg-turbo 3.2.1 | IJG + BSD-3-Clause | <https://github.com/libjpeg-turbo/libjpeg-turbo/tree/3.2.1> | ✅ 在用 |
| `gifsicle.exe` | 1.93 | **GPL-2.0-or-later** | <https://github.com/kohler/gifsicle/tree/v1.93> | ✅ 在用 |
| `avifenc.exe` | libavif 1.4.2 | **BSD-2-Clause** | <https://github.com/AOMediaCodec/libavif/tree/v1.4.2> | ✅ 在用 |
| `cjxl.exe` + `djxl.exe` | libjxl 0.13.0 | BSD-3-Clause | <https://github.com/libjxl/libjxl/tree/v0.13.0> | ✅ 在用 |

> `avifenc.exe --version` 显示其内含 libaom 3.14.1、dav1d 1.5.3、libyuv；
> 对应许可证与源码地址见 `THIRD_PARTY_NOTICES.md`。
>
> **GPL/LGPL 源码义务已处理**：发布包 `source/` 目录直接附带 Gifsicle 1.93、
> x265 4.3、libheif 1.23.7、libde265 1.1.3 的上游源码归档；
> Qt/PySide6 的源码获取方式与三年书面承诺见 `SOURCE_OFFER.md`。
>
> 未使用的 `oxipng.exe`、`cwebp.exe` 不再打入发布包，减少不必要的
> 许可证与攻击面。

### 随包分发的原生库（`dist/LosslessCompressor/_internal/`）

| 文件 | 许可 | 来源 |
|---|---|---|
| `libx265-*.dll`（x265 4.3） | **GPL-2.0-or-later**（另有商业许可） | pillow-heif 二进制轮子；源码见 `source/x265-4.3.tar.gz` |
| `libheif-*.dll`（1.23.7） | LGPL-3.0 | pillow-heif 二进制轮子；源码见 `source/libheif-1.23.7.tar.gz` |
| `libde265-*.dll`（1.1.3） | LGPL-3.0 | pillow-heif 二进制轮子；源码见 `source/libde265-1.1.3.tar.gz` |
| `libstdc++-6-*.dll`、`libgcc_s_seh-1-*.dll` | GPL-3.0-with-GCC-exception | MinGW-w64 运行时 |
| `libwinpthread-1-*.dll` | MIT / BSD | MinGW-w64 运行时 |
| `libcrypto-3.dll`、`libssl-3.dll` | Apache-2.0 | CPython 3.12 运行时 |
| `libffi-8.dll` | MIT | CPython 3.12 运行时 |
| `python3.dll`、`python312.dll` | PSF-2.0 | CPython 3.12.10 |
| `VCRUNTIME140*.dll` | Microsoft 可再分发运行时 | PyInstaller |
| `_internal/PySide6/` | LGPL-3.0 | PySide6-Essentials 6.12.1 |

> pillow-heif 轮子自带的 `LICENSES_bundled.txt` 明确写明：
> “License for pillow-heif binary wheels: **GPLv2**, due to base library licenses.”
> 原因是它依赖 **x265（GPLv2）**。本项目已按 GPL/LGPL 要求提供源码与许可证文本。

### 校验值清单

- 外部引擎二进制：源码仓库内 `vendor/SHA256SUMS`。
- GPL/LGPL 对应源码归档：发布包内 `source/SHA256SUMS`（仓库内为
  `vendor/source/SHA256SUMS`）。
- 发布包 `.7z` 的 SHA-256 由发布页另行公布。

发布包根目录还包含 `LICENSE`、`NOTICE`、`THIRD_PARTY_NOTICES.md`、
`SOURCE_OFFER.md`、`REFERENCES.md`、`licenses/` 与 `source/`，可直接随
`LosslessCompressor/` 目录一起分发。

## 项目结构

```
src/lossless_compressor/
  core/       探测 -> 优化/转换 -> 校验 -> 落盘 的流水线
  engines/    各格式的无损引擎
  ui/         PySide6 界面
main.py       PyInstaller 打包入口（绝对导入）+ 自检模式
build.spec    PyInstaller 配置
scripts/      vendor 收集/下载脚本与端到端自检
```