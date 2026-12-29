import unittest

import numpy as np

from calibrate import REACH, UP, align, fit, predicted, slowness
from ddl import parse
from doa import SR


class Tests(unittest.TestCase):
    def test_recovers_known_microphones(self):
        """시간차의 30%가 엉터리여도 마이크 위치를 5mm 안으로 되찾아야 한다."""
        rng = np.random.default_rng(0)
        mics = rng.uniform(-0.18, 0.18, (8, 3))
        mics -= mics.mean(0)
        n = 300
        label = np.c_[np.linspace(0, 720, n) % 360, rng.uniform(20, 90, n), np.full(n, 30), np.full(n, 288)]
        u = slowness(label)
        peak = predicted(mics, u) * SR * UP + REACH
        wrong = rng.random(peak.shape) < 0.3
        peak[wrong] = rng.uniform(20, 2 * REACH - 20, wrong.sum())
        curves = np.exp(-((np.arange(2 * REACH + 1) - peak[..., None]) ** 2) / 200)
        self.assertLess(np.linalg.norm(fit(curves, u) - mics, axis=1).max(), 0.005)

    def test_align_finds_rotation(self):
        a = np.random.default_rng(1).normal(size=(8, 3))
        t = np.radians(25)
        b = a @ np.array([[np.cos(t), np.sin(t), 0], [-np.sin(t), np.cos(t), 0], [0, 0, 1]])
        angle, gap = align(a, b)
        self.assertAlmostEqual(angle, -25, places=6)
        self.assertLess(gap.max(), 1e-9)

    def test_parse_name(self):
        self.assertEqual(parse("20210329141240MINI0030240312886R290321-T004-005236.wav"), (5236, 3, 24, 31, 288.6))
        self.assertEqual(parse("20210329141240MINI00302400-12886R290321-T004-005236.wav"[:24] + "0-12886R290321-T004-005236.wav")[3], -1)


if __name__ == "__main__":
    unittest.main()
