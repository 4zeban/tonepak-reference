"""Bounded Ogg Opus preview profile 1. Packet framing only, no audio decoder."""

import binascii
import struct


MAX_FRAMES = 300 * 48000
_REVERSE = bytes(int(f"{n:08b}"[::-1], 2) for n in range(256))


def _checksum(page):
    # Ogg's CRC uses the non-reflected order and zero initial/final XORs.
    # Reverse the bits in each input byte to use the standard library's CRC.
    block = page[:22] + bytes(4) + page[26:]
    value = binascii.crc32(block.translate(_REVERSE), 0xffffffff) ^ 0xffffffff
    return int.from_bytes(value.to_bytes(4, "little").translate(_REVERSE), "big")


def _pages(data):
    pos = 0
    serial = None
    sequence = 0
    while pos < len(data):
        if sequence >= 8192 or len(data) - pos < 27 or data[pos:pos + 5] != b"OggS\x00":
            raise ValueError("invalid or excessive Ogg pages")
        flags, granule, stream, number, crc, count = struct.unpack_from("<BQIIIB", data, pos + 5)
        if serial is None:
            serial = stream
        if stream != serial or number != sequence:
            raise ValueError("expected one consecutive Ogg stream")
        offset = pos + 27 + count
        laces = data[pos + 27:offset]
        end = offset + sum(laces)
        if not count or end > len(data) or laces[-1] == 255:
            raise ValueError("incomplete Ogg page or packet")
        if flags != (2 if sequence == 0 else 4 if end == len(data) else 0):
            raise ValueError("invalid Ogg header, continuation or end flag")
        if _checksum(data[pos:end]) != crc:
            raise ValueError("Ogg page checksum mismatch")
        packets = []
        start = offset
        for size in laces:
            offset += size
            if size < 255:
                if offset == start:
                    raise ValueError("empty Ogg packet")
                packets.append(data[start:offset])
                start = offset
        yield sequence, granule, packets, flags == 4
        pos = end
        sequence += 1


def _tags(packet):
    if packet[:8] != b"OpusTags":
        raise ValueError("expected OpusTags")

    def integer(offset):
        if offset + 4 > len(packet):
            raise ValueError("truncated OpusTags")
        return int.from_bytes(packet[offset:offset + 4], "little")

    def text(offset):
        end = offset + 4 + integer(offset)
        if end > len(packet):
            raise ValueError("truncated OpusTags text")
        packet[offset + 4:end].decode("utf-8")
        return end

    offset = text(8)
    count = integer(offset)
    if count > 256:
        raise ValueError("too many OpusTags comments")
    offset += 4
    for _ in range(count):
        offset = text(offset)
    if offset != len(packet):
        raise ValueError("unexpected OpusTags padding")


def _packet_frames(packet):
    """RFC 6716 section 3. Count samples and check the CBR/VBR frame extents."""
    config = packet[0] >> 3
    if config >= 16:
        size = 120 << (config & 3)
    elif config >= 12:
        size = 480 << (config & 1)
    else:
        size = (480, 960, 1920, 2880)[config & 3]
    code = packet[0] & 3
    count, variable = (1 if code == 0 else 2), code == 2
    pos, end = 1, len(packet)

    def byte():
        nonlocal pos
        if pos >= end:
            raise ValueError("truncated Opus frame header")
        pos += 1
        return packet[pos - 1]

    if code == 3:
        control = byte()
        count, variable = control & 63, bool(control & 128)
        if control & 64:
            while True:
                pad = byte()
                end -= 254 if pad == 255 else pad
                if pad != 255:
                    break
    if not 0 < count * size <= 5760:
        raise ValueError("invalid Opus packet duration")
    if variable:
        for _ in range(count - 1):
            length = byte()
            end -= length if length < 252 else length + 4 * byte()
        count_left = 1
    else:
        count_left = count
    length, remainder = divmod(end - pos, count_left)
    if remainder or not 0 <= length <= 1275:
        raise ValueError("inconsistent Opus frame sizes")
    return count * size


def opus_shape(data):
    channels = pre_skip = samples = 0
    for number, granule, packets, last in _pages(data):
        if number < 2:
            if len(packets) != 1 or granule or last:
                raise ValueError("expected two separate Ogg Opus headers followed by audio")
            packet, = packets
            if number == 0:
                if len(packet) != 19 or packet[:9] != b"OpusHead\x01":
                    raise ValueError("expected version 1 OpusHead")
                channels, pre_skip, _, gain, family = struct.unpack_from("<BHIhB", packet, 9)
                if channels not in (1, 2) or pre_skip > 3840 or gain or family:
                    raise ValueError("unsupported Opus channels, pre-skip, output gain or mapping")
            else:
                _tags(packet)
            continue
        for packet in packets:
            if packet.startswith((b"OpusHead", b"OpusTags")):
                raise ValueError("unexpected Opus header in audio")
            duration = _packet_frames(packet)
            samples += duration
            if samples > MAX_FRAMES + pre_skip + 5760:
                raise ValueError("Opus preview exceeds five minutes")
        if not samples - (duration if last else 0) <= granule <= samples:
            raise ValueError("invalid Ogg Opus granule position")
        if last:
            if not 1 <= granule - pre_skip <= MAX_FRAMES:
                raise ValueError("invalid Opus preview length")
            return dict(encoding="opus", channels=channels, sampleRate=48000, frames=granule - pre_skip)
    raise ValueError("missing Ogg Opus audio")
