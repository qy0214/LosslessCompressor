# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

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