import tempfile
import unittest
from pathlib import Path

import numpy as np

from false_alarm import SCALE, quiet_windows, threshold
from scenes import N


class Tests(unittest.TestCase):
    def test_threshold_lets_through_the_asked_share(self):
        scores = np.random.default_rng(0).random(10000)
        self.assertAlmostEqual((scores > threshold(scores, 0.05)).mean(), 0.05, places=3)

    def test_slowing_keeps_time_and_place(self):
        """32kHz 1000Hz 소리를 SCALE배 느리게 재생하면 16kHz에서 1000/SCALE Hz가 되고, 창은 녹음 순서대로다."""
        size = int(2 * N / SCALE)
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            wave = np.sin(2 * np.pi * 1000 * np.arange(3 * size) / 32000) * 20000
            np.save(folder / "bank.npy", np.tile(wave.astype(np.int16), (2, 16, 1)))
            np.savez(folder / "bank_info.npz", mics=np.ones((16, 3)), names=["A/1", "B/2"])
            audio, mics, place = quiet_windows(folder)
        self.assertEqual(audio.shape, (6, 8, N))
        self.assertEqual(place.tolist(), ["A"] * 3 + ["B"] * 3)
        peak = np.abs(np.fft.rfft(audio[0, 0].numpy())).argmax() * 16000 / N
        self.assertAlmostEqual(peak, 1000 / SCALE, delta=1)
        np.testing.assert_allclose(mics, SCALE)


if __name__ == "__main__":
    unittest.main()
