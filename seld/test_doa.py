import unittest

import numpy as np

from doa import angle_error, direction, locate, record


class Tests(unittest.TestCase):
    def test_angle_error(self):
        self.assertAlmostEqual(angle_error((350, 0), (10, 0)), 20)

    def test_locates_clean_drone(self):
        rng = np.random.default_rng(0)
        for truth in ((0, 10), (90, 30), (200, 60), (359, 45)):
            with self.subTest(truth=truth):
                audio = record(direction(*truth) * 50, 20, rng)
                self.assertLess(angle_error(truth, locate(audio)), 2)

    def test_closer_mic_hears_first(self):
        audio = record(np.array([50.0, 50.0, 50.0]), 60, np.random.default_rng(0))
        lags = np.arange(-20, 21)
        corr = [audio[0, 50:-50] @ np.roll(audio[1], -k)[50:-50] for k in lags]
        self.assertGreater(lags[np.argmax(corr)], 0)


if __name__ == "__main__":
    unittest.main()
