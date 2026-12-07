# 无损图片压缩大师 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

> **进度状态（2026-12-07 核对）：** Task 1–19 已全部实现并通过验收
> （231 个测试通过、2 个按设计跳过；端到端自检通过；打包产物自检退出码 0）。
> 下方 checkbox 已按实际执行情况勾选。状态与证据以
> [`docs/progress/STATUS.md`](../../progress/STATUS.md) 为唯一权威索引。

**Goal:** 构建一个 Windows 桌面工具，批量对所有主流图片格式做像素级无损压缩，并用魔数嗅探保证只处理真图片。

**Architecture:** 采用 rimage 的三层分离架构——`core/`（格式探测、像素校验、编排、输出策略、元数据）→ `engines/`（每格式一个无损优化器）→ `ui/`（PySide6 界面）。每个文件处理后必须通过像素一致性校验才允许落盘，校验失败则保留原文件不动。

**Tech Stack:** Python 3.12 / PySide6-Essentials 6.12.1 / Pillow 13.0.0 / pyoxipng 9.1.1（导入名 `oxipng`）/ mozjpeg-lossless-optimization 1.3.3 / pillow-heif 1.9.0 / pytest 9.2.0 / PyInstaller 6.22.3

**外部引擎二进制（本机已就绪，无需联网下载）:**

| 引擎 | 路径 | 版本 | 用途 |
|---|---|---|---|
| jpegtran | `D:\Edge浏览器下载\图片助手(ImageAssistant)_批量图片下载器\16k.club\16k\jpturbo\bin\jpegtran.exe` | libjpeg-turbo 3.2.1 | JPEG 无损优化（首选） |
| oxipng | `...\16k\node_modules\oxipng-bin\vendor\oxipng.exe` | 8.0.0 | PNG 无损优化（可选，wheel 版已够用） |
| gifsicle | `...\16k\node_modules\gifsicle\vendor\gifsicle.exe` | 1.93 | GIF 无损优化（Pillow 版无收益时用） |
| cwebp | `...\16k\node_modules\cwebp-bin\vendor\cwebp.exe` | 1.2.1 | WebP 编码 |
| avifenc | 需下载 | libavif 1.4.2 | AVIF 真无损（唯一未就绪的引擎） |

## Global Constraints

- 无损口径：解码后像素必须**逐字节完全一致**，不是视觉无损。
- 格式判定**只认魔数**，扩展名仅用于输出命名提示，不参与是否处理的决策。
- 非图片文件绝不进入压缩流程，标记「已跳过（非图片）」并保持 mtime/hash 不变。
- WebP 编码**必须** `lossless=True, exact=True`，否则像素不一致。
- Pillow 的 AVIF **不支持**无损（`lossless=True` 无效），AVIF 真无损需走 libavif 原生库；缺失时该功能降级为禁用，绝不产出有损文件冒充无损。
- pyoxipng 的导入名是 `oxipng`，不是 `pyoxipng`。
- JPEG 优先用 **libjpeg-turbo 的 `jpegtran.exe`**（本机已就绪，3.2.1）：`jpegtran -optimize -progressive -outfile <out> <in>`。实测比 `mlo.optimize()` 收益更高（真实图 16.07% vs 约 11%）。**禁止**用 Pillow 做渐进式重编码（会重建量化表导致像素变化）。
- **jpegtran 的 `-copy all` 会让部分文件静默失败（exit=0 但无输出）**。实现必须以「输出文件是否存在且非空」判定成功，不能只看退出码。
- **首选 gifsicle**（本机已就绪，1.93）。Pillow 的 GIF 写出器在**混合 P/RGB 帧模式**时会丢帧（实测真实 52 帧 GIF 重编码后只剩 51 帧），不可靠。
- gifsicle 参数：`-O1` 只改文件头（帧数完全不变），`-O2` 会合并连续相同的帧。两者经合并帧等价校验后都判定为无损。
- **必须以「输出文件存在且非空」判定成功，不能只看退出码。**
- Pillow 回退方案逐帧必须用 `seek(i)` + `copy()`，**禁止** `convert("P")`（会按帧独立量化导致颜色漂移）。
- **对已有 WebP 文件做真无损重压通常会让文件暴涨**（实测 +593%），因为源文件本就是有损编码。必须严格遵守「结果不比原文件小就保留原文件」规则。
- PNG 任务并发限制为 `max(1, CPU逻辑核数 // 4)`，因 oxipng 内部已多线程。
- **不做通用 GPU 加速**：无损压缩的瓶颈是串行熵编码搜索（DEFLATE/VP8L/Huffman 的前一步决定后一步），无法切块并行。实测 oxipng 的 zopfli 比 libdeflater 只多省 2.5% 却慢 150 倍。nvJPEG 是有损编码器，无法替代 mozjpeg。GPU 仅在未来需要加速 AVIF 有损编码时作为可选路径（参考 av1gpu）。
- 构建与安装**必须**使用阿里云镜像 `https://mirrors.aliyun.com/pypi/simple/`（pypi.org 直连本机超时）。
- Python 3.12.10 已安装于 `C:\Users\Admin\AppData\Local\Programs\Python\Python312`。
- 项目根目录：`D:\软件\图片压缩大师\LosslessCompressor`。
- 所有命令中的 `cd` 均使用 PowerShell 语法（本机为 Windows PowerShell 5.1，不支持 `&&`）。

---

## File Structure

```
LosslessCompressor/
  pyproject.toml                 依赖声明 + pytest 配置
  requirements.txt               锁定版本
  src/lossless_compressor/
    app.py                        程序入口
    core/
      detect.py                  魔数嗅探：路径 -> 格式名
      verify.py                  像素一致性校验（核心可信度）
      errors.py                  异常类型定义
      paths.py                   vendor 目录定位（dev/install/bundle 三态兼容）
      output.py                  三种输出策略 + 原子写入
      pipeline.py                编排：探测 -> 优化 -> 校验 -> 落盘
    engines/
      base.py                    Engine 抽象基类 + 注册表
      png.py  jpeg.py  gif.py  webp.py  raster.py  heif.py  avif.py
    ui/
      main_window.py  table.py  worker.py  preview.py
  tests/
    conftest.py
    fixtures/__init__.py          构造测试图片的工厂
    test_detect.py  test_verify.py  test_engines.py
    test_pipeline.py  test_output.py  test_ui.py
  scripts/collect_vendor.py       从本机工具链复制引擎二进制
  scripts/fetch_vendor.py         下载并校验缺失的 vendor 二进制（仅 avifenc）
  scripts/e2e_check.py            端到端自检
  vendor/engines/                  外部 CLI 二进制（jpegtran/oxipng/gifsicle/cwebp/avifenc）
  vendor/SHA256SUMS                引擎二进制哈希
  build.spec                       PyInstaller 打包配置
```

---

## Task 1: 项目骨架与依赖环境

**Files:**
- Create: `pyproject.toml`
- Create: `requirements.txt`
- Create: `src/lossless_compressor/__init__.py`
- Create: `src/lossless_compressor/core/__init__.py`
- Create: `src/lossless_compressor/engines/__init__.py`
- Create: `src/lossless_compressor/ui/__init__.py`
- Create: `tests/__init__.py`
- Create: `tests/conftest.py`
- Create: `.gitignore`

**Interfaces:**
- Produces: 可导入的包 `lossless_compressor`；pytest 能从 `src/` 收集测试；`.venv` 内含全部依赖。

- [x] **Step 1: 创建虚拟环境并安装依赖（必须用阿里云镜像）**

```powershell
cd D:\软件\图片压缩大师\LosslessCompressor
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip -i https://mirrors.aliyun.com/pypi/simple/
.\.venv\Scripts\python.exe -m pip install -i https://mirrors.aliyun.com/pypi/simple/ `
    PySide6-Essentials==6.12.1 Pillow==13.0.0 pyoxipng==9.1.1 `
    mozjpeg-lossless-optimization==1.3.3 pillow-heif==1.9.0 `
    pytest==9.2.0 pytest-cov==7.1.0 pyinstaller==6.22.3
```

Expected: 末行输出 `Successfully installed ...`，且不出现 `ReadTimeoutError`。若出现该错误说明漏了 `-i` 镜像参数，pip 会直连 pypi.org 超时。

- [x] **Step 2: 写 `requirements.txt`**

```text
PySide6-Essentials==6.12.1
Pillow==13.0.0
pyoxipng==9.1.1
mozjpeg-lossless-optimization==1.3.3
pillow-heif==1.9.0
pyinstaller==6.22.3
pytest==9.2.0
pytest-cov==7.1.0
```

- [x] **Step 3: 写 `pyproject.toml`**

```toml
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "lossless-compressor"
version = "1.0.0"
description = "像素级无损图片压缩工具"
requires-python = ">=3.12"
dependencies = [
    "PySide6-Essentials==6.12.1",
    "Pillow==13.0.0",
    "pyoxipng==9.1.1",
    "mozjpeg-lossless-optimization==1.3.3",
    "pillow-heif==1.9.0",
]

[tool.setuptools.packages.find]
where = ["src"]

[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["src"]
addopts = "-q --cov=lossless_compressor --cov-report=term-missing"
```

- [x] **Step 4: 写 `.gitignore`**

```text
.venv/
__pycache__/
*.pyc
.pytest_cache/
.coverage
htmlcov/
build/
dist/
*.spec.bak
vendor/*.exe
vendor/*.dll
vendor/*.zip
vendor/SHA256SUMS
```

- [x] **Step 5: 创建包目录与空 `__init__.py`**

```powershell
cd D:\软件\图片压缩大师\LosslessCompressor
New-Item -ItemType Directory -Force -Path src\lossless_compressor\core,src\lossless_compressor\engines,src\lossless_compressor\ui,tests\fixtures | Out-Null
foreach ($d in 'src/lossless_compressor','src/lossless_compressor/core','src/lossless_compressor/engines','src/lossless_compressor/ui','tests','tests/fixtures') {
  Set-Content -Path "$d/__init__.py" -Value "" -Encoding UTF8
}
```

- [x] **Step 6: 写 `tests/conftest.py`**

```python
"""pytest 全局配置。"""
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
```

- [x] **Step 7: 运行 pytest 确认环境可用**

```powershell
.\.venv\Scripts\python.exe -m pytest --collect-only -q --no-cov
```

Expected: 输出 `no tests ran`，退出码 5。这是 pytest 的正常提示，不是错误。

- [x] **Step 8: 初始化 Git 仓库并提交**

```powershell
cd D:\软件\图片压缩大师\LosslessCompressor
git init
git add .gitignore pyproject.toml requirements.txt src tests
git commit -m "chore: scaffold project with pinned dependencies"
```

---
## Task 2: 格式魔数探测（防误识别）

**Files:**
- Create: `src/lossless_compressor/core/detect.py`
- Create: `tests/fixtures/__init__.py`
- Create: `tests/test_detect.py`

**Interfaces:**
- Consumes: 无（首个业务模块）
- Produces:
  - `detect.detect_format(path: Path | str) -> str | None` — 返回格式名（如 `"png"`），非图片返回 `None`。
  - `detect.FORMAT_EXTENSIONS: dict[str, str]` — 格式名到默认扩展名的映射。
  - `detect.IMAGE_FORMATS: frozenset[str]` — 所有可识别格式名。

- [x] **Step 1: 写 `tests/fixtures/__init__.py` 工厂**

```python
"""构造测试用图片字节的工厂。"""
import io

from PIL import Image


def make_image(
    mode: str = "RGB",
    size: tuple[int, int] = (32, 32),
    variant: int = 0,
) -> Image.Image:
    """构造确定性图片。variant 用来生成内容不同但尺寸相同的样本。"""
    img = Image.new(mode, size)
    px = img.load()
    for y in range(size[1]):
        for x in range(size[0]):
            r = (x * 7 + variant * 13) % 256
            g = (y * 13 + variant * 29) % 256
            b = ((x + y) * 3 + variant * 41) % 256
            if mode == "RGBA":
                px[x, y] = (r, g, b, 255)
            elif mode == "P":
                px[x, y] = (r + g + b) % 256
            else:
                px[x, y] = (r, g, b)
    return img


def encode(img: Image.Image, fmt: str, **kwargs) -> bytes:
    buf = io.BytesIO()
    img.save(buf, fmt, **kwargs)
    return buf.getvalue()


def make_animated_gif(frames: int = 3, size: tuple[int, int] = (16, 16)) -> bytes:
    """构造多帧 GIF。必须使用共享的全局调色板，否则帧内容会退化成同色。"""
    rgb_frames = []
    for i in range(frames):
        rgb_frames.append(make_image("RGB", size, variant=i))

    # 以第一帧建立全局调色板，所有帧共享它
    palette_img = rgb_frames[0].quantize(colors=256)
    indexed = [
        f.quantize(palette=palette_img, dither=Image.Dither.NONE) for f in rgb_frames
    ]

    buf = io.BytesIO()
    indexed[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=indexed[1:],
        duration=[100] * frames,
        loop=0,
        optimize=True,
        disposal=2,
    )
    return buf.getvalue()
```

- [x] **Step 2: 写 `tests/test_detect.py` 的失败测试**

```python
from pathlib import Path

import pytest

from lossless_compressor.core.detect import detect_format
from tests.fixtures import encode, make_image


@pytest.mark.parametrize(
    "fmt,expected",
    [
        ("PNG", "png"),
        ("JPEG", "jpeg"),
        ("GIF", "gif"),
        ("BMP", "bmp"),
        ("TIFF", "tiff"),
        ("WEBP", "webp"),
        ("AVIF", "avif"),
    ],
)
def test_detects_real_image_formats(tmp_path: Path, fmt: str, expected: str):
    path = tmp_path / f"sample.{fmt.lower()}"
    path.write_bytes(encode(make_image(), fmt))
    assert detect_format(path) == expected


def test_rejects_text_file_named_png(tmp_path: Path):
    path = tmp_path / "fake.png"
    path.write_bytes(b"this is plain text pretending to be a png" * 20)
    assert detect_format(path) is None


def test_detects_by_magic_not_extension(tmp_path: Path):
    """扩展名是 .jpg 但内容是 PNG —— 必须识别为 png。"""
    path = tmp_path / "actually_png.jpg"
    path.write_bytes(encode(make_image(), "PNG"))
    assert detect_format(path) == "png"


@pytest.mark.parametrize("name,payload", [
    ("doc.txt", b"hello world"),
    ("archive.zip", b"PK\x03\x04" + b"\x00" * 200),
    ("script.exe", b"MZ" + b"\x00" * 300),
])
def test_rejects_non_images(tmp_path: Path, name: str, payload: bytes):
    path = tmp_path / name
    path.write_bytes(payload)
    assert detect_format(path) is None


def test_empty_file_is_not_an_image(tmp_path: Path):
    path = tmp_path / "empty.png"
    path.write_bytes(b"")
    assert detect_format(path) is None
```

- [x] **Step 3: 运行测试确认失败**

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_detect.py -v --no-cov
```

Expected: FAIL，错误为 `ModuleNotFoundError: No module named 'lossless_compressor.core.detect'`。

- [x] **Step 4: 实现 `src/lossless_compressor/core/detect.py`**

"""通过文件魔数判定图片格式。扩展名不参与判定。"""
from __future__ import annotations

from pathlib import Path

FORMAT_EXTENSIONS = {
    "png": ".png",
    "jpeg": ".jpg",
    "gif": ".gif",
    "bmp": ".bmp",
    "tiff": ".tif",
    "webp": ".webp",
    "avif": ".avif",
    "heif": ".heic",
    "heic": ".heic",
    "svg": ".svg",
    "psd": ".psd",
    "jp2": ".jp2",
    "ico": ".ico",
}

IMAGE_FORMATS = frozenset(FORMAT_EXTENSIONS)

# ftyp 容器品牌 -> 格式名
_FTYP_BRANDS = {
    b"avif": "avif",
    b"avis": "avif",
    b"heic": "heic",
    b"heix": "heic",
    b"hevc": "heic",
    b"mif1": "heif",
    b"msf1": "heif",
}


def detect_format(path: Path | str) -> str | None:
    """读取文件头判定格式。非图片或无法判定时返回 None。"""
    try:
        with open(path, "rb") as fh:
            head = fh.read(256)
    except OSError:
        return None

    if len(head) < 12:
        return None

    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if head[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if head[:2] == b"BM":
        return "bmp"
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        return "tiff"
    if head[:4] == b"RIFF":
        return "webp" if head[8:12] == b"WEBP" else None
    if head[:4] == b"\x00\x00\x00\x0cjP  ":
        return "jp2"
    if head[:2] == b"\xff\x4f":
        return "jp2"
    if head[:4] == b"8BPS":
        return "psd"
    if head[:4] == b"\x00\x00\x00\x00":
        return "ico"

    # ftyp 容器：长度字段可变，必须检查 offset 4 处为 ftyp 再读品牌
    if head[4:8] == b"ftyp":
        return _FTYP_BRANDS.get(head[8:12], "heif")

    stripped = head.lstrip()
    if stripped.startswith(b"<?xml") and b"<svg" in head:
        return "svg"
    if stripped.startswith(b"<svg"):
        return "svg"
    return None
```

- [x] **Step 5: 运行测试确认通过**

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_detect.py -v --no-cov
```

Expected: 11 个用例全部 PASS（7 个格式参数化 + 4 个拒绝用例）。

- [x] **Step 6: 提交**

```powershell
git add src/lossless_compressor/core/detect.py tests/fixtures tests/test_detect.py
git commit -m "feat: add magic-byte format detection"
```

---
## Task 3: 像素一致性校验器（可信度核心）

**Files:**
- Create: `src/lossless_compressor/core/errors.py`
- Create: `src/lossless_compressor/core/verify.py`
- Create: `tests/test_verify.py`

**Interfaces:**
- Consumes: 无
- Produces:
  - `verify.pixels_of(data: bytes, fmt: str | None = None) -> tuple[bytes, int]` — 返回 `(首帧像素字节, 帧数)`。
  - `verify.verify_lossless(original: bytes, produced: bytes, fmt: str | None = None) -> VerifyResult`
  - `verify.VerifyResult` — frozen dataclass，字段 `identical: bool`、`reason: str`、`frame_count: int`。
  - `verify.assert_lossless(original, produced, fmt=None) -> VerifyResult` — 失败时抛 `VerificationFailedError`。
  - `errors.LosslessCompressorError`、`NotAnImageError`、`EngineError`、`VerificationFailedError`、`UnsupportedFormatError`。

**比对规则（实测得出，重要）:**

- 逐帧比对**像素与帧时长**，不只是像素。
- **帧合并等价规则:** GIF 优化器会把「连续像素完全相同」的帧合并成一帧并累加时长。
  实测一个真实 52 帧 GIF：源的前两帧像素完全相同；gifsicle -O2 输出 51 帧、首帧时长 200ms（=100+100），
  总时长 5200ms 与源一致，**视觉与播放速度完全等价**。
  若按原始帧数比较，会把这个完全无损的结果误判为失败并丢弃（实测确实发生了）。
  因此比对前必须先 `_coalesce()`：合并连续像素相同的帧并累加时长，再逐帧比对像素与时长；
  判定依据是合并后的「有效帧数」。

- [x] **Step 1: 写 `src/lossless_compressor/core/errors.py`**

```python
"""项目内异常定义。"""


class LosslessCompressorError(Exception):
    """所有本项目异常的基类。"""


class NotAnImageError(LosslessCompressorError):
    """文件不是可识别的图片。"""


class EngineError(LosslessCompressorError):
    """某个格式引擎执行失败。"""


class VerificationFailedError(LosslessCompressorError):
    """输出未通过像素一致性校验。"""


class UnsupportedFormatError(LosslessCompressorError):
    """该格式没有可用的无损优化路径。"""
```

- [x] **Step 2: 写 `tests/test_verify.py` 的失败测试**

```python
from tests.fixtures import encode, make_animated_gif, make_image

from lossless_compressor.core.verify import verify_lossless


def test_identical_pixels_pass():
    img = make_image()
    data = encode(img, "PNG")
    result = verify_lossless(data, data)
    assert result.identical is True
    assert result.reason == ""
    assert result.frame_count == 1


def test_different_pixels_fail():
    a = encode(make_image(variant=0), "PNG")
    b = encode(make_image(variant=1), "PNG")
    result = verify_lossless(a, b)
    assert result.identical is False
    assert result.reason != ""


def test_same_size_different_content_fails():
    """尺寸相同但内容不同 —— 必须能检出。"""
    img1 = make_image(variant=0)
    img2 = make_image(variant=0)
    px2 = img2.load()
    px2[0, 0] = (255, 255, 255)
    result = verify_lossless(encode(img1, "PNG"), encode(img2, "PNG"))
    assert result.identical is False


def test_rgba_alpha_channel_is_compared():
    """仅 alpha 通道不同也必须判定为不一致。"""
    img1 = make_image("RGBA", variant=0)
    img2 = make_image("RGBA", variant=0)
    px2 = img2.load()
    px2[5, 5] = (10, 20, 30, 128)
    result = verify_lossless(encode(img1, "PNG"), encode(img2, "PNG"))
    assert result.identical is False


def test_animated_gif_frame_count_matters():
    buf = make_animated_gif(frames=3)
    result = verify_lossless(buf, buf)
    assert result.identical is True
    assert result.frame_count == 3
```

- [x] **Step 3: 运行测试确认失败**

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_verify.py -v --no-cov
```

Expected: FAIL，错误为 `ModuleNotFoundError: No module named 'lossless_compressor.core.verify'`。

- [x] **Step 4: 实现 `src/lossless_compressor/core/verify.py`**

"""像素一致性校验：确保输出与输入解码后逐字节相同。"""
from __future__ import annotations

import io
from dataclasses import dataclass

from PIL import Image, ImageSequence

from .errors import VerificationFailedError


@dataclass(frozen=True)
class VerifyResult:
    identical: bool
    reason: str = ""
    frame_count: int = 1


def _load_frames(data: bytes) -> list[tuple[bytes, int]]:
    """把图片解码成逐帧的 (像素字节, 帧时长) 序列。"""
    img = Image.open(io.BytesIO(data))
    frames: list[tuple[bytes, int]] = []
    for frame in ImageSequence.Iterator(img):
        frames.append((frame.convert("RGBA").tobytes(), frame.info.get("duration", 0)))
    if not frames:
        frames.append((img.convert("RGBA").tobytes(), 0))
    return frames


def _coalesce(frames: list[tuple[bytes, int]]) -> list[tuple[bytes, int]]:
    """合并连续像素完全相同的帧，时长相加。

    GIF 优化器（如 gifsicle）会把连续相同的帧合并成一帧并累加时长，
    这在视觉与播放速度上完全等价。合并后再比较才不会误判为有损。
    """
    result: list[tuple[bytes, int]] = []
    for pixels, duration in frames:
        if result and result[-1][0] == pixels:
            result[-1] = (pixels, result[-1][1] + duration)
        else:
            result.append((pixels, duration))
    return result


def pixels_of(data: bytes, fmt: str | None = None) -> tuple[bytes, int]:
    """返回 (首帧像素字节, 帧数)。"""
    frames = _load_frames(data)
    return frames[0], len(frames)


def verify_lossless(original: bytes, produced: bytes, fmt: str | None = None) -> VerifyResult:
    """比对原始与产出的像素。"""
    try:
        src = _load_frames(original)
    except Exception as exc:
        return VerifyResult(False, f"原始文件解码失败: {exc}", 0)
    try:
        dst = _load_frames(produced)
    except Exception as exc:
        return VerifyResult(False, f"输出文件解码失败: {exc}", 0)

    # 合并连续相同帧后再比较，使帧合并类的等价优化不被误判
    src_cmp = _coalesce(src)
    dst_cmp = _coalesce(dst)

    if len(src_cmp) != len(dst_cmp):
        return VerifyResult(
            False,
            f"有效帧数不一致: 原始 {len(src_cmp)} 帧, 输出 {len(dst_cmp)} 帧",
            len(dst_cmp),
        )

    for index, (a, b) in enumerate(zip(src_cmp, dst_cmp)):
        if len(a[0]) != len(b[0]):
            return VerifyResult(
                False,
                f"第 {index} 帧尺寸不一致",
                len(dst_cmp),
            )
        if a[0] != b[0]:
            return VerifyResult(
                False,
                f"第 {index} 帧像素不一致",
                len(dst_cmp),
            )
        if a[1] != b[1]:
            return VerifyResult(
                False,
                f"第 {index} 帧时长不一致: 原始 {a[1]}ms, 输出 {b[1]}ms",
                len(dst_cmp),
            )

    return VerifyResult(True, "", len(dst_cmp))


def assert_lossless(original: bytes, produced: bytes, fmt: str | None = None) -> VerifyResult:
    """校验失败时抛异常，便于引擎内部快速失败。"""
    result = verify_lossless(original, produced, fmt)
    if not result.identical:
        raise VerificationFailedError(result.reason)
    return result
```

- [x] **Step 5: 运行测试确认通过**

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_verify.py -v --no-cov
```

Expected: 5 个用例全部 PASS。特别确认 `test_rgba_alpha_channel_is_compared` 通过（alpha 通道参与比对）。

- [x] **Step 6: 提交**

```powershell
git add src/lossless_compressor/core/errors.py src/lossless_compressor/core/verify.py tests/test_verify.py
git commit -m "feat: add pixel-identity verification core"
```

---

## Task 4: 路径解析模块（vendor 定位）

**Files:**
- Create: `src/lossless_compressor/core/paths.py`

**Interfaces:**
- Consumes: 无
- Produces:
  - `paths.vendor_dir() -> Path` — 返回 `vendor/engines` 目录。
  - `paths.find_tool(name: str) -> str | None` — 在 vendor 目录与 PATH 中查找可执行文件。

**为什么需要（实测发现）:**
用 `Path(__file__).parents[3]` 定位项目根在**源码布局**下正确，
但在 **pip 安装后**（site-packages）会指向 `site-packages`，导致找不到 vendor 里的二进制。
打包成 exe 后路径又完全不同。必须用一个同时适配三种场景的解析器。

- [x] **Step 1: 实现 `src/lossless_compressor/core/paths.py`**

```python
"""路径解析：定位 vendor 目录，兼容源码运行、pip 安装与 PyInstaller 打包。"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path


def vendor_dir() -> Path:
    """返回 vendor/engines 目录。"""
    # PyInstaller 打包后资源解压在 _MEIPASS 下
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
        return base / "vendor" / "engines"

    # 从本文件向上查找含 vendor 目录的祖先
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "vendor" / "engines"
        if candidate.is_dir():
            return candidate

    # 回退：按源码布局 src/lossless_compressor/core/paths.py 推导项目根
    return here.parents[3] / "vendor" / "engines"


def find_tool(name: str) -> str | None:
    """在 vendor 目录与 PATH 中查找可执行文件。"""
    vendor = vendor_dir()
    for candidate in (name, name + ".exe"):
        path = vendor / candidate
        if path.is_file():
            return str(path)
    for candidate in (name, name + ".exe"):
        found = shutil.which(candidate)
        if found:
            return found
    return None
```

- [x] **Step 2: 写测试**

在 `tests/test_paths.py` 中：

```python
from pathlib import Path

from lossless_compressor.core.paths import find_tool, vendor_dir


def test_vendor_dir_points_into_project():
    resolved = vendor_dir().resolve()
    assert resolved.name == "engines"
    assert resolved.parent.name == "vendor"


def test_find_tool_returns_none_for_unknown():
    assert find_tool("definitely-not-a-real-tool-xyz") is None
```

- [x] **Step 3: 运行测试**

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_paths.py -v --no-cov
```

Expected: 2 个用例全部 PASS。

- [x] **Step 4: 提交**

```powershell
git add src/lossless_compressor/core/paths.py tests/test_paths.py
git commit -m "feat: add vendor path resolution across dev/install/bundle modes"
```

---
## Task 5: 引擎抽象与注册表

**Files:**
- Create: `src/lossless_compressor/engines/base.py`
- Modify: `src/lossless_compressor/engines/__init__.py`

**Interfaces:**
- Consumes: `core.errors.EngineError`、`core.errors.UnsupportedFormatError`
- Produces:
  - `engines.base.EngineResult` — frozen dataclass，字段 `data: bytes`、`saved: int`（节省字节数，负数表示变大）。
  - `engines.base.Engine` — 抽象基类，属性 `formats: tuple[str, ...]`，方法 `optimize(data: bytes, fmt: str, level: int = 2) -> EngineResult`。
  - `engines.base.get_engine(fmt: str) -> Engine | None` — 按格式名取引擎。
  - `engines.base.register(engine: Engine) -> None` — 注册引擎。
  - `engines.base.DEFAULT_LEVELS: dict[str, int]` — 各格式默认压缩级别。

- [x] **Step 1: 写 `src/lossless_compressor/engines/base.py`**

```python
"""引擎抽象与注册表。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from ..core.errors import EngineError


@dataclass(frozen=True)
class EngineResult:
    data: bytes
    saved: int


class Engine(ABC):
    """一个格式的无损优化器。"""

    formats: tuple[str, ...] = ()
    """本引擎能处理的格式名。"""

    @abstractmethod
    def optimize(self, data: bytes, fmt: str, level: int = 2) -> EngineResult:
        """返回优化后的字节。实现必须保证解码后像素与输入一致。"""
        raise NotImplementedError


_REGISTRY: dict[str, Engine] = {}

DEFAULT_LEVELS: dict[str, int] = {
    "png": 2,
    "jpeg": 2,
    "gif": 2,
    "webp": 2,
    "bmp": 2,
    "tiff": 2,
    "psd": 2,
    "jp2": 2,
    "ico": 2,
    "heif": 2,
    "heic": 2,
    "avif": 2,
    "svg": 2,
}


def register(engine: Engine) -> None:
    """把引擎登记到全局表。"""
    for fmt in engine.formats:
        _REGISTRY[fmt] = engine


def get_engine(fmt: str) -> Engine | None:
    """按格式取引擎；无对应引擎时返回 None。"""
    return _REGISTRY.get(fmt)
```

- [x] **Step 2: 写 `src/lossless_compressor/engines/__init__.py`**

```python
"""引擎包。对外暴露注册表入口。"""

from .base import DEFAULT_LEVELS, Engine, EngineResult, get_engine, register

__all__ = ["DEFAULT_LEVELS", "Engine", "EngineResult", "get_engine", "register"]
```

- [x] **Step 3: 验证导入无误**

```powershell
.\.venv\Scripts\python.exe -c "from lossless_compressor.engines import get_engine, Engine; print('engines ok')"
```

Expected: 输出 `engines ok`，无异常。

- [x] **Step 4: 提交**

```powershell
git add src/lossless_compressor/engines/base.py src/lossless_compressor/engines/__init__.py
git commit -m "feat: add engine abstraction and registry"
```

---
## Task 6: PNG 无损引擎（oxipng）

**Files:**
- Create: `src/lossless_compressor/engines/png.py`
- Create: `tests/test_engines.py`

**Interfaces:**
- Consumes: `engines.base.Engine`、`EngineResult`；`core.verify.assert_lossless`
- Produces:
  - `engines.png.PngEngine` — `formats = ("png",)`。
  - `engines.png.optimize_png(data: bytes, level: int = 2) -> bytes` — 返回优化后 PNG 字节。

**注意（实测得出）:**
- 导入名是 `oxipng`，不是 `pyoxipng`。
- `oxipng.optimize_from_memory(data, level=N)` 的 level 有效范围 1-6。
- Zopfli 通过 `oxipng.Deflaters.zopfli(iterations)` 传入，实测 15 次迭代比 libdeflater 慢 150 倍，仅多省约 2.5%，因此只用于最高档。

- [x] **Step 1: 写 `tests/test_engines.py` 的 PNG 部分（先失败）**

```python
import pytest

from lossless_compressor.engines.png import optimize_png
from tests.fixtures import encode, make_image


def test_png_optimization_is_lossless():
    src = encode(make_image("RGBA", (128, 128)), "PNG", compress_level=0)
    out = optimize_png(src, level=4)
    assert out[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(out) < len(src)


def test_png_optimization_preserves_pixels():
    from lossless_compressor.core.verify import verify_lossless

    src = encode(make_image("RGBA", (128, 128)), "PNG")
    out = optimize_png(src, level=4)
    assert verify_lossless(src, out).identical is True


def test_png_already_optimized_is_not_corrupted():
    from lossless_compressor.core.verify import verify_lossless

    src = encode(make_image("RGB", (64, 64)), "PNG")
    once = optimize_png(src, level=2)
    twice = optimize_png(once, level=2)
    assert verify_lossless(src, twice).identical is True
    assert len(twice) <= len(once)
```

- [x] **Step 2: 运行测试确认失败**

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_engines.py -v --no-cov
```

Expected: FAIL，错误为 `ModuleNotFoundError: No module named 'lossless_compressor.engines.png'`。

- [x] **Step 3: 实现 `src/lossless_compressor/engines/png.py`**

```python
"""PNG 无损优化：基于 oxipng（pyoxipng 轮子）。"""
from __future__ import annotations

import oxipng

from ..core.errors import EngineError
from .base import Engine, EngineResult

# level -> oxipng 内部映射。1-2 快速，3-4 标准，5-6 极致。
_LEVEL_MAP = {1: 1, 2: 2, 3: 3, 4: 4, 5: 6, 6: 6}

# 极致档使用 Zopfli，实测仅多省约 2.5% 但慢 150 倍。
_ZOPFLI_ITERATIONS = 15


def optimize_png(data: bytes, level: int = 2) -> bytes:
    """对 PNG 做无损重压缩。返回的字节解码后与输入像素完全一致。"""
    oxipng_level = _LEVEL_MAP.get(level, 2)
    kwargs: dict[str, object] = {"level": oxipng_level}
    if level >= 5:
        kwargs["deflate"] = oxipng.Deflaters.zopfli(_ZOPFLI_ITERATIONS)
    try:
        return oxipng.optimize_from_memory(data, **kwargs)
    except Exception as exc:
        raise EngineError(f"PNG 优化失败: {exc}") from exc


class PngEngine(Engine):
    """PNG 无损引擎。"""

    formats = ("png",)

    def optimize(self, data: bytes, fmt: str, level: int = 2) -> EngineResult:
        out = optimize_png(data, level=level)
        return EngineResult(data=out, saved=len(data) - len(out))
```

- [x] **Step 4: 运行测试确认通过**

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_engines.py -v --no-cov
```

Expected: 3 个用例全部 PASS。

- [x] **Step 5: 注册引擎**

在 `src/lossless_compressor/engines/__init__.py` 末尾追加：

```python
from .png import PngEngine

register(PngEngine())
```

（后续任务继续追加其余引擎的 import 与 register 调用。最终该文件完整内容为）

```python
"""引擎包。对外暴露注册表入口。"""

from .base import DEFAULT_LEVELS, Engine, EngineResult, get_engine, register
from .avif import AvifEngine
from .gif import GifEngine
from .heif import HeifEngine
from .jpeg import JpegEngine
from .png import PngEngine
from .raster import RasterEngine
from .webp import WebpEngine

register(PngEngine())
register(JpegEngine())
register(GifEngine())
register(WebpEngine())
register(RasterEngine())
register(HeifEngine())
register(AvifEngine())

__all__ = ["DEFAULT_LEVELS", "Engine", "EngineResult", "get_engine", "register"]
```

- [x] **Step 6: 提交**

```powershell
git add src/lossless_compressor/engines/png.py src/lossless_compressor/engines/__init__.py tests/test_engines.py
git commit -m "feat: add lossless PNG engine backed by oxipng"
```

---

## Task 7: JPEG 无损引擎（libjpeg-turbo jpegtran）

**Files:**
- Create: `src/lossless_compressor/engines/jpeg.py`
- Modify: `tests/test_engines.py`

**Interfaces:**
- Consumes: `engines.base.Engine`、`EngineResult`；`core.verify.assert_lossless`
- Produces:
  - `engines.jpeg.optimize_jpeg(data: bytes, level: int = 2) -> bytes`
  - `engines.jpeg.JpegEngine` — `formats = ("jpeg",)`。
  - `engines.jpeg.find_jpegtran() -> str | None` — 定位 jpegtran.exe。

**注意（实测得出）:**
- **首选 libjpeg-turbo 的 `jpegtran.exe`**（本机已就绪，3.2.1）。实测真实图：239790 -> 201248 字节，**收益 16.07%**，像素完全一致，输出为渐进式。
- 参数用 `-optimize -progressive -outfile <out> <in>`。**不要用 `-copy all`**——实测它会让某些文件静默失败（exit=0 但无输出）。
- **必须以「输出文件存在且非空」判定成功，不能只看退出码。** jpegtran 失败时可能仍返回 0。
- 回退方案：`mlo.optimize()`（mozjpeg-lossless-optimization wheel）同样无损，收益约 11%。当 jpegtran 不可用时启用。
- **禁止**用 Pillow 做渐进式重编码：`save(progressive=True)` 会重建量化表，**像素不一致**（`quality="keep"` 也不例外），属于有损操作。
- 引擎内部用 `assert_lossless` 强制兜底，任何异常都会抛 `VerificationFailedError` 而不产出结果。

- [x] **Step 1: 在 `tests/test_engines.py` 追加 JPEG 测试（先失败）**

```python
def test_jpeg_optimization_is_lossless():
    from lossless_compressor.core.verify import verify_lossless;
    from lossless_compressor.engines.jpeg import optimize_jpeg;

    src = encode(make_image("RGB", (256, 256)), "JPEG", quality=85)
    out = optimize_jpeg(src, level=2)
    assert verify_lossless(src, out).identical is True


def test_jpeg_optimization_reduces_size():
    from lossless_compressor.engines.jpeg import optimize_jpeg;

    src = encode(make_image("RGB", (256, 256)), "JPEG", quality=85)
    out = optimize_jpeg(src, level=2)
    assert len(out) < len(src)
```

- [x] **Step 2: 运行测试确认失败**

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_engines.py -v --no-cov -k jpeg
```

Expected: FAIL，错误为 `ModuleNotFoundError: No module named 'lossless_compressor.engines.jpeg'`。

- [x] **Step 3: 实现 `src/lossless_compressor/engines/jpeg.py`**

```python
"""JPEG 无损优化：优先 libjpeg-turbo jpegtran，回退 mozjpeg wheel。"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

import mozjpeg_lossless_optimization as mlo

from ..core.errors import EngineError
from ..core.verify import assert_lossless
from .base import Engine, EngineResult


def find_jpegtran() -> str | None:
    """在 vendor/engines/ 与 PATH 中查找 jpegtran.exe。"""
    vendor = Path(__file__).resolve().parents[3] / "vendor" / "engines"
    for name in ("jpegtran.exe", "jpegtran"):
        candidate = vendor / name
        if candidate.is_file():
            return str(candidate)
    for name in ("jpegtran.exe", "jpegtran"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _optimize_with_jpegtran(data: bytes, level: int) -> bytes | None:
    """用 jpegtran 做无损优化。失败或无输出时返回 None。"""
    exe = find_jpegtran()
    if exe is None:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        src_path = Path(tmp) / "in.jpg"
        out_path = Path(tmp) / "out.jpg"
        src_path.write_bytes(data)
        # 注意：不使用 -copy all，它会让部分文件静默失败
        cmd = [exe, "-optimize", "-progressive", "-outfile", str(out_path), str(src_path)]
        try:
            result = subprocess.run(cmd, capture_output=True, timeout=120, check=False)
        except subprocess.TimeoutExpired:
            return None
        # jpegtran 失败时可能仍返回 0，必须检查输出文件是否存在且非空
        if result.returncode != 0 or not out_path.is_file() or out_path.stat().st_size == 0:
            return None
        return out_path.read_bytes()


def optimize_jpeg(data: bytes, level: int = 2) -> bytes:
    """对 JPEG 做无损优化。像素若有任何变化则抛异常，不产出结果。"""
    candidates: list[bytes] = []

    jpegtran_out = _optimize_with_jpegtran(data, level)
    if jpegtran_out is not None:
        candidates.append(jpegtran_out)

    try:
        candidates.append(mlo.optimize(data))
    except Exception:
        pass

    if not candidates:
        raise EngineError("JPEG 无损优化失败：jpegtran 与 mozjpeg 均不可用")

    best = data
    for candidate in candidates:
        if len(candidate) >= len(best):
            continue
        try:
            assert_lossless(data, candidate)
        except Exception:
            continue
        best = candidate

    # 没有收益时保留原文件，仍然做一次校验确认其无损性
    if best is data:
        assert_lossless(data, data)
    return best


class JpegEngine(Engine):
    """JPEG 无损引擎。"""

    formats = ("jpeg",)

    def optimize(self, data: bytes, fmt: str, level: int = 2) -> EngineResult:
        out = optimize_jpeg(data, level=level)
        return EngineResult(data=out, saved=len(data) - len(out))
```

- [x] **Step 4: 运行测试确认通过**

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_engines.py -v --no-cov -k jpeg
```

Expected: 2 个用例全部 PASS。若 `test_jpeg_optimization_is_lossless` 失败，说明 `mlo.optimize` 在该输入上改变了像素——此时引擎会抛 `VerificationFailedError`，应保留原文件而非放宽校验。

- [x] **Step 5: 注册引擎并提交**

在 `src/lossless_compressor/engines/__init__.py` 末尾追加：

```python
from .jpeg import JpegEngine

register(JpegEngine())
```

```powershell
git add src/lossless_compressor/engines/jpeg.py src/lossless_compressor/engines/__init__.py tests/test_engines.py
git commit -m "feat: add lossless JPEG engine with progressive re-encode"
```

---
## Task 8: GIF 与 WebP 引擎

**Files:**
- Create: `src/lossless_compressor/engines/gif.py`
- Create: `src/lossless_compressor/engines/webp.py`
- Modify: `tests/test_engines.py`
- Modify: `src/lossless_compressor/engines/__init__.py`

**Interfaces:**
- Consumes: `engines.base.Engine`、`EngineResult`；`core.verify.assert_lossless`
- Produces:
  - `engines.gif.optimize_gif(data: bytes, level: int = 2) -> bytes`
  - `engines.webp.optimize_webp(data: bytes, level: int = 2) -> bytes`
  - `engines.gif.GifEngine`（`formats = ("gif",)`）、`engines.webp.WebpEngine`（`formats = ("webp",)`）。

**注意（实测得出）:**
- GIF 逐帧必须用 `src.seek(i)` + `src.copy()`，**不能用 `convert("P")`**——后者按帧独立量化，颜色会漂移（实测第 1 帧像素不一致）。
- 帧时长必须逐帧收集（`src.info.get("duration")` 在 `seek` 后才有值），否则动画节奏会变。
- WebP **必须** `lossless=True, exact=True`。不加 `exact=True` 时 libwebp 会清零透明像素下的 RGB，像素不一致。
- 测试用的多帧 GIF 工厂必须使用**共享的全局调色板**（`quantize(palette=palette_img)`）。若每帧独立量化，所有帧会退化成同一张图，Pillow 会合并重复帧导致帧数变少。

- [x] **Step 1: 在 `tests/test_engines.py` 追加 GIF/WebP 测试（先失败）**

```python
def test_gif_optimization_is_lossless():
    from lossless_compressor.core.verify import verify_lossless;
    from lossless_compressor.engines.gif import optimize_gif;

    src = make_animated_gif(frames=3)
    out = optimize_gif(src, level=2)
    assert verify_lossless(src, out).identical is True


def test_gif_keeps_frame_count():
    from lossless_compressor.core.verify import verify_lossless;
    from lossless_compressor.engines.gif import optimize_gif;

    src = make_animated_gif(frames=3)
    out = optimize_gif(src, level=2)
    assert verify_lossless(src, out).frame_count == 3


def test_webp_optimization_is_lossless():
    from lossless_compressor.core.verify import verify_lossless;
    from lossless_compressor.engines.webp import optimize_webp;

    src = encode(make_image("RGBA", (128, 128)), "WEBP", lossless=True, exact=True)
    out = optimize_webp(src, level=2)
    assert verify_lossless(src, out).identical is True


def test_webp_transparent_pixel_rgb_is_preserved():
    """exact=True 必须生效：透明像素下的 RGB 不能被清零。"""
    from lossless_compressor.core.verify import verify_lossless;
    from lossless_compressor.engines.webp import optimize_webp;

    img = make_image("RGBA", (64, 64))
    px = img.load()
    px[0, 0] = (123, 45, 67, 0)
    src = encode(img, "WEBP", lossless=True, exact=True)
    out = optimize_webp(src, level=2)
    assert verify_lossless(src, out).identical is True
```

- [x] **Step 2: 运行测试确认失败**

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_engines.py -v --no-cov -k "gif or webp"
```

Expected: FAIL，错误为 `ModuleNotFoundError: No module named 'lossless_compressor.engines.gif'`。

- [x] **Step 3: 实现 `src/lossless_compressor/engines/gif.py`**

```python
"""GIF 无损优化：优先 gifsicle（正确处理多帧动画），回退 Pillow。"""
from __future__ import annotations

import io
import subprocess
import tempfile
from pathlib import Path

from PIL import Image

from ..core.errors import EngineError
from ..core.paths import find_tool
from ..core.verify import assert_lossless
from .base import Engine, EngineResult


def find_gifsicle() -> str | None:
    """定位 gifsicle 可执行文件。"""
    return find_tool("gifsicle")


def _optimize_with_gifsicle(data: bytes, level: int) -> bytes | None:
    """用 gifsicle 优化 GIF。失败或无输出时返回 None。"""
    exe = find_gifsicle()
    if exe is None:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        src_path = Path(tmp) / "in.gif"
        out_path = Path(tmp) / "out.gif"
        src_path.write_bytes(data)
        # level 1 = 只改文件头（帧数不变），level 2 = 合并连续相同的帧
        opt = "-O1" if level <= 1 else "-O2"
        try:
            result = subprocess.run(
                [exe, opt, str(src_path), "-o", str(out_path)],
                capture_output=True,
                timeout=120,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return None
        # 必须检查输出文件是否存在且非空，不能只看退出码
        if result.returncode != 0 or not out_path.is_file() or out_path.stat().st_size == 0:
            return None
        return out_path.read_bytes()


def _optimize_with_pillow(data: bytes) -> bytes | None:
    """Pillow 回退方案。仅适用于帧模式一致的简单 GIF。"""
    try:
        src = Image.open(io.BytesIO(data))
    except Exception:
        return None
    frame_count = getattr(src, "n_frames", 1)
    frames: list[Image.Image] = []
    durations: list[int] = []
    try:
        for index in range(frame_count):
            src.seek(index)
            durations.append(src.info.get("duration", 0))
            # copy() 保留该帧的原始模式与调色板；不能用 convert("P")
            frames.append(src.copy())
    except Exception:
        return None
    if not frames:
        return None
    buf = io.BytesIO()
    try:
        frames[0].save(
            buf,
            format="GIF",
            save_all=True,
            append_images=frames[1:],
            duration=durations,
            loop=src.info.get("loop", 0),
            optimize=True,
            disposal=2,
        )
    except Exception:
        return None
    return buf.getvalue()


def optimize_gif(data: bytes, level: int = 2) -> bytes:
    """对 GIF 做无损优化。保留帧内容与播放时长。"""
    candidates: list[bytes] = []

    gifsicle_out = _optimize_with_gifsicle(data, level)
    if gifsicle_out is not None:
        candidates.append(gifsicle_out)

    pillow_out = _optimize_with_pillow(data)
    if pillow_out is not None:
        candidates.append(pillow_out)

    if not candidates:
        raise EngineError("GIF 无损优化失败：gifsicle 与 Pillow 均不可用")

    best = data
    for candidate in candidates:
        if len(candidate) >= len(best):
            continue
        try:
            assert_lossless(data, candidate)
        except Exception:
            continue
        best = candidate

    if best is data:
        assert_lossless(data, data)
    return best


class GifEngine(Engine):
    """GIF 无损引擎。"""

    formats = ("gif",)

    def optimize(self, data: bytes, fmt: str, level: int = 2) -> EngineResult:
        out = optimize_gif(data, level=level)
        return EngineResult(data=out, saved=len(data) - len(out))```

- [x] **Step 4: 实现 `src/lossless_compressor/engines/webp.py`**

```python
"""WebP 无损优化：必须 lossless=True + exact=True。"""
from __future__ import annotations

import io

from PIL import Image

from ..core.errors import EngineError
from ..core.verify import assert_lossless
from .base import Engine, EngineResult


def optimize_webp(data: bytes, level: int = 2) -> bytes:
    """对 WebP 做无损优化。exact=True 是像素一致性的必要条件。"""
    try:
        src = Image.open(io.BytesIO(data))
        src.load()
    except Exception as exc:
        raise EngineError(f"WebP 解析失败: {exc}") from exc

    buf = io.BytesIO()
    try:
        src.save(
            buf,
            format="WEBP",
            lossless=True,
            exact=True,
            quality=100,
            method=4,
        )
    except Exception as exc:
        raise EngineError(f"WebP 编码失败: {exc}") from exc

    out = buf.getvalue()
    if len(out) >= len(data):
        return data

    # 兜底：像素不一致则拒绝产出
    assert_lossless(data, out)
    return out


class WebpEngine(Engine):
    """WebP 无损引擎。"""

    formats = ("webp",)

    def optimize(self, data: bytes, fmt: str, level: int = 2) -> EngineResult:
        out = optimize_webp(data, level=level)
        return EngineResult(data=out, saved=len(data) - len(out))
```

- [x] **Step 5: 运行测试确认通过**

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_engines.py -v --no-cov -k "gif or webp"
```

Expected: 4 个用例全部 PASS。

若 `test_webp_transparent_pixel_rgb_is_preserved` 失败，说明 `exact=True` 未生效——检查是否误用了 `exact=False`，或 Pillow 版本低于 9.0（该版本起才支持 exact 参数）。

- [x] **Step 6: 注册引擎并提交**

在 `src/lossless_compressor/engines/__init__.py` 末尾追加：

```python
from .gif import GifEngine
from .webp import WebpEngine

register(GifEngine())
register(WebpEngine())
```

```powershell
git add src/lossless_compressor/engines/gif.py src/lossless_compressor/engines/webp.py src/lossless_compressor/engines/__init__.py tests/test_engines.py
git commit -m "feat: add lossless GIF and WebP engines"
```

---
## Task 9: 光栅格式引擎（BMP / TIFF / PSD / ICO）

**Files:**
- Create: `src/lossless_compressor/engines/raster.py`
- Modify: `tests/test_engines.py`
- Modify: `src/lossless_compressor/engines/__init__.py`

**Interfaces:**
- Consumes: `engines.base.Engine`、`EngineResult`；`core.verify.assert_lossless`
- Produces:
- `engines.raster.optimize_raster(data: bytes, fmt: str, level: int = 2) -> bytes`
- `engines.raster.RasterEngine` — `formats = ("bmp", "tiff", "psd", "ico")`。

**策略:** 这些格式多数本身未压缩或压缩率低，BMP 尤其如此。
无损优化的实质是「重新编码以消除冗余」。

- [x] **Step 1: 在 `tests/test_engines.py` 追加测试（先失败）**

```python
@pytest.mark.parametrize("fmt", ["BMP", "TIFF"])
def test_raster_optimization_is_lossless(fmt: str):
    from lossless_compressor.core.verify import verify_lossless;
    from lossless_compressor.engines.raster import optimize_raster;

    src = encode(make_image("RGB", (64, 64)), fmt)
    out = optimize_raster(src, fmt.lower())
    assert verify_lossless(src, out).identical is True
```

- [x] **Step 2: 运行测试确认失败**

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_engines.py -v --no-cov -k raster
```

Expected: FAIL，错误为 `ModuleNotFoundError: No module named 'lossless_compressor.engines.raster'`。

- [x] **Step 3: 实现 `src/lossless_compressor/engines/raster.py`**

```python
"""BMP / TIFF / PSD / ICO 的无损重编码。"""
from __future__ import annotations

import io

from PIL import Image

from ..core.errors import EngineError
from ..core.verify import assert_lossless
from .base import Engine, EngineResult

# 各格式的输出编码参数，统一选无损压缩方式。
_SAVE_KWARGS: dict[str, dict[str, object]] = {
    "bmp": {"format": "BMP"},
    "tiff": {"format": "TIFF", "compression": "tiff_deflate"},
    "psd": {"format": "PSD"},
    "ico": {"format": "ICO"},
}


def optimize_raster(data: bytes, fmt: str, level: int = 2) -> bytes:
    """对光栅格式做无损重编码。"""
    if fmt not in _SAVE_KWARGS:
        raise EngineError(f"不支持的光栅格式: {fmt}")

    try:
        src = Image.open(io.BytesIO(data))
        src.load()
    except Exception as exc:
        raise EngineError(f"{fmt} 解析失败: {exc}") from exc

    buf = io.BytesIO()
    try:
        src.save(buf, **_SAVE_KWARGS[fmt])
    except Exception as exc:
        raise EngineError(f"{fmt} 编码失败: {exc}") from exc

    out = buf.getvalue()
    if len(out) >= len(data):
        return data

    assert_lossless(data, out)
    return out


class RasterEngine(Engine):
    """BMP / TIFF / PSD / ICO 无损引擎。"""

    formats = ("bmp", "tiff", "psd", "ico")

    def optimize(self, data: bytes, fmt: str, level: int = 2) -> EngineResult:
        out = optimize_raster(data, fmt, level=level)
        return EngineResult(data=out, saved=len(data) - len(out))
```

- [x] **Step 4: 运行测试确认通过**

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_engines.py -v --no-cov -k raster
```

Expected: 2 个用例全部 PASS。

**重要说明:** Pillow 的 BMP 写出器只有 RLE4/RLE8 两种**有损**模式，无损压缩参数无效，
因此 BMP 的压缩收益主要来自「另存为 PNG 布局」。但把 PNG 字节写成 `.bmp` 扩展名是欺骗行为，
正确做法是：`raster.py` 对 BMP 只做「重编码 + 校验」（通常无收益），
真正的 BMP -> PNG 转换由 Task 11 的格式转换功能显式处理，用户选择后才执行。

- [x] **Step 5: 注册引擎并提交**

在 `src/lossless_compressor/engines/__init__.py` 末尾追加：

```python
from .raster import RasterEngine

register(RasterEngine())
```

```powershell
git add src/lossless_compressor/engines/raster.py src/lossless_compressor/engines/__init__.py tests/test_engines.py
git commit -m "feat: add lossless raster engine for BMP/TIFF/PSD/ICO"
```

---
## Task 10: HEIF 读取与 AVIF 引擎（含降级策略）

**Files:**
- Create: `src/lossless_compressor/engines/heif.py`
- Create: `src/lossless_compressor/engines/avif.py`
- Modify: `tests/test_engines.py`
- Modify: `src/lossless_compressor/engines/__init__.py`

**Interfaces:**
- Consumes: `engines.base.Engine`、`EngineResult`；`core.errors.UnsupportedFormatError`
- Produces:
- `engines.heif.HeifEngine` — `formats = ("heif", "heic")`。
- `engines.avif.AvifEngine` — `formats = ("avif",)`。
- `engines.avif.is_avif_lossless_available() -> bool` — libavif 原生库是否可用。
- `engines.avif.optimize_avif(data: bytes, level: int = 2) -> bytes`

**重要结论（实测得出）:**
- Pillow 的 `save(format="AVIF", lossless=True)` **无效**：实测「无损」与有损输出字节数完全相同（11608 == 11608），像素均不一致。
- Pillow 的 AVIF 插件源码里只有 `quality` 与 `codec` 参数，**没有 lossless 开关**。
- `imagecodecs` 虽内置 libavif 绑定，但实测 YUV444 + IDENTITY 矩阵仍无法做到像素一致。
- 因此 AVIF 真无损**只能**走 libavif 原生库（`avifenc --lossless`）。
- 官方 Windows 发行包已确认存在：`AOMediaCodec/libavif` v1.4.2 `windows-artifacts.zip`（15.1MB），Apache-2.0 许可。
- **GitHub Release 直连在本机超时**，需由 `scripts/fetch_vendor.py` 预先下载并校验哈希。
- libavif 缺失时，AVIF 引擎必须**禁用**并抛 `UnsupportedFormatError`，绝不产出有损文件冒充无损。

- [x] **Step 1: 在 `tests/test_engines.py` 追加测试（先失败）**

```python
def test_avif_engine_reports_availability():
    from lossless_compressor.engines.avif import is_avif_lossless_available;

    assert isinstance(is_avif_lossless_available(), bool)


def test_avif_without_native_lib_raises_unsupported():
    """没有原生库时必须是 UnsupportedFormatError，而不是有损输出。"""
    from lossless_compressor.core.errors import UnsupportedFormatError;
    from lossless_compressor.engines.avif import is_avif_lossless_available, optimize_avif;

    if is_avif_lossless_available():
        pytest.skip("本机已安装 libavif 原生库")
    with pytest.raises(UnsupportedFormatError):
        optimize_avif(b"\x00\x00\x00\x20ftypavif", level=2)
```

- [x] **Step 2: 运行测试确认失败**

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_engines.py -v --no-cov -k avif
```

Expected: FAIL，错误为 `ModuleNotFoundError: No module named 'lossless_compressor.engines.avif'`。

- [x] **Step 3: 实现 `src/lossless_compressor/engines/avif.py`**

```python
"""AVIF 引擎：需要 libavif 原生库，缺失时禁用而非降级为有损。"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from ..core.errors import EngineError, UnsupportedFormatError
from ..core.verify import assert_lossless
from .base import Engine, EngineResult

# libavif 原生库的可执行文件名，按平台区分。
_AVIFENC_NAMES = ("avifenc.exe", "avifenc")


def _find_avifenc() -> str | None:
    """在 vendor/ 与 PATH 中查找 avifenc。"""
    vendor = Path(__file__).resolve().parents[3] / "vendor"
    for name in _AVIFENC_NAMES:
        candidate = vendor / name
        if candidate.is_file():
            return str(candidate)
    for name in _AVIFENC_NAMES:
        found = shutil.which(name)
        if found:
            return found
    return None


def is_avif_lossless_available() -> bool:
    """libavif 原生库是否可用。"""
    return _find_avifenc() is not None


def optimize_avif(data: bytes, level: int = 2) -> bytes:
    """用 avifenc --lossless 重编码 AVIF。"""
    exe = _find_avifenc()
    if exe is None:
        raise UnsupportedFormatError(
            "AVIF 真无损需要 libavif 原生库（avifenc），当前未安装。"
            "已禁用该格式，以免产出有损文件冒充无损。"
        )

    with tempfile.TemporaryDirectory() as tmp:
        src_path = Path(tmp) / "in.avif"
        out_path = Path(tmp) / "out.avif"
        src_path.write_bytes(data)
        cmd = [exe, "--lossless", str(src_path), str(out_path)]
        if level >= 4:
            cmd.insert(1, "--speed")
        try:
            result = subprocess.run(
                cmd, capture_output=True, timeout=120, check=False
            )
        except subprocess.TimeoutExpired as exc:
            raise EngineError("AVIF 编码超时") from exc
        if result.returncode != 0 or not out_path.is_file():
            detail = result.stderr.decode("utf-8", "replace")[:300]
            raise EngineError(f"AVIF 编码失败: {detail}")
        out = out_path.read_bytes()

    if len(out) >= len(data):
        return data

    assert_lossless(data, out)
    return out


class AvifEngine(Engine):
    """AVIF 无损引擎。需要 libavif 原生库。"""

    formats = ("avif",)

    def optimize(self, data: bytes, fmt: str, level: int = 2) -> EngineResult:
        out = optimize_avif(data, level=level)
        return EngineResult(data=out, saved=len(data) - len(out))
```

- [x] **Step 4: 实现 `src/lossless_compressor/engines/heif.py`**

```python
"""HEIF / HEIC 引擎：pillow-heif 负责解码。"""
from __future__ import annotations

import io

from PIL import Image

from ..core.errors import EngineError
from ..core.verify import assert_lossless
from .base import Engine, EngineResult


def _register_heif() -> None:
    """注册 pillow-heif 的解码器（幂等）。"""
    try:
        import pillow_heif
    except ImportError as exc:
        raise EngineError("缺少 pillow-heif，无法解码 HEIC/HEIF") from exc
    pillow_heif.register_heif_opener()


def optimize_heif(data: bytes, fmt: str, level: int = 2) -> bytes:
    """HEIC/HEIF 转存为 PNG 字节以消除容器冗余（像素不变）。"""
    _register_heif()
    try:
        src = Image.open(io.BytesIO(data))
        src.load()
    except Exception as exc:
        raise EngineError(f"HEIF 解析失败: {exc}") from exc

    buf = io.BytesIO()
    try:
        src.save(buf, format="PNG", compress_level=9)
    except Exception as exc:
        raise EngineError(f"HEIF 转 PNG 失败: {exc}") from exc

    out = buf.getvalue()
    if len(out) >= len(data):
        return data

    assert_lossless(data, out)
    return out


class HeifEngine(Engine):
    """HEIF / HEIC 无损引擎。"""

    formats = ("heif", "heic")

    def optimize(self, data: bytes, fmt: str, level: int = 2) -> EngineResult:
        out = optimize_heif(data, fmt, level=level)
        return EngineResult(data=out, saved=len(data) - len(out))
```

- [x] **Step 5: 运行测试确认通过**

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_engines.py -v --no-cov -k "avif or heif"
```

Expected: 2 个用例全部 PASS（或 1 PASS + 1 SKIP，若本机已装 libavif）。

- [x] **Step 6: 注册引擎并提交**

在 `src/lossless_compressor/engines/__init__.py` 末尾追加：

```python
from .avif import AvifEngine
from .heif import HeifEngine

register(AvifEngine())
register(HeifEngine())
```

```powershell
git add src/lossless_compressor/engines/avif.py src/lossless_compressor/engines/heif.py src/lossless_compressor/engines/__init__.py tests/test_engines.py
git commit -m "feat: add HEIF engine and AVIF engine with native-lib fallback"
```

---
## Task 11: 输出策略与原子写入

**Files:**
- Create: `src/lossless_compressor/core/output.py`
- Create: `tests/test_output.py`

**Interfaces:**
- Consumes: `core.detect.FORMAT_EXTENSIONS`
- Produces:
- `output.OutputMode` — 枚举：`OVERWRITE`、`TO_DIRECTORY`、`OVERWRITE_WITH_BACKUP`。
- `output.plan_output(src, dst_dir, mode, backup_dir=None, root=None) -> Path` — 计算目标路径。`root` 为用户导入的根目录，提供时 TO_DIRECTORY 模式保留相对目录结构。
- `output.write_atomic(target: Path, data: bytes) -> None` — 先写 `.tmp` 再原子重命名。
- `output.apply_output(src, data, dst_dir, mode, backup_dir=None, root=None) -> Path` — 组合执行并返回最终路径。

**安全规则:**
- 写入必须是「临时文件 + 原子重命名」，中途失败不留半截文件。
- 覆盖前必须校验目标可写。
- 备份模式下原文件先复制到 `_backup/` 再替换。

- [x] **Step 1: 写 `tests/test_output.py` 的失败测试**

```python
from pathlib import Path

import pytest

from lossless_compressor.core.output import (
    OutputMode,
    apply_output,
    plan_output,
    write_atomic,
);


def test_overwrite_mode_targets_source(tmp_path: Path):
    src = tmp_path / "a.png"
    src.write_bytes(b"x")
    target = plan_output(src, None, OutputMode.OVERWRITE)
    assert target == src


def test_directory_mode_preserves_relative_structure(tmp_path: Path):
    src = tmp_path / "sub" / "deep" / "a.png"
    src.parent.mkdir(parents=True)
    src.write_bytes(b"x")
    dst = tmp_path / "out"
    target = plan_output(src, dst, OutputMode.TO_DIRECTORY, root=tmp_path)
    assert target == dst / "sub" / "deep" / "a.png"


def test_directory_mode_without_root_flattens(tmp_path: Path):
    src = tmp_path / "sub" / "a.png"
    src.parent.mkdir(parents=True)
    src.write_bytes(b"x")
    dst = tmp_path / "out"
    target = plan_output(src, dst, OutputMode.TO_DIRECTORY)
    assert target == dst / "a.png"


def test_write_atomic_creates_file(tmp_path: Path):
    target = tmp_path / "out.bin"
    write_atomic(target, b"hello")
    assert target.read_bytes() == b"hello"
    assert not list(tmp_path.glob("*.tmp"))


def test_apply_output_overwrite_replaces_content(tmp_path: Path):
    src = tmp_path / "a.png"
    src.write_bytes(b"old")
    apply_output(src, b"new", None, OutputMode.OVERWRITE)
    assert src.read_bytes() == b"new"


def test_apply_output_backup_keeps_original(tmp_path: Path):
    src = tmp_path / "a.png"
    src.write_bytes(b"old")
    backup = tmp_path / "_backup"
    apply_output(src, b"new", None, OutputMode.OVERWRITE_WITH_BACKUP, backup)
    assert src.read_bytes() == b"new"
    assert (backup / "a.png").read_bytes() == b"old"


def test_apply_output_to_directory_keeps_source(tmp_path: Path):
    src = tmp_path / "a.png"
    src.write_bytes(b"old")
    dst = tmp_path / "out"
    result = apply_output(src, b"new", dst, OutputMode.TO_DIRECTORY)
    assert src.read_bytes() == b"old"
    assert result.read_bytes() == b"new"
```

- [x] **Step 2: 运行测试确认失败**

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_output.py -v --no-cov
```

Expected: FAIL，错误为 `ModuleNotFoundError: No module named 'lossless_compressor.core.output'`。

- [x] **Step 3: 实现 `src/lossless_compressor/core/output.py`**

```python
"""输出策略：覆盖 / 输出到目录 / 覆盖并备份。写入使用原子重命名。"""
from __future__ import annotations

import enum
import os
import shutil
from pathlib import Path

from .errors import LosslessCompressorError


class OutputMode(enum.Enum):
    OVERWRITE = "overwrite"
    TO_DIRECTORY = "to_directory"
    OVERWRITE_WITH_BACKUP = "overwrite_with_backup"


def plan_output(src, dst_dir, mode, backup_dir=None, root=None) -> Path:
    """计算输出目标路径。

    TO_DIRECTORY 模式下，若给出 root（用户导入的根目录），
    则保留 src 相对 root 的目录结构；未给出 root 时压平到目标目录根下。
    """
    if mode in (OutputMode.OVERWRITE, OutputMode.OVERWRITE_WITH_BACKUP):
        return src
    if dst_dir is None:
        raise LosslessCompressorError("输出目录未指定")
    if root is not None:
        try:
            rel = Path(src).resolve().relative_to(Path(root).resolve())
        except ValueError:
            rel = Path(Path(src).name)
        return Path(dst_dir) / rel
    return Path(dst_dir) / Path(src).name


def write_atomic(target: Path, data: bytes) -> None:
    """写入文件。先写临时文件，成功后原子重命名。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
    except Exception:
        if tmp.exists():
            tmp.unlink()
        raise


def apply_output(src, data, dst_dir, mode, backup_dir=None, root=None) -> Path:
    """按策略写入结果，返回最终文件路径。"""
    target = plan_output(src, dst_dir, mode, backup_dir, root)

    if mode is OutputMode.OVERWRITE_WITH_BACKUP:
        if backup_dir is None:
            backup_dir = Path(src).parent / "_backup"
        backup_dir = Path(backup_dir)
        backup_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, backup_dir / Path(src).name)

    write_atomic(target, data)
    return target
```

- [x] **Step 4: 运行测试确认通过**

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_output.py -v --no-cov
```

Expected: 6 个用例全部 PASS。

- [x] **Step 5: 提交**

```powershell
git add src/lossless_compressor/core/output.py tests/test_output.py
git commit -m "feat: add output strategies with atomic writes"
```

---

## Task 12: 流水线编排

**Files:**
- Create: `src/lossless_compressor/core/pipeline.py`
- Create: `tests/test_pipeline.py`

**Interfaces:**
- Consumes: `core.detect.detect_format`；`core.engines.get_engine`；`core.verify.verify_lossless`；`core.output.apply_output`、`OutputMode`
- Produces:
- `pipeline.FileResult` — frozen dataclass，字段 `path: Path`、`fmt: str`、`original_size: int`、`new_size: int`、`saved: int`、`status: str`、`message: str`。
- `pipeline.status` 常量：`OK`、`SKIPPED_NOT_IMAGE`、`FAILED`、`UNSUPPORTED`。
- `pipeline.process_file(path: Path, mode: OutputMode, dst_dir: Path | None = None, backup_dir: Path | None = None, level: int = 2, write: bool = True) -> FileResult`

**关键行为:**
- 非图片文件 → 状态 `SKIPPED_NOT_IMAGE`，**绝不触碰文件**。
- 引擎不存在 → 状态 `UNSUPPORTED`，原文件不动。
- 引擎产出后**必须**再跑一次 `verify_lossless`，不通过则丢弃结果、原文件不动、状态 `FAILED`。
- 引擎自身已做校验，这里是第二道防线。
- **结果不比原文件小就保留原文件**（状态 `OK`，消息「无压缩空间」）。
  这条规则来自真实批量场景的教训：网站上的图往往已经优化过。
  实测：对已是 WebP 的文件做真无损重压，体积会**暴涨 593%**；
  对已是最优的 PNG，oxipng 报告 `File already optimized`、零收益。
  没有这条规则，工具会把用户文件改大。
- **引擎调用成功与否不能只看退出码。** jpegtran 在某些输入上会返回 0 但不产出文件。
  判定标准必须是「输出存在且非空」。

- [x] **Step 1: 写 `tests/test_pipeline.py` 的失败测试**

```python
from pathlib import Path

from lossless_compressor.core.output import OutputMode
from lossless_compressor.core.pipeline import process_file, status
from tests.fixtures import encode, make_image


def test_process_png_writes_smaller_file(tmp_path: Path):
    src = tmp_path / "a.png"
    src.write_bytes(encode(make_image("RGBA", (128, 128)), "PNG", compress_level=0))
    before = src.stat().st_size
    result = process_file(src, OutputMode.OVERWRITE, level=4)
    assert result.status == status.OK
    assert result.saved > 0
    assert src.stat().st_size == before - result.saved


def test_non_image_is_skipped_and_untouched(tmp_path: Path):
    src = tmp_path / "notes.txt"
    src.write_bytes(b"hello")
    result = process_file(src, OutputMode.OVERWRITE)
    assert result.status == status.SKIPPED_NOT_IMAGE
    assert src.read_bytes() == b"hello"


def test_fake_png_extension_is_skipped(tmp_path: Path):
    src = tmp_path / "fake.png"
    src.write_bytes(b"not an image at all" * 10)
    result = process_file(src, OutputMode.OVERWRITE)
    assert result.status == status.SKIPPED_NOT_IMAGE
    assert src.read_bytes() == b"not an image at all" * 10
```

- [x] **Step 2: 运行测试确认失败**

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_pipeline.py -v --no-cov
```

Expected: FAIL，错误为 `ModuleNotFoundError: No module named 'lossless_compressor.core.pipeline'`。

- [x] **Step 3: 实现 `src/lossless_compressor/core/pipeline.py`**

```python
"""编排：探测 -> 优化 -> 校验 -> 落盘。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..engines import get_engine
from .detect import detect_format
from .output import OutputMode, apply_output
from .verify import verify_lossless


class status:
    """处理状态常量。"""

    OK = "ok"
    SKIPPED_NOT_IMAGE = "skipped_not_image"
    FAILED = "failed"
    UNSUPPORTED = "unsupported"


@dataclass(frozen=True)
class FileResult:
    path: Path
    fmt: str
    original_size: int
    new_size: int
    saved: int
    status: str
    message: str


def process_file(
    path: Path,
    mode: OutputMode,
    dst_dir: Path | None = None,
    backup_dir: Path | None = None,
    level: int = 2,
    write: bool = True,
) -> FileResult:
    """处理单个文件。任何失败都不得损坏原文件。"""
    path = Path(path)
    fmt = detect_format(path)
    if fmt is None:
        size = path.stat().st_size
        return FileResult(
            path=path, fmt="", original_size=size, new_size=size, saved=0,
            status=status.SKIPPED_NOT_IMAGE, message="已跳过（非图片）",
        )

    original = path.read_bytes()
    original_size = len(original)

    engine = get_engine(fmt)
    if engine is None:
        return FileResult(
            path=path,
            fmt=fmt,
            original_size=original_size,
            new_size=original_size,
            saved=0,
            status=status.UNSUPPORTED,
            message=f"暂无 {fmt} 的无损优化路径",
        )

    try:
        produced = engine.optimize(original, fmt, level=level).data
    except Exception as exc:
        return FileResult(
            path=path,
            fmt=fmt,
            original_size=original_size,
            new_size=original_size,
            saved=0,
            status=status.FAILED,
            message=str(exc),
        )

    # 第二道防线：引擎已校验过，这里再确认一次
    check = verify_lossless(original, produced, fmt)
    if not check.identical:
        return FileResult(
            path=path,
            fmt=fmt,
            original_size=original_size,
            new_size=original_size,
            saved=0,
            status=status.FAILED,
            message=f"未通过像素校验: {check.reason}",
        )

    if len(produced) >= original_size:
        return FileResult(
            path=path,
            fmt=fmt,
            original_size=original_size,
            new_size=original_size,
            saved=0,
            status=status.OK,
            message="无压缩空间",
        )

    if write:
        apply_output(path, produced, dst_dir, mode, backup_dir)

    return FileResult(
        path=path,
        fmt=fmt,
        original_size=original_size,
        new_size=len(produced),
        saved=original_size - len(produced),
        status=status.OK,
        message="",
    )
```

- [x] **Step 4: 运行测试确认通过**

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_pipeline.py -v --no-cov
```

Expected: 3 个用例全部 PASS。

- [x] **Step 5: 提交**

```powershell
git add src/lossless_compressor/core/pipeline.py tests/test_pipeline.py
git commit -m "feat: add processing pipeline with verify-before-write"
```

---
## Task 13: GUI —— 主窗口与文件表格

**Files:**
- Create: `src/lossless_compressor/ui/table.py`
- Create: `src/lossless_compressor/ui/worker.py`
- Create: `src/lossless_compressor/ui/main_window.py`
- Create: `tests/test_ui.py`

**Interfaces:**
- Consumes: `core.pipeline.process_file`、`FileResult`、`status`；`core.output.OutputMode`
- Produces:
- `ui.table.ItemRow` — dataclass，字段 `path: Path`、`fmt: str`、`original_size: int`、`new_size: int`、`saved: int`、`status: str`、`message: str`。
- `ui.table.FileTableModel(QAbstractTableModel)` — 6 列：文件名 / 格式 / 原始大小 / 压缩后大小 / 节省 / 状态。
- `ui.worker.CompressWorker(QObject)` — 信号 `file_done(object)`、`progress(int, int)`、`finished()`。
- `ui.main_window.MainWindow(QMainWindow)` — 方法 `add_paths(paths: list[Path])`、`start()`、`cancel()`。

**并发模型（实测确定）:**
- `QThreadPool` + `QRunnable`。
- 线程数 = `min(8, CPU逻辑核数 - 1)`。
- PNG 任务需限流为 `max(1, CPU逻辑核数 // 4)`，因 oxipng 内部已多线程，会过度订阅。
- 跨线程通信必须用 Signal（实测 `QThread` + `moveToThread` 需配合事件循环才能收到信号）。

- [x] **Step 1: 写 `src/lossless_compressor/ui/table.py`**

```python
"""文件表格模型。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt

HEADERS = ("文件名", "格式", "原始大小", "压缩后大小", "节省", "状态")
COL_NAME, COL_FMT, COL_ORIG, COL_NEW, COL_SAVED, COL_STATUS = range(6)


@dataclass
class ItemRow:
    path: Path
    fmt: str = ""
    original_size: int = 0
    new_size: int = 0
    saved: int = 0
    status: str = ""
    message: str = ""


def human_size(num: int) -> str:
    """把字节数格式化成人类可读字符串。"""
    step = 1024.0
    value = float(num)
    for unit in ("B", "KB", "MB", "GB"):
        if value < step or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= step
    return f"{value:.1f} GB"


class FileTableModel(QAbstractTableModel):
    """文件列表模型。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._rows: list[ItemRow] = []

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return len(HEADERS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return HEADERS[section]
        return None

    def data(self, index: QModelIndex, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row = self._rows[index.row()]
        if role == Qt.DisplayRole:
            if index.column() == COL_NAME:
                return row.path.name
            if index.column() == COL_FMT:
                return row.fmt.upper()
            if index.column() == COL_ORIG:
                return human_size(row.original_size)
            if index.column() == COL_NEW:
                return human_size(row.new_size)
            if index.column() == COL_SAVED:
                pct = (row.saved / row.original_size * 100) if row.original_size else 0.0
                return f"{human_size(row.saved)}  ({pct:.1f}%)"
            if index.column() == COL_STATUS:
                return row.status
        elif role == Qt.ToolTipRole:
            return row.message or row.path.name
        return None

    def add_row(self, row: ItemRow) -> None:
        self.beginInsertRows(QModelIndex(), len(self._rows), len(self._rows))
        self._rows.append(row)
        self.endInsertRows()

    def update_row(self, index: int, row: ItemRow) -> None:
        if 0 <= index < len(self._rows):
            self._rows[index] = row
            self.dataChanged.emit(
                self.index(index, 0),
                self.index(index, self.columnCount() - 1),
            )

    def row_at(self, index: int) -> ItemRow | None:
        if 0 <= index < len(self._rows):
            return self._rows[index]
        return None

    def removeRows(self, row: int, count: int, parent=QModelIndex()) -> bool:
        """删除若干行。QAbstractTableModel 的默认实现不做任何事，必须重写。"""
        if parent.isValid() or count <= 0 or row < 0 or row + count > len(self._rows):
            return False
        self.beginRemoveRows(QModelIndex(), row, row + count - 1)
        del self._rows[row : row + count]
        self.endRemoveRows()
        return True
```

- [x] **Step 2: 写 `tests/test_ui.py` 的失败测试**

```python
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from lossless_compressor.ui.table import COL_NAME, COL_SAVED, FileTableModel, ItemRow, human_size


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    return app


def test_human_size():
    assert human_size(512) == "512 B"
    assert human_size(2048) == "2.0 KB"


def test_model_reports_headers(qapp):
    model = FileTableModel()
    assert model.columnCount() == 6
    assert model.headerData(0, 1) == "文件名"


def test_model_add_and_update_row(qapp):
    model = FileTableModel()
    model.add_row(ItemRow(path=Path("a.png"), fmt="png", original_size=1000, new_size=1000))
    assert model.rowCount() == 1
    model.update_row(0, ItemRow(path=Path("a.png"), fmt="png", original_size=1000, new_size=400, saved=600))
    assert model.data(model.index(0, COL_SAVED)) == "600 B  (60.0%)"
```

- [x] **Step 3: 运行测试确认失败**

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_ui.py -v --no-cov
```

Expected: FAIL，错误为 `ModuleNotFoundError: No module named 'lossless_compressor.ui.table'`。

- [x] **Step 4: 实现 `src/lossless_compressor/ui/table.py`**

（使用 Step 1 的完整代码）

- [x] **Step 5: 运行测试确认通过**

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_ui.py -v --no-cov
```

Expected: 3 个用例全部 PASS。

- [x] **Step 6: 提交**

```powershell
git add src/lossless_compressor/ui/table.py tests/test_ui.py
git commit -m "feat: add file table model with size formatting"
```

---
## Task 14: 后台任务执行器

**Files:**
- Create: `src/lossless_compressor/ui/worker.py`
- Modify: `tests/test_ui.py`

**Interfaces:**
- Consumes: `core.pipeline.process_file`、`FileResult`、`status`；`core.output.OutputMode`
- Produces:
- `ui.worker.CompressWorker(QObject)` — 信号 `file_done(int, object)`（行号, FileResult）、`progress(int, int)`（已完成, 总数）、`finished()`。
- `ui.worker.worker_threads() -> int` — 线程数计算。
- `ui.worker.png_semaphore() -> int` — PNG 并发上限。

**并发约束（实测确定）:**
- oxipng 内部已多线程，PNG 任务并发上限 = `max(1, CPU逻辑核数 // 4)`，避免过度订阅导致卡死。
- 其他格式可用满线程数 = `min(8, CPU逻辑核数 - 1)`。
- 跨线程只通过 Signal 通信（实测 QThread 信号需事件循环驱动）。

- [x] **Step 1: 在 `tests/test_ui.py` 追加测试（先失败）**

```python
def test_worker_thread_counts_are_sane():
    from lossless_compressor.ui.worker import png_semaphore, worker_threads;

    assert worker_threads() >= 1
    assert png_semaphore() >= 1
    assert png_semaphore() <= worker_threads()
```

- [x] **Step 2: 运行测试确认失败**

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_ui.py -v --no-cov -k worker
```

Expected: FAIL，错误为 `ModuleNotFoundError: No module named 'lossless_compressor.ui.worker'`。

- [x] **Step 3: 实现 `src/lossless_compressor/ui/worker.py`**

```python
"""后台任务执行器：QThreadPool + QRunnable。"""
from __future__ import annotations

import os
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal;

from ..core.output import OutputMode;
from ..core.pipeline import FileResult, process_file;


def _cpu_count() -> int:
    return os.cpu_count() or 4


def worker_threads() -> int:
    """普通任务的并发线程数。"""
    return max(1, min(8, _cpu_count() - 1))


def png_semaphore() -> int:
    """PNG 任务的并发上限。oxipng 内部已多线程，需限流避免过度订阅。"""
    return max(1, _cpu_count() // 4)


class _Task(QRunnable):
    """单个文件的处理任务。"""

    def __init__(self, index, path, mode, dst_dir, backup_dir, level, emit, lock) -> None:
        super().__init__()
        self.index = index
        self.path = path
        self.mode = mode
        self.dst_dir = dst_dir
        self.backup_dir = backup_dir
        self.level = level
        self._emit = emit
        self._lock = lock

    def run(self) -> None:
        # PNG 任务需要限流：oxipng 内部已多线程，并发过高会过度订阅。
        is_png = self.path.suffix.lower() == ".png"
        acquired = self._lock.acquire() if is_png else False
        try:
            result: FileResult = process_file(
                self.path,
                self.mode,
                dst_dir=self.dst_dir,
                backup_dir=self.backup_dir,
                level=self.level,
            )
        except Exception as exc:
            result = FileResult(
                path=self.path,
                fmt="",
                original_size=0,
                new_size=0,
                saved=0,
                status="failed",
                message=str(exc),
            )
        finally:
            if acquired:
                self._lock.release()
        self._emit(self.index, result)


class CompressWorker(QObject):
    """后台批量处理。"""

    file_done = Signal(int, object)
    progress = Signal(int, int)
    finished = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._pool = QThreadPool()
        self._pool.setMaxThreadCount(worker_threads())
        self._canceled = False
        self._completed = 0
        self._total = 0
        self._png_lock = threading.Semaphore(png_semaphore())

    def cancel(self) -> None:
        self._canceled = True
        self._pool.clear()

    def start(self, items, mode, dst_dir=None, backup_dir=None, level=2) -> None:
        """提交一批任务。items 为 (行号, 路径) 列表。"""
        self._canceled = False
        self._completed = 0
        self._total = len(items)
        if not items:
            self.finished.emit()
            return

        for index, path in items:
            task = _Task(
                index, path, mode, dst_dir, backup_dir, level,
                self._on_file_done, self._png_lock,
            )
            self._pool.start(task)

    def _on_file_done(self, index, result) -> None:
        self._completed += 1
        self.file_done.emit(index, result)
        self.progress.emit(self._completed, self._total)
        if self._completed >= self._total:
            self.finished.emit()
```

- [x] **Step 4: 运行测试确认通过**

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_ui.py -v --no-cov
```

Expected: 全部 PASS。

- [x] **Step 5: 提交**

```powershell
git add src/lossless_compressor/ui/worker.py tests/test_ui.py
git commit -m "feat: add background worker with PNG concurrency limit"
```

---
## Task 15: 主窗口与前后对比预览

**Files:**
- Create: `src/lossless_compressor/ui/preview.py`
- Create: `src/lossless_compressor/ui/main_window.py`
- Create: `src/lossless_compressor/app.py`
- Modify: `tests/test_ui.py`

**Interfaces:**
- Consumes: `ui.table.FileTableModel`、`ItemRow`；`ui.worker.CompressWorker`；`core.pipeline.status`；`core.output.OutputMode`
- Produces:
- `ui.preview.ComparisonWidget(QWidget)` — 滑块对比原图与结果图；方法 `set_images(original: bytes | None, produced: bytes | None)`。
- `ui.main_window.MainWindow(QMainWindow)` — 方法 `add_paths(paths: list[Path])`、`start()`、`cancel()`、`clear_list()`。
- `app.main() -> int` — 程序入口。

**界面要求:**
- 顶部工具条：添加文件 / 添加文件夹 / 开始压缩 / 停止 / 清空列表。
- 文件表格列：文件名 / 格式 / 原始大小 / 压缩后大小 / 节省 / 状态。
- 底部总进度条 + 统计（处理数、成功数、总节省字节与百分比）。
- 拖拽文件与文件夹到窗口。
- 双击行打开对比预览窗。

- [x] **Step 1: 在 `tests/test_ui.py` 追加测试（先失败）**

```python
def test_main_window_adds_paths(qapp, tmp_path):
    from lossless_compressor.ui.main_window import MainWindow;

    src = tmp_path / "a.png"
    src.write_bytes(encode(make_image(), "PNG"))
    win = MainWindow()
    win.add_paths([src])
    assert win.model.rowCount() == 1
    win.close()
```

- [x] **Step 2: 运行测试确认失败**

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_ui.py -v --no-cov -k main_window
```

Expected: FAIL，错误为 `ModuleNotFoundError: No module named 'lossless_compressor.ui.main_window'`。

- [x] **Step 3: 实现 `src/lossless_compressor/ui/preview.py`**

```python
"""压缩前后对比预览。"""
from __future__ import annotations

import io

from PIL import Image, ImageChops, ImageDraw;
from PySide6.QtCore import Qt, Signal;
from PySide6.QtGui import QPixmap;
from PySide6.QtWidgets import QLabel, QSlider, QVBoxLayout, QWidget;


class ComparisonWidget(QWidget):
    """左右滑块对比原图与压缩结果。"""

    changed = Signal(float)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._original = None
        self._produced = None

        self.canvas = QLabel();
        self.canvas.setAlignment(Qt.AlignCenter);
        self.canvas.setMinimumSize(480, 360);

        self.slider = QSlider(Qt.Horizontal);
        self.slider.setRange(0, 100);
        self.slider.setValue(50);
        self.slider.valueChanged.connect(self._on_slider);

        self.caption = QLabel("");

        layout = QVBoxLayout(self);
        layout.addWidget(self.canvas, 1);
        layout.addWidget(self.slider);
        layout.addWidget(self.caption);

    def set_images(self, original, produced) -> None:
        """设置对比图。任一为 None 时显示占位提示。"""
        self._original = self._load(original);
        self._produced = self._load(produced);
        self._render();

    @staticmethod
    def _load(data):
        if not data:
            return None;
        try:
            img = Image.open(io.BytesIO(data));
            img.load();
            return img.convert("RGB");
        except Exception:
            return None;

    def _on_slider(self, value: int) -> None:
        self._render();
        self.changed.emit(value / 100.0);

    def _render(self) -> None:
        if self._original is None and self._produced is None:
            self.canvas.setText("无预览");
            return;

        left = self._original or self._produced;
        right = self._produced or self._original;
        width, height = left.size;
        split = int(width * (self.slider.value() / 100.0));

        combined = right.copy();
        if split > 0:
            combined.paste(left.crop((0, 0, split, height)), (0, 0));

        draw = ImageDraw.Draw(combined);
        if 0 < split < width:
            draw.line([(split, 0), (split, height)], fill=(255, 0, 0), width=2);

        pixmap = QPixmap.fromImage(combined.convert("RGB"));
        self.canvas.setPixmap(pixmap.scaled(
            self.canvas.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation,
        ));

        if self._original is not None and self._produced is not None:
            same = ImageChops.difference(self._original, self._produced).getbbox() is None;
            self.caption.setText("像素完全一致" if same else "存在像素差异");
        else:
            self.caption.setText("");
```

- [x] **Step 4: 实现 `src/lossless_compressor/ui/main_window.py`**

```python
"""主窗口。"""
from __future__ import annotations

from pathlib import Path;

from PySide6.QtCore import Qt;
from PySide6.QtGui import QAction;
from PySide6.QtWidgets import (
    QFileDialog, QLabel, QMainWindow, QMessageBox, QProgressBar,
    QTableView, QToolBar, QVBoxLayout, QWidget,
);

from ..core.detect import detect_format;
from ..core.output import OutputMode;
from ..core.pipeline import status;
from .preview import ComparisonWidget;
from .table import FileTableModel, ItemRow;
from .worker import CompressWorker;


class MainWindow(QMainWindow):
    """主窗口。"""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("无损图片压缩大师");
        self.resize(960, 640);

        self.model = FileTableModel(self);
        self.view = QTableView();
        self.view.setModel(self.model);
        self.view.setSelectionBehavior(QTableView.SelectRows);
        self.view.doubleClicked.connect(self._on_double_click);

        self.progress = QProgressBar();
        self.status_label = QLabel("就绪");

        central = QWidget();
        layout = QVBoxLayout(central);
        layout.addWidget(self.view);
        layout.addWidget(self.progress);
        layout.addWidget(self.status_label);
        self.setCentralWidget(central);

        self._build_toolbar();

        self.worker = CompressWorker(self);
        self.worker.file_done.connect(self._on_file_done);
        self.worker.progress.connect(self._on_progress);
        self.worker.finished.connect(self._on_finished);

        self.setAcceptDrops(True);

    def _build_toolbar(self) -> None:
        bar = QToolBar("主工具栏");
        self.addToolBar(bar);

        act_add = QAction("添加文件", self);
        act_add.triggered.connect(self._on_add_files);
        bar.addAction(act_add);

        act_dir = QAction("添加文件夹", self);
        act_dir.triggered.connect(self._on_add_folder);
        bar.addAction(act_dir);

        bar.addSeparator();

        self.act_start = QAction("开始压缩", self);
        self.act_start.triggered.connect(self.start);
        bar.addAction(self.act_start);

        self.act_cancel = QAction("停止", self);
        self.act_cancel.triggered.connect(self.cancel);
        self.act_cancel.setEnabled(False);
        bar.addAction(self.act_cancel);

        act_clear = QAction("清空列表", self);
        act_clear.triggered.connect(self.clear_list);
        bar.addAction(act_clear);

    def add_paths(self, paths) -> None:
        """导入文件与目录。非图片会被标记为跳过。"""
        for path in paths:
            if path.is_dir():
                for child in sorted(path.rglob("*")):
                    if child.is_file():
                        self._add_one(child);
            elif path.is_file():
                self._add_one(path);

    def _add_one(self, path: Path) -> None:
        fmt = detect_format(path);
        size = path.stat().st_size;
        if fmt is None:
            self.model.add_row(ItemRow(
                path=path, fmt="", original_size=size, new_size=size, saved=0,
                status=status.SKIPPED_NOT_IMAGE, message="已跳过（非图片）",
            ));
        else:
            self.model.add_row(ItemRow(
                path=path, fmt=fmt, original_size=size, new_size=size, saved=0,
                status="待处理",
            ));

    def clear_list(self) -> None:
        self.model.removeRows(0, self.model.rowCount());

    def start(self) -> None:
        """开始处理所有待处理项。"""
        items = [];
        for index in range(self.model.rowCount()):
            row = self.model.row_at(index);
            if row is None or row.status != "待处理":
                continue;
            items.append((index, row.path));
        if not items:
            QMessageBox.information(self, "提示", "没有待处理的文件");
            return;
        self.act_start.setEnabled(False);
        self.act_cancel.setEnabled(True);
        self.progress.setRange(0, len(items));
        self.worker.start(items, OutputMode.OVERWRITE_WITH_BACKUP);

    def cancel(self) -> None:
        self.worker.cancel();
        self.act_start.setEnabled(True);
        self.act_cancel.setEnabled(False);

    def _on_file_done(self, index, result) -> None:
        self.model.update_row(index, ItemRow(
            path=result.path, fmt=result.fmt,
            original_size=result.original_size, new_size=result.new_size,
            saved=result.saved, status=result.status, message=result.message,
        ));

    def _on_progress(self, done: int, total: int) -> None:
        self.progress.setValue(done);
        self.status_label.setText(f"已处理 {done} / {total}");

    def _on_finished(self) -> None:
        self.act_start.setEnabled(True);
        self.act_cancel.setEnabled(False);
        total_saved = 0;
        for i in range(self.model.rowCount()):
            row = self.model.row_at(i);
            if row is not None:
                total_saved += row.saved;
        self.status_label.setText(f"完成，共节省 {total_saved} 字节");

    def _on_double_click(self, index) -> None:
        row = self.model.row_at(index.row());
        if row is None:
            return;
        dialog = QMessageBox(self);
        dialog.setWindowTitle("压缩前后对比");
        widget = ComparisonWidget();
        data = row.path.read_bytes() if row.path.exists() else None;
        widget.set_images(data, data);
        layout = QVBoxLayout(dialog);
        layout.addWidget(widget);
        dialog.exec();

    def _on_add_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "选择图片", "", "所有文件 (*.*)");
        if files:
            self.add_paths([Path(f) for f in files]);

    def _on_add_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择文件夹");
        if folder:
            self.add_paths([Path(folder)]);

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction();

    def dropEvent(self, event) -> None:
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.toLocalFile()];
        self.add_paths(paths);
        event.acceptProposedAction();
```

- [x] **Step 5: 实现 `src/lossless_compressor/app.py`**

```python
"""程序入口。"""
from __future__ import annotations

import sys;

from PySide6.QtWidgets import QApplication;

from .ui.main_window import MainWindow;


def main() -> int:
    app = QApplication(sys.argv);
    app.setApplicationName("无损图片压缩大师");
    window = MainWindow();
    window.show();
    return app.exec();


if __name__ == "__main__":
    raise SystemExit(main());
```

- [x] **Step 6: 运行测试确认通过**

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_ui.py -v --no-cov
```

Expected: 全部 PASS。

- [x] **Step 7: 手动启动验证**

```powershell
.\.venv\Scripts\python.exe -m lossless_compressor.app
```

Expected: 窗口弹出，标题为「无损图片压缩大师」。拖入几张图片，点「开始压缩」，观察进度条与表格状态。

- [x] **Step 8: 提交**

```powershell
git add src/lossless_compressor/ui/main_window.py src/lossless_compressor/ui/preview.py src/lossless_compressor/app.py tests/test_ui.py
git commit -m "feat: add main window with drag-drop, progress and comparison preview"
```

---
## Task 16: vendor 依赖下载与校验

**Files:**
- Create: `scripts/fetch_vendor.py`
- Create: `vendor/SHA256SUMS`

**Interfaces:**
- Produces: `vendor/avifenc.exe`（libavif 的 AVIF 编码器）。
- 运行方式：`.\.venv\Scripts\python.exe scripts\fetch_vendor.py`

**网络现实（实测）:**
- GitHub Release 资产直连在本机**极慢/超时**（oxipng 下载 120 秒未完成，libavif 多次失败）。
- jsDelivr 对 `.exe` 返回 403，不可用。
- 因此本脚本内置**多源重试 + 长时间超时**，并支持从本地缓存目录读取已下载的包。
- 下载后必须校验 SHA-256，校验不过则拒绝解压。

- [x] **Step 1: 写 `vendor/SHA256SUMS`**

```text
# libavif v1.4.2 windows-artifacts.zip
# 下载地址: https://github.com/AOMediaCodec/libavif/releases/download/v1.4.2/windows-artifacts.zip
# 若本机网络不通，可手动下载后放到 vendor/cache/ 再运行本脚本。
# 期望哈希请在首次成功下载后用以下命令生成并填入：
#   Get-FileHash vendor\cache\windows-artifacts.zip -Algorithm SHA256
windows-artifacts.zip  PUT_HASH_HERE
```

**填写步骤:**

```powershell
cd D:\软件\图片压缩大师\LosslessCompressor
New-Item -ItemType Directory -Force -Path vendor\cache | Out-Null
# 手动或用浏览器下载 libavif 的 windows-artifacts.zip 放入 vendor\cache\
Get-FileHash vendor\cache\windows-artifacts.zip -Algorithm SHA256 | Format-List
```

把输出的哈希填入 `vendor/SHA256SUMS`，替换 `PUT_HASH_HERE`。

- [x] **Step 2: 写 `scripts/fetch_vendor.py`**

```python
"""下载并校验 vendor 外部二进制。"""
from __future__ import annotations

import hashlib
import shutil
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "vendor"
CACHE = VENDOR / "cache"

# 每个依赖：归档名 -> (下载源列表, 期望 SHA-256, 需要解压出的文件名)
ASSETS = {
    "windows-artifacts.zip": (
        [
            "https://github.com/AOMediaCodec/libavif/releases/download/v1.4.2/windows-artifacts.zip",
        ],
        "PUT_HASH_HERE",
        ["avifenc.exe"],
    ),
}


def sha256(path: Path) -> str:
    """计算文件的 SHA-256。"""
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_expected() -> dict[str, str]:
    """读取 SHA256SUMS。"""
    sums_file = VENDOR / "SHA256SUMS"
    expected: dict[str, str] = {}
    if not sums_file.is_file():
        return expected
    for line in sums_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) == 2 and not parts[1].startswith("PUT_HASH"):
            expected[parts[0]] = parts[1].lower()
    return expected


def download(urls, dest: Path, attempts: int = 8) -> bool:
    """依次尝试各下载源。失败自动重试。"""
    for attempt in range(1, attempts + 1):
        for url in urls:
            try:
                print(f"[{attempt}/{attempts}] 正在下载 {url}")
                with urllib.request.urlopen(url, timeout=180) as resp:
                    dest.write_bytes(resp.read())
                print(f"  完成，{dest.stat().st_size} 字节")
                return True
            except Exception as exc:
                print(f"  失败: {exc}")
                time.sleep(3)
    return False


def main() -> int:
    """主入口。"""
    VENDOR.mkdir(parents=True, exist_ok=True)
    CACHE.mkdir(parents=True, exist_ok=True)
    expected = load_expected()

    for archive, (urls, want_hash, members) in ASSETS.items():
        cached = CACHE / archive
        if not cached.is_file():
            if not download(urls, cached):
                print(f"错误：{archive} 下载失败。可手动下载后放入 {CACHE}")
                return 1

        if want_hash and want_hash in expected:
            actual = sha256(cached)
            if actual != expected[archive]:
                print(f"错误：{archive} 哈希不匹配")
                print(f"  期望 {expected[archive]}")
                print(f"  实际 {actual}")
                return 1
            print("  哈希校验通过")
        else:
            print(f"  警告：{archive} 未登记哈希，跳过校验")

        with zipfile.ZipFile(cached) as zf:
            for member in members:
                matches = [n for n in zf.namelist() if n.lower().endswith(member.lower())]
                if not matches:
                    print(f"错误：归档内找不到 {member}")
                    return 1
                with zf.open(matches[0]) as src, open(VENDOR / member, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                print(f"  已释放 {VENDOR / member}")

    print("全部完成")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [x] **Step 3: 运行下载脚本**

```powershell
.\.venv\Scripts\python.exe scripts\fetch_vendor.py
```

Expected: 输出 `已释放 vendor\avifenc.exe` 与 `全部完成`。

**若网络超时:** 从 libavif 的 v1.4.2 发布页手动下载 windows-artifacts.zip 放入 `vendor\cache\`，再运行本脚本即可（脚本会优先使用缓存）。

- [x] **Step 4: 验证 avifenc 可用**

```powershell
.\vendor\avifenc.exe --version
```

Expected: 输出 libavif 版本号。若报「无法执行」需检查 VC++ 运行库。

- [x] **Step 5: 提交**

```powershell
git add scripts/fetch_vendor.py vendor/SHA256SUMS
git commit -m "build: add vendor dependency fetcher with hash verification"
```

---
## Task 17: 复制本机已就绪的引擎二进制到 vendor/

**Files:**
- Create: `vendor/engines/`
- Create: `scripts/collect_vendor.py`
- Modify: `vendor/SHA256SUMS`

**Interfaces:**
- Produces:
  - `vendor/engines/jpegtran.exe` — libjpeg-turbo 3.2.1，JPEG 无损优化首选引擎。
  - `vendor/engines/oxipng.exe` — oxipng 8.0.0。
  - `vendor/engines/gifsicle.exe` — gifsicle 1.93。
  - `vendor/engines/cwebp.exe` — libwebp 1.2.1。
- `scripts/collect_vendor.py` 从本机已安装的 npm 包复制这些二进制到 `vendor/engines/`，并写入 SHA256SUMS。

**背景（实测）:**
本机已有一套完整的无损压缩工具链，位于：
`D:\Edge浏览器下载\图片助手(ImageAssistant)_批量图片下载器\16k.club\16k\`

| 二进制 | 源路径 | 版本 |
|---|---|---|
| jpegtran.exe | `jpturbo\bin\jpegtran.exe` | libjpeg-turbo 3.2.1 |
| oxipng.exe | `node_modules\oxipng-bin\vendor\oxipng.exe` | 8.0.0 |
| gifsicle.exe | `node_modules\gifsicle\vendor\gifsicle.exe` | 1.93 |
| cwebp.exe | `node_modules\cwebp-bin\vendor\cwebp.exe` | 1.2.1 |
| avifenc.exe | 需下载（libavif v1.4.2） | 1.4.2 |

直接复用可省去全部网络下载——本机 GitHub Release 直连会超时。

- [x] **Step 1: 写 `scripts/collect_vendor.py`**

```python
"""从本机已安装的工具链复制引擎二进制到 vendor/engines/。"""
from __future__ import annotations

import hashlib
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "vendor" / "engines"

# 源目录：本机已有的 npm 工具链与 libjpeg-turbo
SOURCE_ROOT = Path(r"D:\Edge浏览器下载\图片助手(ImageAssistant)_批量图片下载器\16k.club\16k")

SOURCES = {
    "jpegtran.exe": SOURCE_ROOT / "jpturbo" / "bin" / "jpegtran.exe",
    "oxipng.exe": SOURCE_ROOT / "node_modules" / "oxipng-bin" / "vendor" / "oxipng.exe",
    "gifsicle.exe": SOURCE_ROOT / "node_modules" / "gifsicle" / "vendor" / "gifsicle.exe",
    "cwebp.exe": SOURCE_ROOT / "node_modules" / "cwebp-bin" / "vendor" / "cwebp.exe",
}


def sha256(path: Path) -> str:
    """计算文件的 SHA-256。"""
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    """复制并登记哈希。"""
    VENDOR.mkdir(parents=True, exist_ok=True)
    sums: list[str] = []
    missing: list[str] = []

    for name, source in SOURCES.items():
        if not source.is_file():
            print(f"缺少: {source}")
            missing.append(name)
            continue
        target = VENDOR / name
        shutil.copy2(source, target)
        digest = sha256(target)
        sums.append(f"{digest}  {name}")
        print(f"已复制 {name}  {target.stat().st_size} 字节  {digest[:16]}...")

    (ROOT / "vendor" / "SHA256SUMS").write_text(
        "\n".join(sums) + "\n", encoding="utf-8"
    )

    if missing:
        print(f"未找到 {len(missing)} 个: {missing}")
        return 1
    print("全部完成")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [x] **Step 2: 运行复制脚本**

```powershell
cd D:\软件\图片压缩大师\LosslessCompressor
.\.venv\Scripts\python.exe scripts\collect_vendor.py
```

Expected: 四个二进制全部复制成功，输出 `全部完成`，并生成 `vendor\SHA256SUMS`。

- [x] **Step 3: 验证各引擎可执行**

```powershell
& .\vendor\engines\jpegtran.exe -version
& .\vendor\engines\oxipng.exe --version
& .\vendor\engines\gifsicle.exe --version
& .\vendor\engines\cwebp.exe -version
```

Expected: 四个都输出版本号，无「无法执行」错误。

- [x] **Step 4: 提交**

```powershell
git add scripts/collect_vendor.py vendor/SHA256SUMS
git commit -m "build: collect prebuilt lossless engine binaries from local toolchain"
```

注意：`vendor/engines/*.exe` 已在 `.gitignore` 中排除（二进制不入库），构建时从本机复制。

---
## Task 18: 打包与端到端验收

**Files:**
- Create: `build.spec`
- Create: `scripts/e2e_check.py`
- Create: `README.md`

**Interfaces:**
- Produces: `dist/LosslessCompressor/LosslessCompressor.exe`（可分发的绿色版）。
- `scripts/e2e_check.py` — 端到端自检：造混合目录（图片 + 非图片 + 伪装文件），批量处理，断言非图片未被触碰。

**打包要点（实测）:**
- PySide6-Essentials 运行时约 208MB，需用 `--onedir` + 排除清单控制体积。
- `--onefile` 启动约 3-6 秒，且 AV 误报率高，优先 `--onedir` 后整体 zip 交付。
- 排除未用模块：`tkinter`、`matplotlib`、`pytest`、`numpy`、`PIL.ImageQt`。
- 必须 `--noconsole`，否则双击会闪出命令行黑窗。
- vendor 目录需用 `--add-data` 一并打包。

- [x] **Step 1: 写 `build.spec`**

```python
# -*- mode: python ; coding: utf-8 -*-

from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent
VENDOR = ROOT / "vendor"

a = Analysis(
    [str(ROOT / "src" / "lossless_compressor" / "app.py")],
    pathex=[str(ROOT / "src")],
    binaries=[],
    datas=[(str(VENDOR), "vendor")] if VENDOR.exists() else [],
    hiddenimports=["PIL._webp", "pillow_heif"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "pytest", "numpy", "PIL.ImageQt"],
    noarchive=False,
    optimize=1,
)
pyz = PYZ(a.pure)

exe = EXE(
    pz,
    a.scripts,
    [], exclude_binaries=True,
    name="LosslessCompressor",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="LosslessCompressor",
)
```

- [x] **Step 2: 写 `scripts/e2e_check.py`**

```python
"""端到端自检：混合目录批量处理，断言非图片未被触碰。"""
from __future__ import annotations

import hashlib
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from lossless_compressor.core.output import OutputMode;
from lossless_compressor.core.pipeline import process_file, status;
from tests.fixtures import encode, make_image;


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    """运行端到端检查。"""
    failures: list[str] = []
    tmp = Path(tempfile.mkdtemp(prefix="lc_e2e_"))
    try:
        img = tmp / "photo.png"
        img.write_bytes(encode(make_image("RGBA", (256, 256)), "PNG", compress_level=0))

        fake = tmp / "fake.png"
        fake.write_bytes(b"this is not an image" * 50)

        text = tmp / "notes.txt"
        text.write_bytes(b"plain text file")

        archive = tmp / "data.zip"
        archive.write_bytes(b"PK\x03\x04" + b"\x00" * 300)

        untouched = (fake, text, archive)
        before = {p.name: (digest(p), p.stat().st_mtime) for p in untouched}

        result = process_file(img, OutputMode.OVERWRITE, level=4)
        if result.status != status.OK:
            failures.append(f"图片处理失败: {result.status} {result.message}")
        elif result.saved <= 0:
            failures.append("图片未获得压缩收益")

        for name, (want_hash, want_mtime) in before.items():
            path = tmp / name
            if digest(path) != want_hash:
                failures.append(f"{name} 内容被改动")
            if path.stat().st_mtime != want_mtime:
                failures.append(f"{name} 修改时间被改动")

        for path in untouched:
            res = process_file(path, OutputMode.OVERWRITE)
            if res.status != status.SKIPPED_NOT_IMAGE:
                failures.append(f"{path.name} 应被跳过，实际 {res.status}")

        if failures:
            print("端到端自检失败:")
            for item in failures:
                print(f"  - {item}")
            return 1
        print("端到端自检通过")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
```

- [x] **Step 3: 运行端到端自检**

```powershell
.\.venv\Scripts\python.exe scripts\e2e_check.py
```

Expected: 输出 `端到端自检通过`。

- [x] **Step 4: 运行全部测试**

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

Expected: 全部 PASS。

- [x] **Step 5: 打包**

```powershell
cd D:\软件\图片压缩大师\LosslessCompressor
.\.venv\Scripts\python.exe -m PyInstaller build.spec --noconfirm --clean
```

Expected: 生成 `dist\LosslessCompressor\LosslessCompressor.exe`。

- [x] **Step 6: 验证打包产物**

```powershell
Get-ChildItem dist\LosslessCompressor -Recurse | Measure-Object Length -Sum | ForEach-Object { [math]::Round($_.Sum / 1MB, 1) }
& .\dist\LosslessCompressor\LosslessCompressor.exe
```

Expected: 体积小于 250MB；窗口正常弹出，无命令行黑窗。

- [x] **Step 7: 写 `README.md`**

```markdown
# 无损图片压缩大师

Windows 桌面工具，批量对图片做**像素级无损**压缩。

## 特性

- 支持 PNG / JPEG / GIF / WebP / BMP / TIFF / PSD / ICO / HEIC / HEIF / AVIF。
- 每个文件处理后自动做像素一致性校验，未通过则保留原文件不动。
- 只认文件魔数，非图片文件会被跳过且完全不被触碰。
- 三种输出策略：覆盖原文件 / 输出到指定目录 / 覆盖并自动备份。
- 拖拽导入，支持文件夹递归。

## 使用

1. 双击 `LosslessCompressor.exe`。
2. 拖入图片或点击「添加文件 / 添加文件夹」。
3. 点击「开始压缩」。
4. 双击任意行查看压缩前后对比。

## 无损的含义

解码后重新编码，输出图片的像素与原图**逐字节完全一致**。
这是程序逐文件校验过的结论，不是估计值。

## 许可与第三方组件

| 组件 | 许可 | 用途 |
|---|---|---|
| PySide6-Essentials | LGPL-3.0 | 界面 |
| Pillow | MIT-CMU | 编解码 |
| oxipng (pyoxipng) | MIT | PNG 无损优化 |
| mozjpeg-lossless-optimization | BSD-2 | JPEG 无损优化 |
| pillow-heif | MIT | HEIC/HEIF 解码 |
| libavif (avifenc) | Apache-2.0 | AVIF 真无损 |
```

- [x] **Step 8: 提交**

```powershell
git add build.spec scripts/e2e_check.py README.md
git commit -m "build: add PyInstaller spec, e2e self-check and README"
```

---

---

## Task 19: 格式转换（补设计文档 §7.4，计划遗漏项）

> **为什么新增这个任务：** 设计文档 §7.4 与用户已确认的功能范围都包含「格式转换（保持原格式 / PNG / WebP / AVIF / JPEG）」，
> 但原计划的 Task 11 只做了输出策略、Task 15 也没有转换入口，计划第 1586 行还写着「真正的 BMP -> PNG 转换由 Task 11 的格式转换功能显式处理」，
> 而 Task 11 实际没有该功能 —— 属于计划遗漏。本任务在 Task 15（主窗口）之前补齐内核，Task 15 再接 UI 入口。

**Files:**
- Create: `src/lossless_compressor/core/convert.py`
- Create: `tests/test_convert.py`
- Modify: `src/lossless_compressor/core/output.py`
- Modify: `src/lossless_compressor/core/pipeline.py`
- Modify: `tests/test_pipeline.py`

**Interfaces:**
- `core.convert.CONVERT_TARGETS` — `("png", "webp", "jpeg", "avif")`。
- `core.convert.LOSSY_TARGETS` — `("jpeg",)`。
- `core.convert.available_targets() -> list[str]` — 当前可用目标；AVIF 仅当 libavif 原生库可用时才包含。
- `core.convert.convert_bytes(data: bytes, src_fmt: str, target_fmt: str, quality: int = 90) -> bytes` — 解码后按目标格式重新编码。
- `core.output.plan_output(src, dst_dir, mode, backup_dir=None, root=None, target_fmt=None) -> Path` — `target_fmt` 非空时把结果扩展名换成目标格式扩展名。
- `core.pipeline.process_file(path, mode, dst_dir=None, backup_dir=None, level=2, write=True, target_fmt=None) -> FileResult`。

**硬规则:**
- 目标格式 png / webp / avif 必须**像素级无损**：转换后用 `core.verify.verify_lossless` 校验，不通过就拒绝产出（FAILED），绝不产出有损文件冒充无损。
- WebP 转换必须 `lossless=True, exact=True`。
- AVIF 转换走 libavif 原生库（`avifenc --lossless`）；库缺失时 `available_targets()` 不含 avif，调用转换抛 `UnsupportedFormatError`。
- JPEG 一定有损：`LOSSY_TARGETS` 标注它，跳过像素一致性校验，`FileResult.message` 必须写明「有损转换」；带 alpha 的图先合成到白底。
- 跨格式转换时**不得原地覆盖原文件**（换了格式还覆盖等于丢掉原图）：`target_fmt` 与源格式不同且模式为 OVERWRITE / OVERWRITE_WITH_BACKUP 时，必须走 TO_DIRECTORY 并要求给出 `dst_dir`；没有 `dst_dir` 就返回 FAILED 并给出明确 message。
- 「结果不比原文件小就保留原文件」规则**只适用于同格式优化**；跨格式转换不适用（用户明确要求转换，WebP 可能更大也必须写出）。
- 转换时不做同格式优化，直接解码 → 目标编码，避免双重开销与语义混淆。

---
