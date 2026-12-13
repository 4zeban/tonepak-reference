"""Small bounded RIFF/WAVE preview profile; no decoding backend or audio device."""

import math
import struct

MAX_PREVIEW_BYTES = 4 * 1024 * 1024


def preview_shape(data):
    if not 12 <= len(data) <= MAX_PREVIEW_BYTES:
        raise ValueError("preview must fit 4 MiB")
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("RIFF/WAVE required")
    if struct.unpack_from("<I", data, 4)[0] + 8 != len(data):
        raise ValueError("RIFF extent disagrees with file length")
    offset, count, fmt, samples = 12, 0, None, None
    while offset < len(data):
        count += 1
        if count > 1024 or offset + 8 > len(data):
            raise ValueError("incomplete or excessive WAV chunks")
        kind, size = struct.unpack_from("<4sI", data, offset)
        start, end = offset + 8, offset + 8 + size
        if end + size % 2 > len(data):
            raise ValueError("WAV chunk exceeds RIFF extent")
        if kind == b"fmt ":
            if fmt is not None or size not in (16, 18) or (size == 18 and data[start + 16:end] != b"\0\0"):
                raise ValueError("ambiguous or unsupported WAV format chunk")
            fmt = struct.unpack_from("<HHIIHH", data, start)
        elif kind == b"data":
            if samples is not None:
                raise ValueError("multiple WAV data chunks")
            samples = (start, end)
        offset = end + size % 2
    if fmt is None or samples is None:
        raise ValueError("WAV requires format and data chunks")
    encoding, channels, rate, byte_rate, block, bits = fmt
    if not ((encoding == 1 and bits in (16, 24, 32)) or (encoding == 3 and bits == 32)):
        raise ValueError("PCM16/24/32 or IEEE float32 required")
    if channels not in (1, 2) or not 8000 <= rate <= 384000:
        raise ValueError("mono/stereo and sample rate 8000–384000 required")
    length = samples[1] - samples[0]
    if block != channels * (bits // 8) or byte_rate != rate * block or not length or length % block:
        raise ValueError("inconsistent WAV frame layout")
    if encoding == 3 and any(not math.isfinite(value) for (value,) in struct.iter_unpack("<f", memoryview(data)[samples[0]:samples[1]])):
        raise ValueError("nonfinite Float32 preview sample")
    return dict(encoding="pcm" if encoding == 1 else "ieee-float", channels=channels,
                sampleRate=rate, bitsPerSample=bits, frames=length // block)
