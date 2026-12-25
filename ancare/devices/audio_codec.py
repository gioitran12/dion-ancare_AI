"""Pure-Python ITU-T G.711 u-law / A-law codec helpers (Python 3.11-3.13+ compatible, zero C deps)."""
from __future__ import annotations

import struct

ULAW_SILENCE_BYTE = 0xFF
ALAW_SILENCE_BYTE = 0xD5
SAMPLE_RATE_HZ = 8000

_ULAW_BIAS = 0x84
_ULAW_CLIP = 32635


def _build_ulaw_decode_table() -> tuple[int, ...]:
    table: list[int] = []
    for u in range(256):
        inv = ~u & 0xFF
        sign = inv & 0x80
        exponent = (inv >> 4) & 0x07
        mantissa = inv & 0x0F
        sample = ((mantissa << 3) + _ULAW_BIAS) << exponent
        sample -= _ULAW_BIAS
        table.append(-sample if sign else sample)
    return tuple(table)


def _build_alaw_decode_table() -> tuple[int, ...]:
    table: list[int] = []
    for a in range(256):
        v = a ^ 0x55
        sign = v & 0x80
        exponent = (v >> 4) & 0x07
        mantissa = v & 0x0F
        if exponent == 0:
            sample = (mantissa << 4) + 8
        else:
            sample = ((mantissa << 4) + 0x108) << (exponent - 1)
        table.append(sample if sign else -sample)
    return tuple(table)


ULAW_DECODE_TABLE = _build_ulaw_decode_table()
ALAW_DECODE_TABLE = _build_alaw_decode_table()


def linear_to_ulaw_sample(sample: int) -> int:
    """Encode one signed 16-bit PCM sample (-32768..32767) to an 8-bit ITU-T G.711 u-law byte."""
    if sample < 0:
        sign = 0x80
        sample = -sample
    else:
        sign = 0
    if sample > _ULAW_CLIP:
        sample = _ULAW_CLIP
    sample += _ULAW_BIAS
    exponent = 7
    mask = 0x4000
    while exponent > 0 and not (sample & mask):
        exponent -= 1
        mask >>= 1
    mantissa = (sample >> (exponent + 3)) & 0x0F
    return (~(sign | (exponent << 4) | mantissa)) & 0xFF


def linear_to_alaw_sample(sample: int) -> int:
    """Encode one signed 16-bit PCM sample (-32768..32767) to an 8-bit ITU-T G.711 A-law byte."""
    if sample < 0:
        sign = 0x00
        sample = -sample - 1
    else:
        sign = 0x80
    if sample > 32767:
        sample = 32767
    if sample >= 256:
        exponent = 7
        mask = 0x4000
        while exponent > 1 and not (sample & mask):
            exponent -= 1
            mask >>= 1
        mantissa = (sample >> (exponent + 3)) & 0x0F
        out = sign | (exponent << 4) | mantissa
    else:
        out = sign | (sample >> 4)
    return (out ^ 0x55) & 0xFF


def pcm16_to_ulaw(pcm_bytes: bytes) -> bytes:
    """Encode little-endian signed 16-bit PCM bytes to raw G.711 u-law bytes."""
    count = len(pcm_bytes) // 2
    if count <= 0:
        return b""
    samples = struct.unpack(f"<{count}h", pcm_bytes[: count * 2])
    return bytes(linear_to_ulaw_sample(s) for s in samples)


def ulaw_to_pcm16(ulaw_bytes: bytes) -> bytes:
    """Decode raw G.711 u-law bytes to little-endian signed 16-bit PCM bytes."""
    if not ulaw_bytes:
        return b""
    table = ULAW_DECODE_TABLE
    return struct.pack(f"<{len(ulaw_bytes)}h", *(table[b] for b in ulaw_bytes))


def alaw_to_ulaw(alaw_bytes: bytes) -> bytes:
    """Transcode raw G.711 A-law bytes into raw G.711 u-law bytes."""
    if not alaw_bytes:
        return b""
    table = ALAW_DECODE_TABLE
    return bytes(linear_to_ulaw_sample(table[b]) for b in alaw_bytes)


def ulaw_to_alaw(ulaw_bytes: bytes) -> bytes:
    """Transcode raw G.711 u-law bytes into raw G.711 A-law bytes."""
    if not ulaw_bytes:
        return b""
    table = ULAW_DECODE_TABLE
    return bytes(linear_to_alaw_sample(table[b]) for b in ulaw_bytes)


def ulaw_rms_level(ulaw_bytes: bytes) -> float:
    """Return normalized audio amplitude level in [0.0, 1.0] for VU meters."""
    if not ulaw_bytes:
        return 0.0
    table = ULAW_DECODE_TABLE
    acc = 0.0
    for b in ulaw_bytes:
        v = table[b]
        acc += v * v
    rms = (acc / len(ulaw_bytes)) ** 0.5
    return min(1.0, rms / 16000.0)
