"""신경망이 '믿을 만한 시간·주파수'만 고르고, 방향은 마이크 배치의 물리식으로 계산하는 모델.

Chen 등(arXiv 2302.10147)의 시간·주파수 가중 방향 추정을 따르되, 정답 마스크 대신 방향 정답으로 끝까지 함께 학습한다.
마이크 위치를 입력으로 받으므로 배치가 바뀌어도 다시 학습할 필요가 없다.
"""
from itertools import combinations

import numpy as np
import torch
import torch.nn.functional as F
from torch import nn

from doa import C, SR, direction
from scenes import CLASSES, N, STEPS

FFT, HOP = 1024, 512
BINS = slice(8, 456)  # 125~7110Hz, 448개
AZ, EL = 3, 5         # 방향 격자 간격(도)
GRID = torch.tensor(np.array([direction(a, e) for e in range(0, 85, EL) for a in range(0, 360, AZ)]), dtype=torch.float32)


def block(before, after):
    return nn.Sequential(nn.Conv2d(before, after, 3, padding=1, bias=False), nn.BatchNorm2d(after), nn.ReLU(),
                         nn.Conv2d(after, after, 3, padding=1, bias=False), nn.BatchNorm2d(after), nn.ReLU())


class MaskSrp(nn.Module):
    def __init__(self, width=24):
        super().__init__()
        self.register_buffer("window", torch.hann_window(FFT))
        self.register_buffer("grid", GRID)
        sizes = [width, 2 * width, 3 * width, 4 * width]
        self.down = nn.ModuleList(block(a, b) for a, b in zip([4] + sizes[:-1], sizes))
        self.up = nn.ModuleList(block(a + b, b) for a, b in zip(sizes[:0:-1], sizes[-2::-1]))
        self.mask = nn.Conv2d(width, len(CLASSES), 1)
        self.present = nn.Sequential(nn.Conv1d(2 * sizes[-1], 64, 3, padding=1), nn.ReLU(), nn.Conv1d(64, len(CLASSES), 1))
        self.scale = nn.Parameter(torch.full((len(CLASSES),), -3.0))  # 시작할 때 지도가 너무 뾰족하지 않게
        self.blur = nn.Parameter(torch.tensor([-2.0, -1.0, 0.0, 1.0, 0.0, -1.0, -2.0]))  # 이웃한 시각의 지도를 얼마나 섞을지

    def spectra(self, audio):
        """반환: 마이크 쌍별 위상차 (장면, 쌍, 시간, 주파수)와 신경망 입력 4장."""
        spec = torch.stft(audio.flatten(0, 1), FFT, HOP, window=self.window, return_complex=True)
        spec = spec[:, BINS, :N // HOP].unflatten(0, audio.shape[:2]).transpose(-1, -2)
        i, j = zip(*combinations(range(audio.shape[1]), 2))
        phase = spec / spec.abs().clamp(min=1e-9)
        phase = phase[:, i] * phase[:, j].conj()
        power = torch.log10(spec.abs().square().mean(1) + 1e-9)
        # 같은 방향에서 계속 오는 소리는 위상차가 시간이 지나도 일정하다
        smooth = lambda x: F.avg_pool2d(x, (7, 1), 1, (3, 0), count_include_pad=False)
        steady = (smooth(phase.real).square() + smooth(phase.imag).square()).sqrt().mean(1)
        height = torch.linspace(-1, 1, power.shape[-1], device=audio.device).expand_as(power)
        image = torch.stack([power - power.mean((1, 2), keepdim=True), 3 * (power - power.median(1, keepdim=True).values),
                             4 * steady - 1.5, height], 1)
        return phase, image

    def steering(self, mics):
        """방향마다 예상되는 위상차. mics: (마이크, 3). 반환: (방향, 쌍*주파수) 실수부·허수부."""
        freq = torch.fft.rfftfreq(FFT, 1 / SR, device=mics.device)[BINS]
        i, j = zip(*combinations(range(len(mics)), 2))
        lag = -(self.grid @ (mics[list(i)] - mics[list(j)]).T) / C
        angle = 2 * torch.pi * lag[..., None] * freq
        return torch.cat([angle.cos().flatten(1), -angle.sin().flatten(1)], 1)

    def forward(self, audio, mics):
        """반환: 방향 지도 (장면, 시각, 종류, 방향), 소리가 있는지 (장면, 시각, 종류). 둘 다 로짓."""
        with torch.no_grad(), torch.autocast(audio.device.type, enabled=False):
            phase, x = self.spectra(audio.float())
            steer = self.steering(mics)
        skips = []
        for k, layer in enumerate(self.down):
            x = layer(x)
            if k < len(self.down) - 1:
                skips.append(x)
                x = F.max_pool2d(x, (2, 4) if k else (2, 2))
        present = self.present(torch.cat([x.mean(-1), x.amax(-1)], 1)).transpose(1, 2).float()
        for k, layer in zip(range(2, -1, -1), self.up):
            x = layer(torch.cat([F.interpolate(x, scale_factor=(2, 4) if k else (2, 2)), skips[k]], 1))
        x = self.mask(x)
        with torch.autocast(audio.device.type, enabled=False):
            mask = torch.sigmoid(x.float()).unflatten(2, (STEPS, -1))
            real, imag = (p.unflatten(2, (STEPS, -1)) for p in (phase.real, phase.imag))
            total = torch.cat([torch.einsum("bcstf,bpstf->bscpf", mask, p).flatten(3) for p in (real, imag)], -1)
            maps = total @ steer.T / phase.shape[1]
            maps = F.conv1d(F.pad(maps.permute(0, 2, 3, 1).flatten(0, 2)[:, None], (3, 3)), self.blur.softmax(0)[None, None])
            maps = maps.view(len(audio), len(CLASSES), len(self.grid), STEPS).permute(0, 3, 1, 2)
        return maps * self.scale.exp()[:, None], present

    def loss(self, output, truth):
        maps, present = output
        there = truth.norm(dim=-1) > 0.5
        near = (truth @ self.grid.T).clamp(-1, 1)
        # 정답 방향에서 약 4도 폭으로 퍼진 목표 분포
        target = torch.softmax((near - 1) / (1 - np.cos(np.radians(4))), -1)
        where = -(target * maps.log_softmax(-1)).sum(-1)
        return where[there].mean() + 2 * F.binary_cross_entropy_with_logits(present, there.float())
