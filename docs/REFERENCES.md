# 规范、协议与设计参考出处

本文件记录 LosslessCompressor 在实现中依据的公开规范，以及设计阶段参考过的
开源项目。**本项目没有复制这些项目的源代码**；与第三方程序/库的代码关系
只有「导入依赖」「独立进程调用」或「动态链接」，第三方许可证与源码见
[`THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md) 和
[`SOURCE_OFFER.md`](../SOURCE_OFFER.md)。

## 1. 代码位置与对应规范

| 代码位置 | 依据的公开规范 | 说明 |
|---|---|---|
| `src/lossless_compressor/core/detect.py` | 各格式魔数定义（见下表） | 只读文件头判定格式，不依赖扩展名 |
| `src/lossless_compressor/core/metadata.py` | PNG 3rd Edition（iTXt / eXIf / iCCP）、XMP、Exif、ICC、TIFF 6.0 | PNG XMP 写入标准 iTXt；TIFF XMP 读取 tag 700 |
| `src/lossless_compressor/core/jxl.py` | ISO/IEC 18181-1、18181-2；libjxl box 文档 | JXL 容器 `Exif` / `xml ` / `ftyp` 盒的读写 |
| `src/lossless_compressor/core/isobmff.py` | ISO/IEC 14496-12（ISO Base Media File Format） | 读取 `ftyp` / `av1C` / `pixi` 等盒 |
| `src/lossless_compressor/engines/raster.py` | TIFF 6.0 Specification；Adobe XMP | 保留 DPI（282/283/296）等描述性标签 |
| `src/lossless_compressor/engines/avif.py` | AVIF Specification；AV1 Specification | AVIF 编码参数与位深处理 |
| `src/lossless_compressor/engines/jpeg.py` | ITU-T T.81；libjpeg-turbo 文档 | JPEG 无损变换与元数据保留 |
| `src/lossless_compressor/engines/webp.py` | WebP RIFF Container Specification | WebP 无损与动画处理 |
| `src/lossless_compressor/engines/gif.py` | GIF89a Specification | GIF 调色板与帧处理 |
| `src/lossless_compressor/core/verify.py` | 无外部规范 | 像素/位深/帧数一致性校验为本项目自有逻辑 |

## 2. 格式规范原文

| 格式 | 规范 / 文档 |
|---|---|
| PNG | <https://www.w3.org/TR/png-3/> |
| JPEG | <https://www.w3.org/Graphics/JPEG/itu-t81.pdf>（ITU-T T.81） |
| GIF | <https://www.w3.org/Graphics/GIF/spec-gif89a.txt> |
| WebP | <https://developers.google.com/speed/webp/docs/riff_container> |
| TIFF | <https://download.osgeo.org/libtiff/doc/TIFF6.pdf>（TIFF 6.0） |
| Exif | <https://www.cipa.jp/e/std/std-sec.html>（CIPA DC-008） |
| ICC | <https://www.color.org/specification/ICC.1-2022-05.pdf> |
| XMP | <https://github.com/adobe/XMP-Toolkit-SDK>（Adobe XMP Specification） |
| ISO BMFF | <https://www.iso.org/standard/83102.html>（ISO/IEC 14496-12） |
| AVIF | <https://aomediacodec.github.io/av1-avif/> |
| AV1 | <https://aomediacodec.github.io/av1-spec/> |
| JPEG XL | <https://jpeg.org/jpegxl/>；<https://github.com/libjxl/libjxl/tree/main/doc> |
| JXL 容器盒 | <https://github.com/libjxl/libjxl/blob/main/doc/box_format.md> |

## 3. 设计阶段参考过的开源项目

以下项目仅用于架构、算法或交互设计参考；**没有把其源码复制进本仓库**。
其中真正作为运行时依赖的项目，其许可证与出处另见
[`THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md)。

| 项目 | 许可证 | 参考内容 | 地址 |
|---|---|---|---|
| rimage | Apache-2.0 | 编解码器与操作层分离的架构思路 | <https://github.com/SalOne22/rimage> |
| pixo | MIT | DEFLATE / Huffman / LZ77 的算法正确性参考 | <https://github.com/ShabbirHasan1/pixo> |
| oxipng | MIT | PNG 无损优化策略；运行时通过 `pyoxipng` 使用 | <https://github.com/oxipng/oxipng> |
| mozjpeg | BSD / IJG | JPEG 无损变换与渐进式重编码 | <https://github.com/mozilla/mozjpeg> |
| libwebp | BSD-3-Clause | WebP 无损编码参考 | <https://github.com/webmproject/libwebp> |
| av1gpu | BSD-2-Clause | AVIF 编码可行性/性能参考，仅文档引用 | <https://github.com/maddog107/av1gpu> |
| Caesium Image Compressor | GPL-3.0 | 仅用于发布包体积对比 | <https://github.com/Lymphatus/caesium-image-compressor> |
| Krokiet（Czkawka） | MIT | 仅用于发布包体积对比 | <https://github.com/qarmin/czkawka> |

## 4. 第三方代码使用方式

- **Python 包**：通过 `pip` 安装并在运行时导入，未修改上游源码；
- **命令行程序**：以独立进程调用（`jpegtran`、`gifsicle`、`avifenc`、`cjxl`、`djxl`）；
- **动态库**：随发布包分发独立 DLL（Qt / PySide6、libheif、libde265、x265 等），
  可被用户替换；
- **源代码**：`src/` 下的 Python 代码为本项目编写；没有第三方源文件被复制进来。

如发现某处实现与上游代码存在未声明的实质性相似，请通过项目 Issue 指出，
维护者会补充出处或替换实现。
