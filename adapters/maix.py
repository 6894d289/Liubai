"""Compatibility with the Sipeed MaixPy example's 14-byte detection record.

Wire layout only. This module does not open a server, device or capture API.
See reports/reuse.md for commit, offsets and the original decoder discrepancy.
"""
from dataclasses import dataclass
import math
import struct


DETECTION = struct.Struct("<hhHHHf")


@dataclass(frozen=True)
class Detection:
    x: int
    y: int
    w: int
    h: int
    class_id: int
    score: float

    def __post_init__(self):
        if not self.w or not self.h or not math.isfinite(self.score) or not 0 <= self.score <= 1:
            raise ValueError("无效目标")


def decode(payload):
    if not isinstance(payload,bytes) or len(payload)%DETECTION.size:
        raise ValueError("目标记录长度不是 14 字节的整数倍")
    return tuple(Detection(*fields) for fields in DETECTION.iter_unpack(payload))


def encode(objects):
    return b"".join(DETECTION.pack(o.x,o.y,o.w,o.h,o.class_id,o.score) for o in objects)
