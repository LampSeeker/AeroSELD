"""소리의 종류와 방향을 함께 추정하는 CRNN을 학습하고, doa.py 기준선과 비교한다."""
import argparse
import json
import math
import time
from itertools import combinations
from pathlib import Path

import numpy as np
import torch
from torch import nn

from doa import SR, direction, direction_map
from scenes import CLASSES, N, STEPS, make_scenes

FFT, HOP, MELS = 1024, 512, 64
OUT = Path(__file__).parent / "output" / "seld"
SNRS = (10, 0, -5, -10, -15, -20)
# 이름: (PHAT 사용, 주파수 범위). 나뭇잎 소음은 높은 음에 몰려 있어, 낮은 음만 들어도 크게 좋아진다
BASELINES = {"phat": (True, (0, SR)), "plain": (False, (0, SR)), "low": (False, (100, 1000))}
# 이름: (드론보다 차량이 몇 dB 큰가, 드론 기본 주파수 범위)
CONDITIONS = {"forest": (-math.inf, (120, 220)), "vehicle": (5, (120, 220)), "new_drone": (-math.inf, (240, 320))}


def mel_bank():
    """사람 귀처럼 낮은 주파수를 촘촘히 나눈 64개 대역."""
    mel = lambda f: 2595 * np.log10(1 + f / 700)
    edges = 700 * (10 ** (np.linspace(mel(50), mel(SR / 2), MELS + 2) / 2595) - 1)
    freq = np.fft.rfftfreq(FFT, 1 / SR)
    low, mid, high = edges[:-2, None], edges[1:-1, None], edges[2:, None]
    bank = np.clip(np.minimum((freq - low) / (mid - low), (high - freq) / (high - mid)), 0, None)
    for row, center in zip(bank, mid[:, 0]):  # 아주 좁은 대역은 가장 가까운 주파수 하나를 쓴다
        if row.sum() == 0:
            row[np.abs(freq - center).argmin()] = 1
    return torch.tensor(bank, dtype=torch.float32)


class Seld(nn.Module):
    """출력: (장면, 시각, 종류, 3). 벡터의 방향이 소리의 방향, 길이가 '소리가 있다'는 확신이다 (ACCDOA)."""

    def __init__(self, mics=4):
        super().__init__()
        self.pairs = tuple(zip(*combinations(range(mics), 2)))
        self.register_buffer("bank", mel_bank())
        self.register_buffer("window", torch.hann_window(FFT))
        layers, before = [], mics + 2 * len(self.pairs[0])
        for channels, pool in ((64, (2, 2)), (64, (2, 4)), (128, (2, 2))):  # (시간, 주파수)
            layers += [nn.Conv2d(before, channels, 3, padding=1, bias=False), nn.BatchNorm2d(channels), nn.ReLU(),
                       nn.Conv2d(channels, channels, 3, padding=1, bias=False), nn.BatchNorm2d(channels), nn.ReLU(),
                       nn.AvgPool2d(pool)]
            before = channels
        self.cnn = nn.Sequential(*layers)
        self.rnn = nn.GRU(128 * MELS // 16, 128, batch_first=True, bidirectional=True)
        self.head = nn.Linear(256, 3 * len(CLASSES))

    def features(self, audio):
        """마이크별 소리 크기 + 마이크 쌍별 위상차(실수, 허수). 반환: (장면, 장수, 시간 64, 대역 64)."""
        spec = torch.stft(audio.flatten(0, 1), FFT, HOP, window=self.window, return_complex=True)
        spec = spec[..., :N // HOP].unflatten(0, audio.shape[:2]).transpose(-1, -2)
        power = spec.abs().square() @ self.bank.T
        i, j = self.pairs
        # GCC와 달리 주파수별 위상차를 합치지 않고 남겨, 어느 주파수를 믿을지 모델이 배우게 한다
        cross = spec[:, i] * spec[:, j].conj()
        cross = torch.complex(cross.real @ self.bank.T, cross.imag @ self.bank.T)
        cross = cross / (power[:, i] * power[:, j]).sqrt().clamp(min=1e-8)
        return torch.cat([torch.log10(power + 1e-6), cross.real, cross.imag], 1)

    def forward(self, audio):
        with torch.no_grad(), torch.autocast(audio.device.type, enabled=False):
            x = self.features(audio.float())
        x = self.cnn(x).transpose(1, 2).flatten(2)
        return self.head(self.rnn(x)[0]).unflatten(-1, (len(CLASSES), 3)).float()


def train(steps, batch, device):
    torch.manual_seed(0)
    gen = torch.Generator(device).manual_seed(1)
    model = Seld().to(device)
    opt = torch.optim.AdamW(model.parameters(), lr=1e-3)
    schedule = torch.optim.lr_scheduler.OneCycleLR(opt, 1e-3, total_steps=steps)
    start, total = time.perf_counter(), 0.0
    for step in range(1, steps + 1):
        audio, truth = make_scenes(gen, batch)
        with torch.autocast(device, dtype=torch.bfloat16):
            loss = (model(audio) - truth).square().sum(-1).mean()
        opt.zero_grad()
        loss.backward()
        nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        opt.step()
        schedule.step()
        total += loss.detach()
        if step % 500 == 0 or step == steps:
            count = step % 500 or 500
            print(f"{step:>6}/{steps} loss {total.item() / count:.4f} ({time.perf_counter() - start:.0f}s)", flush=True)
            total = 0.0
    OUT.mkdir(parents=True, exist_ok=True)
    torch.save(model.state_dict(), OUT / "model.pt")
    return model


def degrees_between(a, b):
    cos = (a * b).sum(-1) / (a.norm(dim=-1) * b.norm(dim=-1)).clamp(min=1e-9)
    return torch.rad2deg(torch.arccos(cos.clamp(-1, 1)))


def baseline_errors(audio, truth):
    """기준선 6가지(1초/2초 녹음 x BASELINES)의 오차. 반환: {이름: (장면,)}."""
    audio, middle, out = audio.double().cpu().numpy(), N // 2, {}
    for name, part in (("1s", slice(middle - SR // 2, middle + SR // 2)), ("2s", slice(None))):
        for kind, (whiten, band) in BASELINES.items():
            found = []
            for clip in audio:
                score = direction_map(clip[:, part], whiten, band)
                el, az = np.unravel_index(score.argmax(), score.shape)
                found.append(direction(az, el))
            found = torch.tensor(np.array(found), dtype=torch.float32)
            out[f"{name}_{kind}"] = degrees_between(found, truth.cpu())
    return out


@torch.no_grad()
def evaluate(model, clips, device):
    """장면 한가운데 순간의 드론 방향 오차를 같은 녹음으로 비교한다."""
    model.eval()
    summary = lambda e: {"median_deg": e.median().item(), "within_10deg": (e < 10).float().mean().item()}
    results = []
    for c, (condition, (louder, f0)) in enumerate(CONDITIONS.items()):
        for s, snr in enumerate(SNRS):
            gen = torch.Generator(device).manual_seed(10_000 + 100 * c + s)
            audio, truth = make_scenes(gen, clips, snr, snr + louder, f0)
            guess = torch.cat([model(part) for part in audio.split(50)])
            # 장면의 정중앙은 3번과 4번 시각 사이다
            center = truth[:, 3:5, 0].mean(1)
            base = {k: summary(v) for k, v in baseline_errors(audio, center).items()}
            best = max(base, key=lambda k: base[k]["within_10deg"])
            row = {"condition": condition, "snr_db": snr, "model": summary(degrees_between(guess[:, 3:5, 0].mean(1), center)),
                   "detected": (guess[:, :, 0].norm(dim=-1) > 0.5).float().mean().item(),
                   "best_baseline": best, "baseline": base}
            results.append(row)
            print(f"{condition:>9} {snr:>4} dB | 10° 이내: 모델 {row['model']['within_10deg']:4.0%}, 기준선 "
                  f"{base[best]['within_10deg']:4.0%} ({best}) | 중앙값: 모델 {row['model']['median_deg']:5.1f}°, 기준선 "
                  f"{base[best]['median_deg']:5.1f}° | 탐지율 {row['detected']:4.0%}", flush=True)
    alarms = {}
    for name, vehicle in (("forest_only", -math.inf), ("vehicle_only", 5)):
        audio, _ = make_scenes(torch.Generator(device).manual_seed(20_000), clips, -math.inf, vehicle)
        guess = torch.cat([model(part) for part in audio.split(50)])
        alarms[name] = (guess[:, :, 0].norm(dim=-1) > 0.5).float().mean().item()
    print("드론이 없을 때 있다고 한 비율:", {k: f"{v:.1%}" for k, v in alarms.items()})
    report = {"clips": clips, "parameters": sum(p.numel() for p in model.parameters()),
              "false_alarm": alarms, "results": results}
    (OUT / "metrics.json").write_text(json.dumps(report, indent=1))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--steps", type=int, default=10000)
    p.add_argument("--batch", type=int, default=64)
    p.add_argument("--clips", type=int, default=200, help="조건마다 평가할 장면 수")
    p.add_argument("--eval", action="store_true", help="저장된 모델로 평가만")
    a = p.parse_args()
    if min(a.steps, a.batch, a.clips) < 1:
        p.error("positive values required")
    device = "cuda" if torch.cuda.is_available() else "cpu"
    if a.eval:
        model = Seld().to(device)
        model.load_state_dict(torch.load(OUT / "model.pt", weights_only=True, map_location=device))
    else:
        model = train(a.steps, a.batch, device)
    evaluate(model, a.clips, device)
