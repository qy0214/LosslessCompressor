# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""ISOBMFF（HEIF / HEIC / AVIF）容器位深解析。

位深判断只认文件头里的编码配置盒，不依赖 Pillow 解码后的模式：
Pillow 只能解出 8 位像素，源图若是 10/12 位，靠解码结果看不出精度损失。

盒结构依据 ISO/IEC 14496-12（ISO Base Media File Format）；
规范出处汇总见 docs/REFERENCES.md。
"""
from __future__ import annotations


def _iter_boxes(data: bytes, start: int = 0, end: int | None = None):
    """遍历 ISOBMFF 盒子，产出 (类型, 负载)。"""
    if end is None:
        end = len(data)
    offset = start
    while offset + 8 <= end:
        length = int.from_bytes(data[offset : offset + 4], "big")
        btype = data[offset + 4 : offset + 8]
        header = 8
        if length == 1:
            if offset + 16 > end:
                return
            length = int.from_bytes(data[offset + 8 : offset + 16], "big")
            header = 16
        elif length == 0:
            length = end - offset
        if length < header or offset + length > end:
            return
        yield btype, data[offset + header : offset + length]
        offset += length


def _plausible_box(data: bytes, type_offset: int) -> bool:
    """粗略校验某处 4 字节类型名是否真的位于盒子头中（避免在数据区误匹配）。"""
    if type_offset < 4:
        return False
    length = int.from_bytes(data[type_offset - 4 : type_offset], "big")
    if length == 0:
        # length == 0 表示盒子延伸到文件尾，无法据此证明 4 字节类型名在盒头上，
        # 收紧为不接受，避免在 mdat 数据区误匹配。
        return False
    if length == 1:
        return type_offset + 12 <= len(data)
    return 8 <= length and type_offset - 4 + length <= len(data)


def _av1c_bit_depth(payload: bytes) -> int | None:
    """从 av1C 盒负载解析 AV1 的位深。

    AV1CodecConfigurationRecord 只有一种布局，位深标志只出现在 byte2：

    - byte0 = marker(1) | version(7) = 0x81；
    - byte1 = seq_profile(3) | seq_level_idx_0(5)（**与位深无关，不参与推算**）；
    - byte2 = seq_tier(1) | high_bitdepth(1) | twelve_bit(1) | monochrome(1)
      | chroma_subsampling_x(1) | chroma_subsampling_y(1)
      | chroma_sample_position(2)。

    因此 high_bitdepth = byte2 & 0x40、twelve_bit = byte2 & 0x20：
    twelve_bit 为 1 -> 12 位，high_bitdepth 为 1 -> 10 位，否则 8 位。
    """
    if len(payload) < 3 or payload[0] != 0x81:
        return None
    byte2 = payload[2]
    if byte2 & 0x20:  # twelve_bit
        return 12
    if byte2 & 0x40:  # high_bitdepth
        return 10
    return 8


def isobmff_bit_depth(data: bytes) -> int | None:
    """从 ISOBMFF 容器（HEIF/HEIC/AVIF）嗅探位深：pixi / av1C / hvcC。

    多条路径都能给出深度时取更大的那个（宁可拒绝也不放过精度损失）。
    无法确认时返回 None。
    """
    depths: list[int] = []

    # pixi：FullBox，num_channels + 每个通道的位深
    index = data.find(b"pixi")
    if index != -1 and _plausible_box(data, index):
        payload = index + 4
        if payload + 5 <= len(data):
            count = data[payload + 4]
            bits = data[payload + 5 : payload + 5 + count]
            if count and len(bits) == count and all(b in (1, 2, 4, 8, 10, 12, 16) for b in bits):
                depths.append(max(bits))

    # av1C：AV1CodecConfigurationRecord
    index = data.find(b"av1C")
    if index != -1 and _plausible_box(data, index):
        payload = index + 4
        depth = _av1c_bit_depth(data[payload : payload + 16])
        if depth is not None:
            depths.append(depth)

    # hvcC：HEVCDecoderConfigurationRecord，bitDepthLumaMinus8 在负载偏移 17
    index = data.find(b"hvcC")
    if index != -1 and _plausible_box(data, index):
        payload = index + 4
        if payload + 18 <= len(data) and data[payload] == 0x01:
            depth = data[payload + 17] + 8
            if depth in (8, 10, 12):
                depths.append(depth)

    return max(depths) if depths else None
