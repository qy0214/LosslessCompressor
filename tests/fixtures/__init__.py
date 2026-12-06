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