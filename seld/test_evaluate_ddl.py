import struct
import unittest

import numpy as np
import torch

from evaluate_ddl import DEV, GRID, TRUST, average_precision, azimuth_error, sessions, track, turns
from voices import read


class Tests(unittest.TestCase):
    def test_track_ignores_brief_loud_distractor(self):
        """드론이 천천히 도는 동안 반대편에서 더 큰 소리가 2초 나도 따라가지 않아야 한다."""
        windows, steps = 20, 8
        time = np.arange(windows * steps).reshape(windows, steps)
        bearing = np.radians(time * 0.8)
        path = torch.tensor(np.stack([np.cos(bearing), -np.sin(bearing), 0 * bearing], -1), dtype=torch.float32)
        maps = 3 * (path @ GRID.T > np.cos(np.radians(6))).float()
        away = 5 * (-path[10] @ GRID.T > np.cos(np.radians(6))).float()
        maps[10] += away
        label = np.degrees(bearing[:, 4])[:, None]
        single = GRID[maps.mean(1).argmax(-1)].numpy()
        self.assertGreater(azimuth_error(single, label)[10], 90)
        self.assertLess(azimuth_error(track(maps, np.arange(windows) == 0, TRUST["mask"]), label)[1:].max(), 8)

    def test_average_precision_rewards_knowing_when_unsure(self):
        good = np.array([1, 1, 0, 0])
        self.assertAlmostEqual(average_precision(good, [4, 3, 2, 1]), 0.5)
        self.assertAlmostEqual(average_precision(good, [1, 2, 3, 4]), (1 / 3 + 2 / 4) / 4)

    def test_track_uses_only_the_past(self):
        maps = torch.randn(6, 8, len(GRID))
        changed = maps.clone()
        changed[4:] = torch.randn(2, 8, len(GRID))
        fresh = np.arange(6) == 0
        np.testing.assert_allclose(track(maps, fresh, 1.0)[:4], track(changed, fresh, 1.0)[:4])

    def test_read_float_wav(self):
        rate, t = 50000, np.arange(50000) / 50000
        stereo = np.stack([np.sin(2 * np.pi * 1000 * t), 0 * t], 1).astype("<f4").tobytes()
        head = b"RIFF" + struct.pack("<I", 36 + len(stereo)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 3, 2, rate, rate * 8, 8, 32)
        sound = read(head + b"data" + struct.pack("<I", len(stereo)) + stereo + b"LISTjunk")
        self.assertEqual(len(sound), 16000)
        np.testing.assert_allclose(sound, np.sin(2 * np.pi * 1000 * np.arange(16000) / 16000), atol=1e-6)

    def test_splits_do_not_overlap(self):
        try:
            dev, test = sessions("dev"), sessions("test")
        except FileNotFoundError:
            self.skipTest("DDL 녹음 없음")
        if not dev:
            self.skipTest("DDL 녹음 없음")
        self.assertEqual((sorted(dev), len(test)), (sorted(DEV), 31))
        self.assertFalse(set(dev) & set(test))

    def test_turn_is_a_rotation(self):
        for turn in turns()[0].values():
            np.testing.assert_allclose(turn @ turn.T, np.eye(3), atol=1e-12)


if __name__ == "__main__":
    unittest.main()
