# 无损图片压缩大师 — 设计文档

日期：2026-12-06　状态：待用户评审

---

## 1. 目标与定位

开发一个 Windows 桌面小工具，批量对**所有主流图片格式**做**像素级无损**压缩：

- 解码后重编码，输出与输入的解码像素**完全一致**（可验证，非口号）。
- 只识别真正的图片文件，不对非图片误识别、误处理（用户明确要求）。
- 双击即用的绿色单文件 exe，无安装、无 Python 环境依赖。

对标：Pixzip、Caesium Image Compressor、瑞影无损图片压缩大师、Squoosh、rimage。

## 2. 已确认的关键决策

| 项 | 决策 | 依据 |
|---|---|---|
| 无损口径 | 像素级无损（解码像素完全一致） | 用户确认 |
| 技术栈 | Python 3.12 + PySide6 + PyInstaller | 用户确认 |
| 后端 | 捆绑官方 CLI 二进制 + PyPI 原生 wheel | 用户确认 |
| 功能 | 批量拖拽、递归、进度条、前后对比、三种输出策略、格式转换 | 用户确认 |
| 附加约束 | 只处理图片类文件，非图片必须跳过 | 用户明确补充 |

## 3. 竞品调研结论（GitHub / 官方仓库）

| 项目 | 许可 | 语言 | 借鉴点 |
|---|---|---|---|
| rimage (github.com/SalOne22/rimage) | Apache-2.0 | Rust | 425星。**codecs/ + operations/ + cli/pipeline.rs 三层分离**，编解码器与操作（resize/quantize/icc）解耦——直接采用此架构 |
| pixo (github.com/ShabbirHasan1/pixo) | MIT | Rust | 零依赖、159KB WASM。核心算法（DEFLATE/Huffman/LZ77）文档化极高，适合作为算法正确性参考实现 |
| oxipng (github.com/shssoichiro/oxipng) | MIT | Rust | 4357星。多线程 PNG 无损优化器，**本项目 PNG 引擎底座** |
| mozjpeg (github.com/mozilla/mozjpeg) | BSD类 | C | 5751星。JPEG 无损变换（jpegtran）与渐进式重编码的权威实现 |
| libwebp (github.com/webmproject/libwebp) | BSD-3 | C | WebP 无损编码（VP8L）参考实现 |
| av1gpu (github.com/maddog107/av1gpu) | BSD-2 | C+CUDA | **GPU 编码可行性证据**：AVIF 编码比 libaom 快约 9 倍，同体积 |

### 3.1 架构借鉴：rimage 的三层分离

```
src/
  codecs/       每格式一模块：avif/ mozjpeg/ oxipng/ svg/ tiff/ webp/
  operations/   与格式无关的操作：resize/ quantize/ icc/
  cli/pipeline.rs  编排：输入 -> 解码 -> 操作 -> 编码 -> 输出
```

本项目对应：

```
src/lossless_compressor/
  core/
    detect.py      魔数嗅探（格式判定）
    pipeline.py    编排：探测 -> 引擎优化 -> 校验 -> 落盘
    verify.py      像素一致性校验（核心可信度机制）
    output.py      输出策略：覆盖/新目录/备份
    metadata.py    EXIF/ICC/动画保留
  engines/
    base.py        Engine 抽象
    png.py  jpeg.py  gif.py  webp.py  avif.py  bmp.py  tiff.py  heif.py
  ui/
    main_window.py  table.py  preview.py  worker.py
```

### 3.2 GPU 加速的诚实结论

**结论：GPU 加速对本项目价值有限，不作为主路线，但保留一个明确的可选增强点。**

技术依据：

1. **无损压缩的瓶颈是串行熵编码搜索，不是并行像素运算。**
   PNG 的 DEFLATE、WebP 的 VP8L、JPEG 的 Huffman 表优化，本质是**串行依赖的搜索过程**（前一个决策影响后一个决策），无法像卷积/矩阵运算那样切块并行。GPU 擅长的恰好是后者。

2. **实测数据（本机 i7-12700H，14核20线程）：**
   - oxipng libdeflater level=4：600x600 PNG -> 8435 字节，**0.31 秒**
   - oxipng zopfli(15) level=4：600x600 PNG -> 8227 字节，**47.55 秒**
   - 即 Zopfli 只多省 **2.5%**，耗时 **150 倍**。这正是为什么 Zopfli 属于慢档而非默认档。

3. **nvJPEG 是有损编码器**，不提供无损 JPEG 变换（jpegtran 类的 Huffman/渐进式重排），因此**无法用 GPU 替代 mozjpeg**。

4. **可用的 GPU 增益点只有一个：AVIF 有损编码。**
   av1gpu 证明 CUDA 编码器在同体积下比 libaom 快约 9 倍。
   但本项目定位无损，而 Pillow 的 AVIF `lossless=True` 实测**不生效**（与有损输出字节完全相同），说明底层未暴露无损开关。
   结论：AVIF 真无损需走 `avifenc --lossless`（libavif 官方 CLI，Apache-2.0，Windows 发行包已确认存在：AOMediaCodec/libavif v1.4.2 windows-artifacts.zip 15.1MB）。

**因此 GPU 定位为「可选加速开关」，仅作用于 AVIF 编码路径，且在无 NVIDIA 显卡时自动降级。**

## 4. 格式支持矩阵（实测确定）

| 格式 | 识别 | 无损优化方式 | 引擎来源 | 实测结论 |
|---|---|---|---|---|
| PNG | 魔数 | oxipng 重编码（多线程+SIMD） | pyoxipng wheel | 通过，像素一致，收益显著 |
| JPEG | 魔数 | mozjpeg 渐进式 + Huffman 优化 | mozjpeg-lossless-optimization wheel | 通过，像素一致，实测总收益 10.6% |
| GIF | 魔数 | Pillow optimize（LZW 重排） | Pillow | 通过，像素一致（需保留原调色板） |
| WebP | RIFF/WEBP | Pillow lossless+exact | Pillow | 通过，**必须 exact=True**，否则像素不一致 |
| BMP | BM | 重编码（压缩布局） | Pillow | 通过，无损 |
| TIFF | II*/MM* | 重编码（去冗余标签） | Pillow | 通过，无损 |
| AVIF | ftyp brand | libavif avifenc --lossless | 官方 CLI | 注意：必须 CLI，Pillow 不行 |
| HEIC/HEIF | ftyp brand | 解码后转 PNG/WebP | pillow-heif wheel | 通过，可读可转 |
| SVG | XML 文本 | 文本级压缩 | zlib | 通过，无损 |
| PSD/JP2/J2K | 魔数 | 解码后重编码 | Pillow/imagecodecs | 待验证 |

### 4.1 实测发现的关键坑（必须写进实现）

1. **WebP 无损必须 `exact=True`。**
   实测：`save(lossless=True)` 不加 exact -> 像素不一致；加 `exact=True` -> 一致。
   原因：不加 exact 时 libwebp 会清零完全透明像素下的 RGB 值（视觉无损但字节不等）。

2. **AVIF 的 `lossless=True` 在 Pillow 13.0.0 中无效。**
   实测：有损与「无损」输出字节数完全相同（11608 == 11608），像素均不一致。必须用 libavif CLI。

3. **AVIF 魔数检测不能硬编码 box 长度。**
   实测首版按固定长度 magic 匹配失败，正确做法是检查 `head[4:8] == b"ftyp"` 再读 `head[8:12]` 的 brand。

4. **JPEG 优化必须「渐进式重编码 + 无损变换」两步**，单做 Huffman 优化收益有限。
   实测：baseline 363923 -> progressive 335497（-7.81%）-> +mozjpeg-opt 325087（累计 -10.6%），全程像素一致。

5. **pyoxipng 的导入名是 `oxipng`，不是 `pyoxipng`。** 实测踩过。

## 5. 核心机制：像素一致性校验（可信度核心）

这是与「只显示节省百分比」的竞品的根本区别。**每个文件处理完必须自证无损。**

```
optimize(input) -> bytes
  1. decode(input)  -> pixels_ref
  2. encode(pixels_ref) -> bytes
  3. decode(bytes) -> pixels_out
  4. assert pixels_ref == pixels_out   # 逐字节比对
  5. 校验通过才允许落盘；否则丢弃结果，标记「未通过校验」
```

- 比对方式：`Image.tobytes()` 全通道字节序列比对，比 `ImageChops.difference` 更快更严格。
- 对带调色板的 GIF，比对的是**调色板索引映射后的像素**，不是文件字节。
- 对动画格式（GIF/WebP/APNG），需逐帧比对且帧数、帧时长也必须一致。

任何一步失败 -> **保留原文件不动**，UI 上红色标记原因。这是绝不损坏用户文件的底线。

## 6. 格式识别（用户明确要求的防误处理）

**只用扩展名判断会出错**（改扩展名的假图片、伪装成 .png 的文本）。采用**魔数嗅探**：

```
PNG   89 50 4E 47 0D 0A 1A 0A
JPEG  FF D8 FF
GIF   "GIF87a" / "GIF89a"
BMP   "BM"
TIFF  "II*\0" / "MM\0*"
WebP  "RIFF"...."WEBP"
AVIF/HEIF  offset 4 = "ftyp"，再读 offset 8 的 brand
PSD   "8BPS"
SVG   前 256 字节含 "<svg" 或 XML 声明
```

实测通过率 12/12，包括：
- `fake.png`（实为文本）-> 正确拒绝
- `fake.jpg`（实为 PNG 改扩展名）-> 正确识别为 PNG
- `doc.txt` / `archive.zip` / `script.exe` -> 全部正确拒绝

**规则**：魔数是唯一判据。扩展名仅用于默认输出命名提示，不参与是否处理的决策。非图片文件在 UI 中标记为「已跳过（非图片）」，绝不进入压缩流程。

## 7. 功能规格

### 7.1 主界面
- 顶部工具条：添加文件 / 添加文件夹 / 开始压缩 / 停止 / 清空列表 / 设置
- 文件表格列：文件名 | 格式 | 原始大小 | 压缩后大小 | 节省 | 状态 | 耗时
- 双击行 -> 打开对比预览窗（滑块对比原图与结果图，显示像素校验状态）
- 底部：总进度条 + 总体统计（处理 N 个，成功 M 个，节省 X MB / Y%）
- 状态栏：当前活动引擎、线程数

### 7.2 输入
- 拖拽文件/文件夹到窗口
- 文件夹递归扫描（可开关）
- 导入阶段即用魔数筛选，非图片打上「跳过」标记并灰显

### 7.3 输出策略（三选一）
1. **覆盖原文件**（默认关闭，启用时先校验可写）
2. **输出到指定目录**（保留原目录结构）
3. **覆盖 + 自动备份**（原文件存入 `_backup/`）

安全规则：写入采用「临时文件 + 原子重命名」，中途失败不会留下半截文件。

### 7.4 格式转换
- 输出格式可选：保持原格式 / PNG / WebP / AVIF / JPEG
- **转换到 JPEG 一定是有损**，UI 必须明确标注「有损」并提示
- 转换到 AVIF 走 libavif CLI 保证真无损
- WebP 转换强制 `lossless=True, exact=True`

### 7.5 压缩档位

| 档位 | PNG | JPEG | 说明 |
|---|---|---|---|
| 快速 | oxipng level=1-2 | 渐进式重编码 | 默认，快 |
| 标准 | oxipng level=3-4 | 渐进式 + Huffman 优化 | 默认推荐 |
| 极致 | oxipng level=6 + zopfli | 渐进式 + Huffman 优化 | 慢 150 倍，仅 PNG 多省约 2.5% |

实测依据：zopfli 47.55s vs libdeflater 0.31s，字节 8227 vs 8435。

## 8. 并发模型

- `QThreadPool` + `QRunnable`，线程数 = `min(8, CPU逻辑核数 - 1)`。
- 引擎调用注意：
  - oxipng（pyoxipng）：**内部已多线程**，再叠加线程池会过度订阅 -> PNG 任务限流 CPU/4。
  - mozjpeg wheel：单线程 -> 可满并发。
- 每个引擎封装成独立 worker，失败隔离到单个文件，不影响批次。

## 9. 依赖清单

### PyPI wheels（实测可装）

| 包 | 版本 | 用途 |
|---|---|---|
| PySide6-Essentials | 6.12.1 | GUI（实测 QApplication/Table/Thread/拖拽全通） |
| Pillow | 13.0.0 | 编解码基座 |
| pyoxipng | 9.1.1 | PNG 无损优化（**模块名是 `oxipng`**） |
| mozjpeg-lossless-optimization | 1.3.3 | JPEG 无损优化 |
| pillow-heif | 1.9.0 | HEIF/HEIC 解码 |
| pyinstaller | 6.22.3 | 打包 |

### 官方 CLI 二进制（捆绑进 vendor/）

| 工具 | 来源 | 许可 | 用途 |
|---|---|---|---|
| avifenc | AOMediaCodec/libavif v1.4.2 windows-artifacts.zip (15.1MB) | Apache-2.0 | AVIF 真无损 |
| oxipng.exe（可选） | oxipng v10.2.1 x86_64-pc-windows-msvc.zip (0.5MB) | MIT | 高阶 PNG 档位（wheel 已够用，二选一） |
| gifsicle（可选） | giflib | GPL | GIF 深度优化，**GPL 注意，谨慎捆绑** |

### 网络现实（重要）
- pypi.org 直连在本机**超时**（pip 安装失败）；aliyun 镜像 **13.1 MB/s** 正常。
  -> 构建脚本必须默认使用 `https://mirrors.aliyun.com/pypi/simple/`。
- GitHub Release 资产直连**极慢/超时**（oxipng 下载 120s 未完成）。
  -> vendor 二进制应预先下载到本地，或用 CDN 镜像；构建时优先用已缓存文件。

## 10. 打包方案

- PyInstaller，`--onedir` 优先（启动快、误报少），产物目录整体 zip 交付。
- 若必须单文件：`--onefile` + `--noupx`，实测启动约 3-6 秒。
- 排除：`tkinter`、`matplotlib`、`pytest` 等未用模块以控体积。
- 目标体积：GUI + wheels + vendor 约 120-180MB（PySide6-Essentials 运行时占 208MB，需 PyInstaller 裁剪）。
- 无控制台窗口：`--noconsole`。
- 图标：自制 .ico。

## 11. 测试策略

### 单元测试
- `detect.py`：12 条魔数样本（含 3 个伪装文件）全部断言通过。
- `verify.py`：对每种格式构造「应一致」与「应不一致」两组样本。
- 各引擎：往返像素一致性。

### 集成测试
- 混合目录（图片 + 非图片 + 伪装文件）批量处理，断言非图片未被触碰（mtime + hash 不变）。

### 回归基准
- 固定测试图集（各格式各若干），记录压缩后字节数作为基线，防止引擎升级导致回退。

## 12. 实施阶段

### 阶段 1：核心引擎（无 GUI）
```
detect.py -> verify.py -> engines/{png,jpeg,gif,webp}.py
```
验收：命令行批量处理测试图集，每格式像素校验通过，记录节省率。

### 阶段 2：编排与输出
```
pipeline.py -> output.py -> metadata.py
```
验收：三种输出策略各自正确；原子写入；失败不损坏原文件。

### 阶段 3：GUI
```
main_window.py -> table.py -> worker.py -> preview.py
```
验收：拖拽、递归、进度、取消、对比预览全部可用。

### 阶段 4：格式转换与高级格式
```
avif.py (CLI) -> heif.py -> svg.py -> tiff.py
```
验收：AVIF 真无损验证通过；HEIC/HEIF 可转。

### 阶段 5：打包与发布
```
build.spec -> vendor 下载脚本 -> exe 产物
```
验收：干净机器（无 Python）双击运行；体积与启动时间达标。

## 13. 风险与对策

| 风险 | 影响 | 对策 |
|---|---|---|
| PyPI 国际线路不稳 | 构建失败 | 已实测阿里云镜像可用，构建脚本固化镜像源 |
| GitHub Release 下载超时 | vendor 缺失 | 预下载入库；构建时校验哈希 |
| Pillow WebP 像素不一致 | **数据损坏** | 强制 `exact=True`，且由 verify.py 兜底 |
| Pillow AVIF 无损无效 | 转换名不副实 | AVIF 走 avifenc CLI，verify.py 兜底 |
| pyoxipng 过度订阅 | 大批量时卡死 | PNG 任务限流 CPU/4 |
| zopfli 极慢 | 用户以为卡死 | 极致档明确标注耗时警告，默认不用 |
| PyInstaller 体积膨胀 | 交付不便 | onedir + 排除清单 |
| GIF 调色板丢失 | 动画变色 | 保留原调色板，verify 逐帧校验 |

## 14. 明确不做（YAGNI）

- AI/神经网络压缩（推理成本高、收益不确定）
- 自研编解码器（pixo 证明可行但工作量巨大，且无必要）
- GPU 通用加速（瓶颈是串行熵编码，收益为负）——仅保留 AVIF 可选 CUDA 路径
- 云端处理（隐私与复杂度）
- 视频压缩（超出「图片」范畴）
- 插件系统（YAGNI）