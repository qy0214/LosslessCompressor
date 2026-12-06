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