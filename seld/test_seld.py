import math
import unittest

import numpy as np
import torch

from doa import C, MICS, PAIRS, SR, direction, direction_map
from scenes import N, STEPS, forest_noise, make_scenes, propagate
from seld import Seld, degrees_between


class Tests(unittest.TestCase):
    def setUp(self):
        self.gen = torch.Generator().manual_seed(0)

    def test_labels_match_sound(self):
        """합성한 소리를 기준선으로 풀면 정답 방향이 나와야 한다."""
        audio, truth = make_scenes(self.gen, 6, drone_db=30, vehicle_db=-math.inf)
        for clip, target in zip(audio.double().numpy(), truth[:, 3:5, 0].mean(1)):
            score = direction_map(clip[:, N // 2 - 4096:N // 2 + 4096])
            el, az = np.unravel_index(score.argmax(), score.shape)
            guess = torch.tensor(direction(az, el), dtype=torch.float32)
            self.assertLess(degrees_between(guess, target).item(), 3)

    def test_absent_source_has_zero_label(self):
        _, truth = make_scenes(self.gen, 3, drone_db=-math.inf, vehicle_db=0)
        self.assertEqual(truth[:, :, 0].abs().max().item(), 0)
        torch.testing.assert_close(truth[:, :, 1].norm(dim=-1), torch.ones(3, STEPS))

    def test_doppler(self):
        """초속 34.3m(음속의 1/10)로 다가오면 1000Hz가 약 1100Hz로 들린다."""
        t = torch.arange(N + 4096, dtype=torch.float64) / SR
        tone = torch.sin(2 * math.pi * 1000 * t).float()[None, None]
        heard = propagate(tone, torch.tensor([[[60.0, 0, 0]]]), torch.tensor([[[-34.3, 0, 0]]]),
                          torch.tensor(MICS, dtype=torch.float32))[0, 0, 0]
        peak = torch.fft.rfft(heard * torch.hann_window(N)).abs().argmax().item() * SR / N
        self.assertAlmostEqual(peak, 1100, delta=5)

    def test_leaves_come_from_everywhere(self):
        noise = forest_noise(self.gen, 24, torch.tensor(MICS, dtype=torch.float32))
        spec = torch.fft.rfft(noise)
        freq = torch.fft.rfftfreq(N, 1 / SR)
        spacing = np.linalg.norm(MICS[0] - MICS[1])
        i, j = PAIRS[0]
        for low, high in ((1000, 1100), (1800, 1900)):
            band = (freq >= low) & (freq < high)
            a, b = spec[:, i, band], spec[:, j, band]
            measured = (a * b.conj()).real.sum() / (a.abs().square().sum() * b.abs().square().sum()).sqrt()
            expected = np.sinc(2 * (low + high) / 2 * spacing / C)
            self.assertAlmostEqual(measured.item(), expected, delta=0.08)

    def test_model_output(self):
        audio, truth = make_scenes(self.gen, 2)
        guess = Seld()(audio)
        self.assertEqual(guess.shape, truth.shape)
        guess.square().mean().backward()


if __name__ == "__main__":
    unittest.main()
