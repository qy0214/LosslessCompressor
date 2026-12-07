# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""压缩前后对比预览。

Pillow 13 没有 PIL.ImageQt，PySide6 也不会隐式把 PIL 图像转成 QImage，
因此必须手动构造 QImage（RGBA8888 逐像素存储）后再生成 QPixmap。
QPixmap 只能在 GUI 线程创建，所以转换只在 widget 的方法里做。
"""
from __future__ import annotations

import io

from PIL import Image, ImageDraw
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QLabel, QSlider, QVBoxLayout, QWidget

CAPTION_SAME = "像素完全一致"
CAPTION_DIFF = "存在像素差异"
CAPTION_ONLY_ORIGINAL = "仅显示原图（尚无压缩结果）"
CAPTION_ONLY_PRODUCED = "仅显示压缩结果（原图不可用）"
CAPTION_EMPTY = "无预览"


def pil_to_pixmap(img: Image.Image) -> QPixmap:
    """把 PIL 图像转成 QPixmap。

    手动构造 QImage：PySide6 不会隐式转换 PIL 图像，
    直接 QPixmap.fromImage(pil_image) 会抛 TypeError。
    """
    rgba = img.convert("RGBA")
    width, height = rgba.size
    raw = rgba.tobytes("raw", "RGBA")
    qimg = QImage(raw, width, height, width * 4, QImage.Format_RGBA8888)
    # QImage 不拷贝底层缓冲，必须立刻复制一份，否则 raw 释放后像素会损坏
    return QPixmap.fromImage(qimg.copy())


def images_identical(left: Image.Image, right: Image.Image) -> bool:
    """判断两张图片解码后是否逐像素一致。

    直接比对 RGBA 像素字节：Pillow 的 getbbox() 对 RGBA 图只看 alpha 通道，
    会把 alpha 相同但 RGB 不同的两张图误判为一致。
    """
    if left.size != right.size or left.mode != right.mode:
        return False
    try:
        return left.tobytes() == right.tobytes()
    except Exception:
        return False


class ComparisonWidget(QWidget):
    """左右滑块对比原图与压缩结果。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._original: Image.Image | None = None
        self._produced: Image.Image | None = None

        self.canvas = QLabel()
        self.canvas.setAlignment(Qt.AlignCenter)
        self.canvas.setMinimumSize(480, 360)

        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 100)
        self.slider.setValue(50)
        self.slider.valueChanged.connect(self._on_slider)

        self.caption = QLabel(CAPTION_EMPTY)

        layout = QVBoxLayout(self)
        layout.addWidget(self.canvas, 1)
        layout.addWidget(self.slider)
        layout.addWidget(self.caption)

    # -- 对外接口 ---------------------------------------------------------
    def set_images(self, original: bytes | None, produced: bytes | None) -> None:
        """设置对比图。任一为 None 时显示占位提示。"""
        self._original = self._load(original)
        self._produced = self._load(produced)
        self._render()

    # -- 内部实现 ---------------------------------------------------------
    @staticmethod
    def _load(data: bytes | None) -> Image.Image | None:
        if not data:
            return None
        try:
            img = Image.open(io.BytesIO(data))
            img.load()
            # 用 RGBA 比对：alpha 通道也是像素的一部分，不能丢掉
            return img.convert("RGBA")
        except Exception:
            return None

    def _on_slider(self, value: int) -> None:
        self._render()

    def _render(self) -> None:
        if self._original is None and self._produced is None:
            self.canvas.setPixmap(QPixmap())
            self.canvas.setText("无预览")
            self.caption.setText(CAPTION_EMPTY)
            return

        left = self._original or self._produced
        right = self._produced or self._original
        width, height = left.size
        split = int(width * (self.slider.value() / 100.0))

        combined = right.copy()
        if split > 0:
            combined.paste(left.crop((0, 0, split, height)), (0, 0))

        draw = ImageDraw.Draw(combined)
        if 0 < split < width:
            draw.line([(split, 0), (split, height)], fill=(255, 0, 0), width=2)

        pixmap = pil_to_pixmap(combined)
        box = self.canvas.size()
        if box.width() <= 0 or box.height() <= 0:
            box = pixmap.size()
        self.canvas.setText("")
        self.canvas.setPixmap(pixmap.scaled(box, Qt.KeepAspectRatio, Qt.SmoothTransformation))

        self.caption.setText(self._caption_text())

    def _caption_text(self) -> str:
        if self._original is not None and self._produced is not None:
            if images_identical(self._original, self._produced):
                return CAPTION_SAME
            return CAPTION_DIFF
        if self._original is not None:
            return CAPTION_ONLY_ORIGINAL
        if self._produced is not None:
            return CAPTION_ONLY_PRODUCED
        return CAPTION_EMPTY
