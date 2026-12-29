import json
import math
import tempfile
import unittest
from pathlib import Path

import numpy as np
import torch

from calibrate import OUT as MICS_FILE
from doa import C, direction
from field import NoiseBank, loudness, make_field
from masksrp import MaskSrp
from scenes import STEPS
from seld import degrees_between

MICS = torch.tensor(json.loads(MICS_FILE.read_text())["310321"])


class Tests(unittest.TestCase):
    def setUp(self):
        torch.manual_seed(0)
        self.gen = torch.Generator().manual_seed(0)

    def test_physics_finds_labelled_direction(self):
        """학습 전이라도 큰 소리라면 물리식만으로 정답 방위가 나와야 한다. 좌표·시간·부호가 모두 맞는지 확인한다."""
        audio, truth = make_field(self.gen, 24, MICS, drone_db=30, vehicle_db=-math.inf)
        with torch.no_grad():
            maps, present = MaskSrp().eval()(audio, MICS)
        self.assertEqual(maps.shape[:3], (24, STEPS, 2))
        self.assertEqual(present.shape, (24, STEPS, 2))
        guess = MaskSrp().grid[maps[:, 3:5, 0].sum(1).argmax(-1)] * torch.tensor([1.0, 1.0, 0.0])
        error = degrees_between(guess, truth[:, 3:5, 0].mean(1) * torch.tensor([1.0, 1.0, 0.0]))
        self.assertLess(error.median().item(), 3)

    def test_rotated_array_needs_no_retraining(self):
        """마이크 배열을 돌리면 지도도 같은 각도만큼 돈다."""
        audio, _ = make_field(self.gen, 4, MICS, drone_db=20, vehicle_db=-math.inf)
        c, s = math.cos(math.radians(30)), math.sin(math.radians(30))
        model = MaskSrp().eval()
        with torch.no_grad():
            a, _ = model(audio, MICS)
            b, _ = model(audio, MICS @ torch.tensor([[c, s, 0], [-s, c, 0], [0, 0, 1.0]]))
        torch.testing.assert_close(a.unflatten(-1, (17, 120)).roll(10, -1).flatten(-2), b, atol=1e-4, rtol=1e-3)

    def test_slowed_noise_equals_bigger_array(self):
        """작은 배열의 소음을 느리게 재생해도, 함께 돌려주는 마이크 위치로 계산하면 원래 방향이 나와야 한다."""
        rate, size = 32000, 32000 * 6
        small = 0.09 * np.array([[math.cos(a), math.sin(a), 0] for a in np.arange(8) * math.pi / 4])
        source = np.fft.rfft(np.random.default_rng(0).standard_normal(size))
        freq = np.fft.rfftfreq(size, 1 / rate)
        delay = -(small @ direction(40, 10)) / C
        clip = np.fft.irfft(source * np.exp(-2j * np.pi * freq * delay[:, None]), size)
        with tempfile.TemporaryDirectory() as folder:
            np.save(Path(folder) / "bank.npy", (clip / np.abs(clip).max() * 32000).astype(np.int16)[None])
            np.savez(Path(folder) / "bank_info.npz", mics=small)
            bank = NoiseBank(Path(folder), "cpu")
            for _ in range(3):
                noise, mics = bank.draw(1)
                with torch.no_grad():
                    maps, _ = MaskSrp().eval()(noise, mics)
                guess = MaskSrp().grid[maps[0, :, 0].sum(0).argmax()]
                # 배열을 무작위로 돌렸으므로, 되돌리면 40도여야 한다
                turned = math.degrees(math.atan2(mics[0, 1], mics[0, 0]))
                found = math.degrees(math.atan2(guess[1], guess[0])) - turned
                self.assertLess(abs((found - 40 + 180) % 360 - 180), 4)

    def test_absent_drone_has_zero_label(self):
        _, truth = make_field(self.gen, 3, MICS, drone_db=-math.inf)
        self.assertEqual(truth[:, :, 0].abs().max().item(), 0)

    def test_loudness_ignores_wind_band(self):
        t = torch.arange(16000) / 16000
        low, mid = (torch.sin(2 * math.pi * f * t)[None] for f in (50, 1000))
        self.assertAlmostEqual(loudness(mid + 10 * low, ()).item(), 2 ** -0.5, places=3)


if __name__ == "__main__":
    unittest.main()
