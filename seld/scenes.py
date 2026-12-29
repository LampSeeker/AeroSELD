"""학습용 가상 녹음을 GPU에서 즉석으로 만든다: 움직이는 드론·차량 + 나뭇잎·바람 소음."""
import math
from functools import lru_cache

import torch

from doa import C, MICS, SR

CLASSES = ("drone", "vehicle")
N = 32768        # 한 장면 = 2.048초
STEPS = 8        # 방향 정답은 0.256초마다 하나
PAD = 2048       # 움직임 때문에 앞뒤로 더 필요한 음원 길이
OVER = 8         # 음원을 8배 촘촘히 만든 뒤 직선 보간한다 (움직이는 음원의 도플러 표현)
STEP_TIME = (torch.arange(STEPS) * 8 + 3.5) * 512 / SR - N / SR / 2  # 장면 한가운데가 0초
# shortcut: 메아리, 공기 흡음, 소리가 날아오는 동안의 방향 지연 없음. 실제 녹음 평가 후 필요한 것부터 추가


def uniform(gen, shape, low, high):
    return low + (high - low) * torch.rand(shape, generator=gen, device=gen.device)


def normal(gen, *shape):
    return torch.randn(shape, generator=gen, device=gen.device)


def colored(noise, curve):
    """잡음의 주파수별 세기를 curve(f)대로 바꾸고 평균 세기를 1로 맞춘다."""
    freq = torch.fft.rfftfreq(noise.shape[-1], 1 / SR, device=noise.device)
    out = torch.fft.irfft(torch.fft.rfft(noise) * curve(freq), noise.shape[-1])
    return out / out.square().mean(-1, keepdim=True).sqrt()


def harmonics(gen, base, count, tilt):
    """base: (장면, 로터, 시간) 기본 주파수. 배음 k의 크기는 대략 k^-tilt."""
    phase = 2 * math.pi * torch.cumsum(base / SR, -1)
    out = torch.zeros_like(phase)
    for k in range(1, count + 1):
        amp = k ** -tilt * uniform(gen, (*base.shape[:2], 1), 0.3, 1)
        out += amp * torch.sin(k * phase + uniform(gen, (*base.shape[:2], 1), 0, 2 * math.pi))
    out = out.sum(1)
    return out / out.square().mean(-1, keepdim=True).sqrt()


def sources(gen, batch, drone_f0):
    """드론과 차량이 내는 소리. 반환: (장면, 종류, 시간), 세기 1."""
    length = N + 2 * PAD
    t = torch.arange(length, device=gen.device) / SR
    wobble = 1 + 0.02 * torch.sin(2 * math.pi * uniform(gen, (batch, 4, 1), 0.3, 2) * t
                                  + uniform(gen, (batch, 4, 1), 0, 2 * math.pi))
    rotors = uniform(gen, (batch, 1, 1), *drone_f0) * uniform(gen, (batch, 4, 1), 0.95, 1.05) * wobble
    air = colored(normal(gen, batch, length), lambda f: (f / 1500).clamp(0.05, 1) / (1 + (f / 5000) ** 2))
    drone = harmonics(gen, rotors, 25, 0.8) + uniform(gen, (batch, 1), 0.2, 0.8) * air
    engine = uniform(gen, (batch, 1, 1), 25, 60) * wobble[:, :1]
    tire = colored(normal(gen, batch, length), lambda f: 1 / (1 + (f / 900) ** 2))
    vehicle = harmonics(gen, engine, 30, 0.6) + uniform(gen, (batch, 1), 0.5, 1.5) * tire
    out = torch.stack([drone, vehicle], 1)
    return out / out.square().mean(-1, keepdim=True).sqrt()


def paths(gen, batch):
    """장면 가운데 순간의 위치(m)와 속도(m/s). 반환: 각각 (장면, 종류, 3). 원점은 마이크."""
    az = uniform(gen, (batch, 2), 0, 2 * math.pi)
    el = torch.deg2rad(uniform(gen, (batch,), 5, 60))
    far = uniform(gen, (batch, 2), 20, 100)
    flat = far * torch.stack([el.cos(), torch.ones_like(el)], 1)
    height = torch.stack([far[:, 0] * el.sin(), -torch.ones_like(el)], 1)  # 차량은 마이크보다 1m 아래
    position = torch.stack([flat * az.cos(), flat * az.sin(), height], -1)
    heading = uniform(gen, (batch, 2), 0, 2 * math.pi)
    speed = uniform(gen, (batch, 2), 0, 15)
    climb = uniform(gen, (batch, 2), -1, 1) * torch.tensor([1.0, 0.0], device=gen.device)
    return position, torch.stack([speed * heading.cos(), speed * heading.sin(), climb], -1)


def propagate(sound, position, velocity, mics, middle=None):
    """움직이는 음원을 듣는다. mics: (마이크, 3) 또는 (장면, 마이크, 3). middle은 시간 0의 기준이 되는 거리.

    반환: (장면, 종류, 마이크, 시간).
    """
    spec = torch.fft.rfft(sound)
    fine = torch.fft.irfft(spec, sound.shape[-1] * OVER) * OVER
    t = (torch.arange(N, device=sound.device) - N / 2) / SR
    track = position[..., None, :] + velocity[..., None, :] * t[:, None]
    count = mics.shape[-2]
    distance = (track[:, :, None] - mics.view(-1, 1, count, 1, 3)).norm(dim=-1)
    middle = position.norm(dim=-1)[..., None, None] if middle is None else middle
    shift = -(distance - middle) / C * SR * OVER
    whole = shift.floor()
    index = whole.long() + (PAD + torch.arange(N, device=sound.device)) * OVER
    fine = fine[:, :, None].expand(-1, -1, count, -1)
    a, b = fine.gather(-1, index), fine.gather(-1, index + 1)
    return (a + (b - a) * (shift - whole)) * middle / distance


@lru_cache
def diffuse_root(mics, device):
    """사방에서 고르게 오는 소리는 간격 d인 두 마이크의 상관이 sinc(2fd/c)이다. 그 상관을 만드는 행렬 (주파수, 마이크, 마이크)."""
    mics = torch.tensor(mics, dtype=torch.float64)
    freq = torch.fft.rfftfreq(N, 1 / SR, dtype=torch.float64)
    value, vector = torch.linalg.eigh(torch.sinc(2 * freq[:, None, None] * torch.cdist(mics, mics) / C))
    return (vector * value.clamp(min=0).sqrt()[:, None]).to(device, torch.complex64)


def diffuse(noise, mics):
    """마이크마다 독립인 잡음 (장면, 마이크, 시간)을 사방에서 오는 소리로 섞는다."""
    root = diffuse_root(tuple(map(tuple, mics.tolist())), noise.device)
    return torch.fft.irfft(torch.einsum("fmk,bkf->bmf", root, torch.fft.rfft(noise)), N)


def forest_noise(gen, batch, mics):
    """사방에서 오는 나뭇잎 소리 + 마이크마다 독립적인 바람 소리. 반환: (장면, 마이크, 시간), 세기 1."""
    leaves = colored(normal(gen, batch, len(mics), N), lambda f: (f / 2000).clamp(max=1) / (1 + (f / 6000) ** 2))
    leaves = diffuse(leaves, mics)
    t = torch.arange(N, device=gen.device) / SR
    gust = 1 + 0.5 * torch.sin(2 * math.pi * uniform(gen, (batch, 1, 1), 0.2, 1) * t
                               + uniform(gen, (batch, 1, 1), 0, 2 * math.pi))
    wind = colored(normal(gen, batch, len(mics), N), lambda f: 1 / (1 + (f / 80) ** 2))
    share = uniform(gen, (batch, 1, 1), 0, 0.5)
    noise = (1 - share).sqrt() * leaves * gust + share.sqrt() * wind
    return noise / noise.square().mean((1, 2), keepdim=True).sqrt()


def make_scenes(gen, batch, drone_db=None, vehicle_db=None, drone_f0=(120, 220), mics=MICS):
    """소음(세기 1)에 드론과 차량을 섞는다. *_db는 소음 대비 크기, -inf면 없음, None이면 학습용 무작위.

    반환: 소리 (장면, 마이크, 시간), 정답 (장면, 시각, 종류, 3). 정답은 방향 단위벡터이고 소리가 없으면 0.
    """
    levels = []
    for value, chance in ((drone_db, 0.7), (vehicle_db, 0.5)):
        if value is None:
            level = uniform(gen, (batch,), -20, 10)
            level[uniform(gen, (batch,), 0, 1) > chance] = -math.inf
        else:
            level = torch.full((batch,), float(value), device=gen.device)
        levels.append(level)
    levels = torch.stack(levels, 1)
    position, velocity = paths(gen, batch)
    mics = torch.as_tensor(mics, dtype=torch.float32, device=gen.device)
    heard = propagate(sources(gen, batch, drone_f0), position, velocity, mics)
    heard = heard / heard.square().mean((2, 3), keepdim=True).sqrt()
    audio = forest_noise(gen, batch, mics) + (heard * (10 ** (levels / 20))[..., None, None]).sum(1)
    track = position[:, None] + velocity[:, None] * STEP_TIME.to(gen.device)[:, None, None]
    truth = track / track.norm(dim=-1, keepdim=True) * torch.isfinite(levels)[:, None, :, None]
    return audio / audio.square().mean((1, 2), keepdim=True).sqrt(), truth
