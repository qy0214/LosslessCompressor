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
- **格式转换**：PNG、WebP、JPEG、AVIF。
- **拖拽导入**，支持文件夹递归导入。
- **PNG 任务并发**上限为 `max(1, CPU 逻辑核数 // 4)`，避免把机器压满。
- JPEG 优先用 libjpeg-turbo `jpegtran`；mozjpeg 只是**可选**回退，
  它缺席时不影响程序启动与 jpegtran 主路径。

## 支持的格式

| 格式 | 无损优化 | 转换目标 | 依赖 |
|---|---|---|---|
| PNG | ✅ oxipng | ✅ | `pyoxipng` |
| JPEG | ✅ jpegtran | ✅（目标） | `vendor/engines/jpegtran.exe`（libjpeg-turbo） |
| GIF | ✅ gifsicle | — | `vendor/engines/gifsicle.exe` |
| WebP | ✅（`lossless=True, exact=True`） | ✅ | Pillow |
| BMP | ✅ | — | Pillow |
| TIFF | ✅ | — | Pillow |
| PSD | ✅ | — | Pillow |
| ICO | ✅ | — | Pillow |
| HEIC / HEIF | ✅ | — | `pillow-heif` |
| AVIF | ✅（需 `vendor/engines/avifenc.exe`，缺失时禁用） | ✅ | libavif 原生库 |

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
> 2026-12-06 的构建产物已包含 `avifenc.exe`（libavif 1.4.2），AVIF 无损路径可用。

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

## 系统要求

- Windows 10 / 11 x64
- 无需安装 Python（绿色版自带运行时）
- 整个 `dist/LosslessCompressor` 目录一起分发，**不要只拷 exe**

## 从源码运行

```powershell
# 1. 依赖（国内镜像）
pip install -r requirements.txt -i https://mirrors.aliyun.com/pypi/simple/

# 2. 以可编辑模式安装本项目
pip install -e . --no-deps --no-build-isolation

# 3. 运行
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

## 打包产物自检（验收用）

打包产物内置**自检模式**：不开窗口，而是导入全部模块 → 离屏构造主窗口 →
用 vendor 里的 `jpegtran` / `oxipng` **真的压缩一张图** → 校验产物存在且非空、
解码后像素与原图逐字节一致 → 打印结果并以**退出码 0** 结束。

```powershell
$env:QT_QPA_PLATFORM='offscreen'
$env:LOSSLESS_COMPRESSOR_SELFTEST='1'
& 'dist\LosslessCompressor\LosslessCompressor.exe'
Write-Output ("EXITCODE=" + $LASTEXITCODE)
```

可选环境变量：

| 变量 | 作用 |
|---|---|
| `LOSSLESS_COMPRESSOR_SELFTEST=1` | 开启自检模式（不开窗口，成功时退出码 0） |
| `LOSSLESS_COMPRESSOR_SELFTEST_REPORT=<路径>` | 自检输出同时追加到该文件 |
| `LOSSLESS_COMPRESSOR_SELFTEST_OUT=<目录>` | 自检压缩产物落到该目录，便于外部核对 |

判定标准：**退出码为 0**，且 **stderr 里没有 `Traceback` / `ModuleNotFoundError`**。
> 只看「进程还活着」不算通过：崩溃时窗口模式会弹错误对话框，进程并不会退出。

## 自检

```powershell
# 端到端自检：混合目录批量处理，断言非图片未被触碰、格式只认魔数
.\.venv\Scripts\python.exe scripts\e2e_check.py

# 全量单元测试
.\.venv\Scripts\python.exe -m pytest tests -q --no-cov
```

## 许可与第三方组件

### Python 依赖

| 组件 | 许可 | 用途 |
|---|---|---|
| PySide6-Essentials | LGPL-3.0 | 界面 |
| Pillow | MIT-CMU | 编解码 |
| pyoxipng (oxipng) | MIT | PNG 无损优化 |
| mozjpeg-lossless-optimization | BSD-2 | JPEG 无损优化（**可选**回退路径，缺失时只用 jpegtran 主路径） |
| pillow-heif | MIT | HEIC/HEIF 解码 |
| libavif (avifenc) | Apache-2.0 | AVIF 真无损（`vendor/engines/avifenc.exe`，缺失时禁用） |
| PyInstaller | GPL-2.0-or-later（仅构建期使用，不随包分发） | 打包 |

### 随包分发的第三方二进制（`vendor/engines/`）

| 组件 | 许可 | 用途 |
|---|---|---|
| libjpeg-turbo（`jpegtran.exe` + `jpeg62.dll`） | BSD-3-Clause / IJG 双许可 | JPEG 无损优化 |
| oxipng（`oxipng.exe`） | MIT / Apache-2.0 | PNG 无损优化 |
| gifsicle（`gifsicle.exe`） | **GPL-2.0-or-later** | GIF 无损优化 |
| libwebp（`cwebp.exe`） | BSD-3-Clause | WebP 编码 |
| libavif（`avifenc.exe`） | Apache-2.0 | AVIF 真无损（缺失时该格式禁用） |

> ⚠️ **gifsicle 是 GPL-2.0-or-later**，随包分发会触发 GPL 的分发义务
> （例如提供 gifsicle 对应源码与完整许可证文本）。
> 商业分发前请确认合规方案（例如改用兼容许可的替代实现，或替换 GIF 引擎）。

各二进制的校验值记录在 `vendor/SHA256SUMS`。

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