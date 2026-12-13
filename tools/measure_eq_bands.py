#!/usr/bin/env python3
"""Measure steady-state band deltas in the bounded stereo Float32 test profile."""

import argparse
import json
import math
from pathlib import Path
import struct


def read_samples(path):
    path = Path(path)
    if not path.is_file() or path.stat().st_size != 131072:
        raise ValueError("expected 16384 stereo Float32 frames")
    values = struct.unpack("<32768f", path.read_bytes())
    if not all(math.isfinite(value) for value in values):
        raise ValueError("nonfinite samples")
    return values[::2]


def amplitude(samples, frequency):
    if not 0 < frequency < 24000:
        raise ValueError("frequency must be between 0 and 24000 Hz")
    start = count = 8192
    real = imaginary = total = 0
    for index in range(count):
        weight = .5 - .5 * math.cos(2 * math.pi * index / (count - 1))
        angle = 2 * math.pi * frequency * (start + index) / 48000
        real += weight * samples[start + index] * math.cos(angle)
        imaginary -= weight * samples[start + index] * math.sin(angle)
        total += weight
    return 2 * math.hypot(real, imaginary) / total


def measure(base, adapted, frequencies):
    rows = []
    for frequency in frequencies:
        before, after = amplitude(base, frequency), amplitude(adapted, frequency)
        if min(before, after) <= 1e-12:
            raise ValueError("band amplitude is too small for a finite dB comparison")
        rows.append(dict(frequencyHz=frequency, baseAmplitude=before, adaptedAmplitude=after, deltaDb=20 * math.log10(after / before)))
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("adapted")
    parser.add_argument("--frequencies", type=float, nargs="+", default=[61.5234375, 750, 6000])
    arguments = parser.parse_args()
    print(json.dumps(measure(read_samples(arguments.base), read_samples(arguments.adapted), arguments.frequencies), indent=2))
