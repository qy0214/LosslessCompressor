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