# -*- coding: utf-8 -*-
r"""端到端自检：混合目录批量处理，断言非图片未被触碰、格式只认魔数。

检查项：
1. 真图片（PNG）确实被压缩，状态 ok，且解码后像素逐字节一致。
2. 非图片（伪装 PNG 的文本 / .txt / .zip）：**先让流水线真的处理一遍**，
   再断言处理前后的 hash 与 mtime 完全不变，且状态是 skipped_not_image。
   （顺序很关键：必须先处理、后比对，否则比对发生在「还没被碰」之前，断言恒真。）
3. 扩展名是 .png 但内容是 JPEG 魔数的文件，按魔数判定为 jpeg 处理，
   既不当作 png，也不被跳过。
4. 反向：扩展名是 .jpg 但内容是 PNG 魔数的文件，按魔数判定为 png。
5. mozjpeg（可选依赖）缺席时，JPEG 优化仍必须靠 jpegtran 主路径成功且像素级无损。

用法（任意工作目录均可）：
    .\.venv\Scripts\python.exe scripts\e2e_check.py
"""
from __future__ import annotations

import hashlib
import io
import shutil
import sys
import tempfile
from pathlib import Path

# 仓库根与 src 都放进 sys.path，保证从任意工作目录运行都能 import。
ROOT = Path(__file__).resolve().parents[1]
for _entry in (str(ROOT / "src"), str(ROOT)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from lossless_compressor.core.output import OutputMode
from lossless_compressor.core.pipeline import process_file, status
from tests.fixtures import encode, make_image


def digest(path: Path) -> str:
    """文件内容的 sha256。"""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def pixels(data: bytes) -> bytes:
    """解码成 RGBA 像素，用于逐字节一致性比对。"""
    from PIL import Image

    with Image.open(io.BytesIO(data)) as img:
        return img.convert("RGBA").tobytes()


def main() -> int:
    """运行端到端检查，返回 0 表示全部通过。"""
    failures: list[str] = []
    tmp = Path(tempfile.mkdtemp(prefix="lc_e2e_"))
    try:
        # -- 真图片：PNG（故意不压缩，oxipng 一定有收益）------------------
        img = tmp / "photo.png"
        img_bytes = encode(make_image("RGBA", (256, 256)), "PNG", compress_level=0)
        img.write_bytes(img_bytes)

        # -- 非图片：伪装成 PNG 的文本 / .txt / .zip ------------------------
        fake = tmp / "fake.png"
        fake.write_bytes(b"this is not an image" * 50)

        text = tmp / "notes.txt"
        text.write_bytes(b"plain text file")

        archive = tmp / "data.zip"
        archive.write_bytes(b"PK\x03\x04" + b"\x00" * 300)

        untouched = (fake, text, archive)

        # 基线必须在**处理之前**采集：处理后要拿它来比对
        before = {p.name: (digest(p), p.stat().st_mtime) for p in untouched}

        # 1) 真图片被压缩
        result = process_file(img, OutputMode.OVERWRITE, level=4)
        if result.status != status.OK:
            failures.append(f"图片处理失败: {result.status} {result.message}")
        elif result.saved <= 0:
            failures.append("图片未获得压缩收益")
        else:
            # 无损口径：输出解码后必须与原图逐字节一致
            if pixels(img.read_bytes()) != pixels(img_bytes):
                failures.append("PNG 压缩后像素与原图不一致（不是像素级无损）")

        # 2) 非图片必须真的走一遍流水线（而不是「假装没被处理过」）
        skipped = {}
        for path in untouched:
            res = process_file(path, OutputMode.OVERWRITE)
            skipped[path.name] = res.status

        # 3) 处理**之后**再比对 hash 与 mtime：
        #    顺序反过来（先比对后处理）会让这条断言恒真，发现不了处理过程中的改写。
        for name, (want_hash, want_mtime) in before.items():
            path = tmp / name
            if digest(path) != want_hash:
                failures.append(f"{name} 处理后内容被改动")
            if path.stat().st_mtime != want_mtime:
                failures.append(f"{name} 处理后修改时间被改动")

        # 4) 非图片必须被明确标记为跳过
        for name, got in skipped.items():
            if got != status.SKIPPED_NOT_IMAGE:
                failures.append(f"{name} 应被跳过，实际 {got}")

        # 5) 扩展名 .png 但内容是 JPEG 魔数 -> 按魔数当作 jpeg 处理
        mislabeled = tmp / "mislabeled.png"
        mislabeled.write_bytes(encode(make_image("RGB", (256, 256)), "JPEG", quality=95))
        res = process_file(mislabeled, OutputMode.OVERWRITE, write=False)
        if res.status == status.SKIPPED_NOT_IMAGE:
            failures.append("JPEG 魔数的 .png 文件被当成了非图片")
        elif res.fmt != "jpeg":
            failures.append(f"JPEG 魔数的 .png 文件被判定为 {res.fmt!r}，应为 'jpeg'")
        elif res.status != status.OK:
            failures.append(f"JPEG 魔数的 .png 文件处理失败: {res.status} {res.message}")

        # 6) 反向：扩展名 .jpg 但内容是 PNG 魔数 -> 判定为 png
        mislabeled2 = tmp / "mislabeled.jpg"
        mislabeled2.write_bytes(img_bytes)
        res2 = process_file(mislabeled2, OutputMode.OVERWRITE, write=False)
        if res2.status == status.SKIPPED_NOT_IMAGE:
            failures.append("PNG 魔数的 .jpg 文件被当成了非图片")
        elif res2.fmt != "png":
            failures.append(f"PNG 魔数的 .jpg 文件被判定为 {res2.fmt!r}，应为 'png'")
        elif res2.status != status.OK:
            failures.append(f"PNG 魔数的 .jpg 文件处理失败: {res2.status} {res2.message}")

        # 7) mozjpeg 是可选依赖：它缺席时 JPEG 优化仍必须能靠 jpegtran 主路径成功
        missing = sys.modules.get("mozjpeg_lossless_optimization", False)
        sys.modules["mozjpeg_lossless_optimization"] = None
        try:
            from lossless_compressor.engines.jpeg import optimize_jpeg

            jpeg_data = encode(make_image("RGB", (128, 128)), "JPEG", quality=90)
            out = optimize_jpeg(jpeg_data, level=4)
            if not out:
                failures.append("mozjpeg 缺席时 JPEG 优化没有产出")
            elif pixels(out) != pixels(jpeg_data):
                failures.append("mozjpeg 缺席时 JPEG 优化结果不是像素级无损")
        except Exception as exc:
            failures.append(f"mozjpeg 缺席时 JPEG 优化失败: {exc}")
        finally:
            if missing is False:
                sys.modules.pop("mozjpeg_lossless_optimization", None)
            else:
                sys.modules["mozjpeg_lossless_optimization"] = missing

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