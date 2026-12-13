"""Analytical amplitude-ratio oracle for the focused band comparison utility."""

import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools.measure_eq_bands import measure


class BandMeasurementTests(unittest.TestCase):
    def test_known_low_band_gain_is_separated_from_reference_bands(self):
        frequencies = [61.5234375, 750, 6000]
        base, changed = [], []
        for frame in range(16384):
            tones = [.03 * math.sin(2 * math.pi * frequency * frame / 48000) for frequency in frequencies]
            base.append(sum(tones))
            changed.append(3 * tones[0] + tones[1] + tones[2])
        result = measure(base, changed, frequencies)
        self.assertAlmostEqual(result[0]["deltaDb"], 20 * math.log10(3), delta=.001)
        self.assertAlmostEqual(result[1]["deltaDb"], 0, delta=.001)
        self.assertAlmostEqual(result[2]["deltaDb"], 0, delta=.001)


if __name__ == "__main__":
    unittest.main()
