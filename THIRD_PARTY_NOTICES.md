# 第三方组件与出处

本文件列出 LosslessCompressor 使用、链接或随发布包分发的全部第三方组件，
以及它们的版本、许可证、上游源码地址。**本项目自身**以
`GPL-3.0-or-later` 发布，完整文本见 [`LICENSE`](LICENSE)。

本项目没有把第三方源码复制进 `src/`；第三方能力通过以下两种方式使用：

1. 作为 Python 包被导入；
2. 作为独立可执行程序或动态库随发布包分发。

发布包中的 `licenses/` 目录包含下表中所有许可证的完整文本，
`source/` 目录包含 GPL/LGPL 组件的对应源码归档。源码获取承诺见
[`SOURCE_OFFER.md`](SOURCE_OFFER.md)。

---

## 1. 随发布包分发的命令行程序

| 组件 | 版本 | 许可证 | 上游源码 / 发布页 | 发布包内位置 |
|---|---|---|---|---|
| Gifsicle | 1.93 | **GPL-2.0-or-later** | <https://github.com/kohler/gifsicle/tree/v1.93> | `_internal/vendor/engines/gifsicle.exe` |
| libjpeg-turbo（`jpegtran` + `jpeg62.dll`） | 3.2.1 | IJG License + BSD-3-Clause | <https://github.com/libjpeg-turbo/libjpeg-turbo/tree/3.2.1> | `_internal/vendor/engines/jpegtran.exe`、`jpeg62.dll` |
| libavif（`avifenc`） | 1.4.2 | BSD-2-Clause | <https://github.com/AOMediaCodec/libavif/tree/v1.4.2> | `_internal/vendor/engines/avifenc.exe` |
| libjxl（`cjxl` + `djxl`） | 0.13.0 | BSD-3-Clause | <https://github.com/libjxl/libjxl/tree/v0.13.0> | `_internal/vendor/engines/cjxl.exe`、`djxl.exe` |

`avifenc.exe --version` 显示其静态包含以下编码/解码库：

| 组件 | 版本 | 许可证 | 上游源码 |
|---|---|---|---|
| libaom | 3.14.1 | BSD-2-Clause + AOM 附加专利授权 | <https://aomedia.googlesource.com/aom/+/refs/tags/v3.14.1>（许可证全文见 `licenses/BSD-2-Clause.txt`；附加专利授权见该仓库 `PATENTS`） |
| dav1d | 1.5.3 | BSD-2-Clause | <https://code.videolan.org/videolan/dav1d/-/tree/1.5.3> |
| libyuv | 上游随 libavif 1.4.2 构建 | BSD-3-Clause | <https://chromium.googlesource.com/libyuv/libyuv/> |

> libjpeg-turbo 的 IJG 许可证要求在文档中保留以下声明：
> **“This software is based in part on the work of the Independent JPEG Group.”**

---

## 2. Python 依赖（随发布包）

| 组件 | 版本 | 许可证 | 上游源码 | 用途 |
|---|---|---|---|---|
| PySide6-Essentials | 6.12.1 | **LGPL-3.0** | <https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.1-src/> | 图形界面 |
| shiboken6 | 6.12.1 | **LGPL-3.0** | 同上（`pyside-setup` 源码包内） | PySide6 绑定层 |
| Qt 6 | 6.12.1 | **LGPL-3.0** | <https://download.qt.io/official_releases/qt/6.12/6.12.1/submodules/> | PySide6 运行时 |
| Pillow | 13.0.0 | MIT-CMU（HPND） | <https://github.com/python-pillow/Pillow/tree/13.0.0> | 图片编解码 |
| pyoxipng | 9.1.1 | MIT | <https://github.com/nfrasser/pyoxipng> | PNG 无损优化 |
| oxipng（pyoxipng 的 Rust 引擎） | 随 pyoxipng 9.1.1 | MIT | <https://github.com/oxipng/oxipng> | PNG 无损优化 |
| mozjpeg-lossless-optimization | 1.3.3 | BSD-3-Clause | <https://github.com/wanadev/mozjpeg-lossless-optimization> | JPEG 无损优化回退路径 |
| pillow-heif | 1.9.0 | BSD-3-Clause（二进制轮子整体为 GPL-2.0） | <https://github.com/bigcat88/pillow_heif/tree/v1.9.0> | HEIC/HEIF 解码 |
| cffi | 2.1.1 | MIT-0 | <https://github.com/python-cffi/cffi> | mozjpeg 扩展的绑定层 |
| setuptools | 84.2.1 | MIT | <https://github.com/pypa/setuptools> | PyInstaller 运行时依赖 |
| PyInstaller | 6.22.3 | GPL-2.0-or-later WITH Bootloader-exception | <https://github.com/pyinstaller/pyinstaller/tree/v6.22.3> | 打包器与启动器 |
| CPython | 3.12.10 | PSF-2.0 | <https://github.com/python/cpython/tree/v3.12.10> | Python 运行时 |
| OpenSSL | 3.0.16 | Apache-2.0 | <https://www.openssl.org/source/openssl-3.0.16.tar.gz> | CPython TLS 依赖 |
| libffi | 随 CPython 3.12.10 | MIT | <https://github.com/libffi/libffi> | CPython FFI 依赖 |

> `pillow-heif` 的二进制轮子自带原生库（见下表），其
> `LICENSES_bundled.txt` 明确写明：**“License for pillow-heif binary wheels:
> GPLv2, due to base library licenses.”** 因此随包分发时按 GPL/LGPL 义务处理。

---

## 3. 随发布包分发的原生库

| 文件 | 版本 | 许可证 | 上游源码 | 来源 |
|---|---|---|---|---|
| `libx265-*.dll` | x265 4.3（commit `e9b8812`） | **GPL-2.0-or-later**（另有商业许可） | <https://github.com/Multicorewareinc/x265/tree/4.3> | pillow-heif 轮子 |
| `libheif-*.dll` | 1.23.7 | **LGPL-3.0** | <https://github.com/strukturag/libheif/tree/v1.23.7> | pillow-heif 轮子 |
| `libde265-*.dll` | 1.1.3 | **LGPL-3.0** | <https://github.com/strukturag/libde265/tree/v1.1.3> | pillow-heif 轮子 |
| `libstdc++-6-*.dll`、`libgcc_s_seh-1-*.dll` | MinGW-w64 运行时 | GPL-3.0-with-GCC-exception | <https://sourceforge.net/p/mingw-w64/mingw-w64/ci/master/tree/COPYING> | pillow-heif 轮子 |
| `libwinpthread-1-*.dll` | MinGW-w64 运行时 | MIT / BSD | 同上 | pillow-heif 轮子 |
| `libcrypto-3.dll`、`libssl-3.dll` | OpenSSL 3.0.16 | Apache-2.0 | <https://www.openssl.org/source/openssl-3.0.16.tar.gz> | CPython 运行时 |
| `libffi-8.dll` | 随 CPython 3.12.10 | MIT | <https://github.com/libffi/libffi> | CPython 运行时 |
| `python3.dll`、`python312.dll` | CPython 3.12.10 | PSF-2.0 | <https://github.com/python/cpython/tree/v3.12.10> | CPython |
| `VCRUNTIME140.dll`、`VCRUNTIME140_1.dll` | 14.42 | Microsoft Visual C++ 可再分发运行时 | <https://learn.microsoft.com/visualstudio/releases/2022/redistribution> | PyInstaller |
| `_pillow_heif.cp312-win_amd64.pyd` | pillow-heif 1.9.0 | BSD-3-Clause | <https://github.com/bigcat88/pillow_heif/tree/v1.9.0> | 轮子 |
| `_internal/PySide6/` | 6.12.1 | **LGPL-3.0** | <https://download.qt.io/official_releases/qt/6.12/6.12.1/submodules/> | PySide6 轮子 |

---

## 4. 仅构建期使用、不随发布包分发

| 组件 | 版本 | 许可证 | 用途 |
|---|---|---|---|
| pytest | 9.2.0 | MIT | 测试 |
| 7-Zip | 构建机安装 | LGPL-2.1-or-later（含 unRAR 限制） | 生成 `.7z` 发布包，不进入发布包 |
| PyInstaller | 6.22.3 | GPL-2.0-or-later WITH Bootloader-exception | 构建 |

---

## 5. 许可证全文索引

| 许可证 | 文件 |
|---|---|
| GPL-3.0 | `licenses/GPL-3.0-or-later.txt`、根目录 `LICENSE` |
| GPL-2.0 | `licenses/GPL-2.0.txt` |
| LGPL-3.0 | `licenses/LGPL-3.0.txt` |
| LGPL-2.1 | `licenses/LGPL-2.1.txt` |
| GCC Runtime Library Exception 3.1 | `licenses/GCC-exception-3.1.txt` |
| Apache-2.0 | `licenses/Apache-2.0.txt` |
| MIT / MIT-0 | `licenses/MIT.txt`、各组件自带文件 |
| BSD-2-Clause | `licenses/BSD-2-Clause.txt` |
| BSD-3-Clause | `licenses/BSD-3-Clause.txt` |
| IJG + BSD-3（libjpeg-turbo） | `licenses/libjpeg-turbo-LICENSE.md` |
| PSF-2.0（CPython） | `licenses/CPython-LICENSE.txt` |
| PyInstaller（含 Bootloader-exception） | `licenses/PyInstaller-COPYING.txt` |
| Qt / PySide6 / shiboken6 | `licenses/LGPL-3.0.txt`、`licenses/Qt-LGPL-notice.txt` |
| Pillow | `licenses/Pillow-LICENSE.txt` |
| pyoxipng / oxipng | `licenses/pyoxipng-LICENSE.txt`、`licenses/oxipng-LICENSE.txt` |
| mozjpeg-lossless-optimization | `licenses/mozjpeg-lossless-optimization-LICENSE.txt` |
| pillow-heif | `licenses/pillow-heif-LICENSE.txt`、`licenses/pillow-heif-LICENSES_bundled.txt` |
| cffi | `licenses/cffi-LICENSE.txt` |
| setuptools | `licenses/setuptools-LICENSE.txt` |
| libjxl | `licenses/libjxl-LICENSE.txt` |
| libavif | `licenses/libavif-LICENSE.txt` |
| libaom | `licenses/BSD-2-Clause.txt` + 上游 `PATENTS` |
| dav1d | `licenses/BSD-2-Clause.txt` |
| libyuv | `licenses/libyuv-LICENSE.txt` |
| libwebp（构建期备用） | `licenses/libwebp-COPYING.txt` |
| Gifsicle | `licenses/gifsicle-COPYING.txt` |
| x265 | `licenses/x265-COPYING.txt` |
| libheif | `licenses/libheif-COPYING.txt` |
| libde265 | `licenses/libde265-COPYING.txt` |

---

## 6. 规范与设计参考

程序中的格式解析/写入按公开规范实现，与第三方项目之间是协议/思路参考，
没有复制其源代码。逐项出处见 [`docs/REFERENCES.md`](docs/REFERENCES.md)。

如发现本清单遗漏或版本不符，请通过项目 Issue 联系维护者更正。
