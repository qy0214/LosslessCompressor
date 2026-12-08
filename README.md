# 无损图片压缩大师

Windows 批量图片无损压缩与格式转换工具。每个输出文件都会重新解码并与原图逐像素比对，完全一致才算成功；不一致就保留原文件，绝不拿有损结果冒充无损。

[下载最新发布版](https://github.com/qy0214/LosslessCompressor/releases/latest) · [问题反馈](https://github.com/qy0214/LosslessCompressor/issues) · [GPL-3.0](LICENSE)

## 实测压缩率与速度

测试环境：Intel i7-12700H（14 核 / 20 线程）、32 GB 内存、Windows 11、本机打包版（2026-12-07 构建，含 P0/P1 优化）。默认档位 2，输出到独立目录，关闭账本，耗时为包含程序启动的端到端时间（3 次中位数）。

样本为 Windows 11 内置壁纸 8 张（真实照片，已被微软压缩过，因此 JPEG 同格式收益偏保守）。

| 任务 | 原始体积 | 输出体积 | 体积节省 | 耗时 | 速度 |
|---|---:|---:|---:|---:|---:|
| JPEG 同格式无损优化 | 2.32 MB | 2.24 MB | **3.20%** | 1.04 s | 2.23 MB/s |
| PNG 同格式无损优化 | 9.86 MB | 8.95 MB | **9.23%** | 8.06 s | 1.22 MB/s |
| JPEG → JPEG XL 无损转码 | 2.32 MB | 1.86 MB | **19.83%** | 1.05 s | 2.21 MB/s |
| PNG → JPEG XL 无损转换 | 9.86 MB | 5.97 MB | **39.45%** | 3.13 s | 3.15 MB/s |
| 24MP JPEG 同格式优化（100 张） | 169 MB | 153 MB | **9.60%** | 32.3 s | 5.23 MB/s |

> 最后一行是真实高分辨率图库批量测试（100 张、约 24MP/张，P0 优化后）。按同样速度推算，8,467 张同类 JPEG 约需 **46 分钟**，可节省约 **1.5 GB**。优化记录与后续计划见 [`docs/OPTIMIZATION_PLAN.md`](docs/OPTIMIZATION_PLAN.md)。

> 同格式优化保持原格式；JXL 两行是格式转换。JXL 的还原校验通过 `djxl` 完成，JPEG → JXL 可逐字节还原原 JPEG。最高档位 6 对 PNG 可再提高到约 13.3%，但 8 张图耗时约 10 分钟，适合离线批处理。

测试方法、逐文件数据与限制说明见 [`docs/BENCHMARK.md`](docs/BENCHMARK.md)。

## 功能

- **像素级无损校验**：逐文件重新解码比对，支持位深与尺寸校验；校验失败保留原图。
- **同格式无损优化**：PNG、JPEG、GIF、WebP、BMP、TIFF、AVIF。
- **格式转换**：PNG、WebP、JPEG、AVIF、JPEG XL；PSD / ICO / HEIC 可转为 PNG。
- **元数据保留**：EXIF、ICC、XMP 全程透传，TIFF 保留 DPI 等标签。
- **三种输出模式**：覆盖原文件、输出到新目录（保留目录结构）、覆盖前自动备份。
- **断点续跑**：按内容哈希与配置记录账本，重复批次与中断任务自动跳过已完成文件。
- **批量与命令行**：GUI 支持拖拽与文件夹递归；CLI 可挂计划任务无人值守。
- **失败可见**：逐文件状态、耗时、节省比例，可导出 Markdown 批次报告。

## 支持的格式

| 格式 | 无损优化 | 转换目标 |
|---|---|---|
| PNG | ✅ | ✅ |
| JPEG | ✅ mozjpeg | ✅ |
| GIF | ✅ gifsicle | — |
| WebP | ✅ | ✅ |
| BMP / TIFF | ✅ | — |
| AVIF | ✅ avifenc | ✅ |
| JPEG XL | — | ✅ |
| PSD / ICO / HEIC | —（不做假无损） | ✅ 转 PNG |

细节说明：PSD 重写会压平图层，ICO 重写会改变尺寸集合，HEIC 存在 8/10/12 位截断风险，因此这三种只提供转换，不做同格式“无损优化”。

## 快速开始

1. 从 [Releases](https://github.com/qy0214/LosslessCompressor/releases/latest) 下载 `LosslessCompressor_*.7z` 并解压。
2. 双击 `LosslessCompressor.exe`，拖入图片或文件夹。
3. 选择输出模式与目标格式，点击「开始压缩」。
4. 双击任意行查看压缩前后对比；可导出批次报告。

### 命令行

```bat
:: 递归压缩到新目录并导出报告
LosslessCompressor.exe --cli D:\photos --mode to-directory --dst D:\out --report D:\out\report.md

:: JPEG 批量无损转 JXL
LosslessCompressor.exe --cli D:\photos --dst D:\out --target jxl

:: 原地覆盖，禁用账本，8 线程
LosslessCompressor.exe --cli D:\photos --mode overwrite --no-ledger --threads 8
```

退出码：`0` 全部成功或跳过，`1` 至少一个失败，`2` 参数错误。

## 系统要求

- Windows 10 / 11 x64
- 无需安装 Python 或运行库，发布包自带运行时

## 版本迭代

- **v1.0.3（2026-12-08）**
  - 修复「压缩中途闪退」：mozjpeg 的 C 扩展遇到截断/损坏 JPEG 会直接 `exit()`，
    现改为在独立子进程池中执行，子进程崩溃只影响当前文件（回退 jpegtran 或原样保留），
    主程序不再消失；
  - 添加文件夹扫描提速约 **5×**（132,132 个文件 159 s → 32 s，约 4,110 文件/s），
    几十万张图片的目录从约 10 分钟降到约 2 分钟；
  - 新增运行日志与 `crash.log`（未捕获异常、工作线程异常、致命错误都有现场）；
  - 关闭窗口时先停止并等待正在写盘的文件完成，避免留下半截输出；
  - 自动清理长期未使用的输出锁文件。
- **v1.0.2（2026-12-07）**
  - 添加文件夹时自动忽略非图片文件，不再把几万个无关文件塞进列表；
  - 扫描结果分批入表、固定初始列宽，修复几万张图片时添加文件夹卡死的问题；
  - 状态栏显示扫描进度与忽略数量。
- **v1.0.1（2026-12-07）**
  - JPEG 批量优化提速 **2.56×**（100 张 24MP：82.7 s → 32.3 s），压缩率保持 9.60%；
  - PNG 默认档提速 **1.63×**（13.14 s → 8.06 s），新增档位 1 快速模式；
  - 修复 mozjpeg 丢失 EXIF / ICC / XMP 的问题；
  - 完成 500 张真实图库验证：500/500 成功、0 失败、元数据 0 丢失。
- **v1.0.0（2026-12-07）**：首个开源版本，GPL-3.0-or-later；支持 PNG / JPEG / GIF / WebP / BMP / TIFF / AVIF 无损优化，以及 PNG / WebP / JPEG / AVIF / JPEG XL 格式转换。

## 许可证与出处

本项目是免费开源软件，以 **GPL-3.0-or-later** 发布：

- [LICENSE](LICENSE) · [NOTICE](NOTICE)
- [第三方组件与许可证清单](THIRD_PARTY_NOTICES.md)
- [GPL/LGPL 源码提供说明](SOURCE_OFFER.md)（发布包内附完整源码归档）
- [规范与设计参考出处](docs/REFERENCES.md)

发布包内含 Gifsicle（GPL-2.0-or-later）、x265（GPL-2.0-or-later）、Qt/PySide6、libheif、libde265（LGPL-3.0）等组件。完整许可证文本在 `licenses/`，对应源码在 `source/`。

> This software is based in part on the work of the Independent JPEG Group.
