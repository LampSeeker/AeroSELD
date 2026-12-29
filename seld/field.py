"""실제 야외 녹음에 가깝게 만든 학습용 가상 소리.

scenes.py에 없던 것을 더했다: 땅 반사, 공기 흡음, 로터마다 다른 회전수, 마이크 감도·위치 오차,
강한 저주파 바람, 다른 방향에서 나는 짧은 소리. 값은 장면마다 무작위로 바꿔 특정 환경에 맞춰지지 않게 한다.
"""
import math

import numpy as np
import torch
import torch.nn.functional as F

from doa import C, SR
from scenes import N, PAD, STEP_TIME, diffuse, normal, propagate, uniform

LENGTH = N + 2 * PAD
VOICE = (300, 4000)  # 소리 크기를 비교하는 대역(Hz). 바람은 이 아래에 몰려 있어 전체 세기로 비교하면 왜곡된다


def curve(gen, batch, freq, spread, tilt=(0, 0)):
    """주파수에 따라 부드럽게 변하는 무작위 이득. spread: 굴곡 dB, tilt: 옥타브당 dB 범위. 반환: (장면, 주파수)."""
    octave = torch.log2(freq.clamp(min=30) / 1000)
    x = (octave + 5.1) / 8.2 * 11  # 30~8000Hz를 12개 점으로 나눈다
    low = x.floor().long().clamp(0, 10)
    knots = spread * normal(gen, batch, 12)
    bend = knots[:, low] + (knots[:, low + 1] - knots[:, low]) * (x - low)
    return 10 ** ((bend + uniform(gen, (batch, 1), *tilt) * octave) / 20)


def shape(sound, gain):
    """gain: (장면, 주파수)."""
    gain = gain.view(gain.shape[0], *[1] * (sound.dim() - 2), -1)
    return torch.fft.irfft(torch.fft.rfft(sound) * gain, sound.shape[-1])


def loudness(sound, dims):
    """VOICE 대역의 실효값."""
    freq = torch.fft.rfftfreq(sound.shape[-1], 1 / SR, device=sound.device)
    keep = (freq > VOICE[0]) & (freq < VOICE[1])
    power = torch.fft.rfft(sound)[..., keep].abs().square().sum(-1, keepdim=True) * 2 / sound.shape[-1] ** 2
    return (power.mean(dims, keepdim=True) if dims else power).sqrt().clamp(min=1e-8)


def slow(gen, shape_, rate):
    """초당 rate번 정도 변하는 부드러운 무작위 신호 (..., LENGTH), 대략 세기 1."""
    points = max(int(LENGTH / SR * rate), 2) + 1
    knots = normal(gen, math.prod(shape_), 1, points)
    return F.interpolate(knots, LENGTH, mode="linear", align_corners=True).view(*shape_, LENGTH)


def rotors(gen, batch):
    """로터 4개의 날개 소리 + 넓은 대역의 바람 가르는 소리."""
    freq = torch.fft.rfftfreq(LENGTH, 1 / SR, device=gen.device)
    base = 80 * (400 / 80) ** uniform(gen, (batch, 1, 1), 0, 1)
    wobble = 1 + 10 ** uniform(gen, (batch, 1, 1), -3, -1.5) * slow(gen, (batch, 4), 6)
    base = base * uniform(gen, (batch, 4, 1), 0.85, 1.15) * wobble
    phase = math.pi * torch.cumsum(base / SR, -1)  # 날개가 2장이라 축 회전수는 날개 소리의 절반
    tilt, tones = uniform(gen, (batch, 1, 1), 0, 1.5), torch.zeros(batch, LENGTH, device=gen.device)
    for k in range(1, 61):
        odd = 10 ** uniform(gen, (batch, 1, 1), -2, -0.3) if k % 2 else 1  # 축 회전수의 홀수 배는 보통 약하다
        amp = (k / 2) ** -tilt * odd * torch.exp(0.7 * normal(gen, batch, 1, 1)) * (base * k / 2 < 7500)
        tones += (amp * torch.sin(k * phase + uniform(gen, (batch, 4, 1), 0, 2 * math.pi))).sum(1)
    air = shape(normal(gen, batch, LENGTH), curve(gen, batch, freq, 4, (-6, 3)))
    ratio = 10 ** (uniform(gen, (batch, 1), -20, 5) / 20)
    return tones / loudness(tones, ()) + ratio * air / loudness(air, ())


def engines(gen, batch):
    """차량: 낮은 엔진 배음 + 타이어 소리."""
    freq = torch.fft.rfftfreq(LENGTH, 1 / SR, device=gen.device)
    base = uniform(gen, (batch, 1), 25, 80) * (1 + 0.02 * slow(gen, (batch,), 2))
    phase, tones = 2 * math.pi * torch.cumsum(base / SR, -1), torch.zeros(batch, LENGTH, device=gen.device)
    for k in range(1, 31):
        tones += k ** -0.6 * torch.exp(0.7 * normal(gen, batch, 1)) * torch.sin(k * phase + uniform(gen, (batch, 1), 0, 2 * math.pi))
    tire = shape(normal(gen, batch, LENGTH), curve(gen, batch, freq, 3, (-6, 0)))
    ratio = 10 ** (uniform(gen, (batch, 1), -5, 15) / 20)
    return tones / loudness(tones, ()) + ratio * tire / loudness(tire, ())


def distractors(gen, batch):
    """드론도 차량도 아닌 소리. 절반은 새소리·부딪히는 소리처럼 짧고, 절반은 비행기·기계처럼 계속 난다."""
    t = torch.arange(LENGTH, device=gen.device) / SR
    center = 500 * 12 ** uniform(gen, (batch, 1), 0, 1)
    tone = torch.sin(2 * math.pi * torch.cumsum(center * (1 + 0.1 * slow(gen, (batch,), 20)) / SR, -1))
    burst = normal(gen, batch, LENGTH)
    pick = uniform(gen, (batch, 1), 0, 1) < 0.5
    envelope = torch.zeros(batch, LENGTH, device=gen.device)
    for _ in range(4):
        start, width = uniform(gen, (batch, 1), 0, LENGTH / SR), 0.005 * 40 ** uniform(gen, (batch, 1), 0, 1)
        envelope += torch.exp(-((t - start) / width) ** 2)
    brief = torch.where(pick, tone, burst) * envelope
    freq = torch.fft.rfftfreq(LENGTH, 1 / SR, device=gen.device)
    lasting = shape(normal(gen, batch, LENGTH), curve(gen, batch, freq, 6, (-8, 3))) * torch.exp(0.4 * slow(gen, (batch,), 2))
    sound = torch.where(uniform(gen, (batch, 1), 0, 1) < 0.5, brief / loudness(brief, ()), lasting / loudness(lasting, ()))
    return sound


def background(gen, batch, mics, around=None):
    """주변 소리(없으면 사방에서 오는 소리를 합성) + 마이크마다 따로 부는 바람 + 기기 잡음. VOICE 대역 세기 1."""
    count = len(mics)
    freq = torch.fft.rfftfreq(N, 1 / SR, device=gen.device)
    if around is None:
        around = shape(diffuse(normal(gen, batch, count, N), mics), curve(gen, batch, freq, 5, (-8, 2)))
    wind = shape(normal(gen, batch, count, N), 1 / (1 + (freq / uniform(gen, (batch, 1), 30, 200)) ** 2))
    gust = torch.exp(0.6 * slow(gen, (batch, count), 3)[..., PAD:PAD + N])
    wind = wind * gust * 10 ** (uniform(gen, (batch, count, 1), -6, 6) / 20)
    # 바람은 전체 세기로, 기기 잡음과 주변 소리는 VOICE 대역 세기로 크기를 정한다
    wind = wind / wind.square().mean((1, 2), keepdim=True).sqrt() * 10 ** (uniform(gen, (batch, 1, 1), -20, 25) / 20)
    hiss = normal(gen, batch, count, N) * 10 ** (uniform(gen, (batch, 1, 1), -25, 0) / 20)
    noise = around / loudness(around, (1,)) + wind + hiss / 2
    return noise / loudness(noise, (1,))


def paths(gen, batch, kinds):
    """장면 가운데 순간의 위치와 속도. 0번은 하늘의 드론, 1번은 땅의 차량, 2번은 어디서든 나는 짧은 소리."""
    az = uniform(gen, (batch, kinds), 0, 2 * math.pi)
    el = torch.deg2rad(torch.stack([uniform(gen, (batch,), 2, 70), uniform(gen, (batch,), -3, 3),
                                    uniform(gen, (batch,), 0, 50)], 1))
    far = 10 * 25 ** uniform(gen, (batch, kinds), 0, 1)  # 10~250m
    position = far[..., None] * torch.stack([el.cos() * az.cos(), el.cos() * az.sin(), el.sin()], -1)
    heading = uniform(gen, (batch, kinds), 0, 2 * math.pi)
    speed = uniform(gen, (batch, kinds), 0, 15) * (far / 40).clamp(max=1)
    climb = torch.zeros_like(speed)
    climb[:, 0] = uniform(gen, (batch,), -1, 1)
    return position, torch.stack([speed * heading.cos(), speed * heading.sin(), climb], -1)


def make_field(gen, batch, mics, drone_db=None, vehicle_db=None, drones=None, others=None, noise=None):
    """scenes.make_scenes와 같은 형식의 (소리, 정답). *_db는 VOICE 대역에서 배경 대비 크기, None이면 무작위, -inf면 없음.

    noise: mics와 같은 배열로 녹음한 실제 배경 (장면, 마이크, N). 주면 합성 배경 대신 쓴다.
    drones, others: 실제 드론·도시 배경 녹음 (개수, LENGTH). 주면 절반의 장면에서 합성음 대신 쓴다.
    """
    device = gen.device
    mics = torch.as_tensor(mics, dtype=torch.float32, device=device)
    voice = rotors(gen, batch)
    other = distractors(gen, batch)
    if drones is not None:
        voice = _swap(gen, voice, drones)
    if others is not None:
        other = _swap(gen, other, others)
    freq = torch.fft.rfftfreq(LENGTH, 1 / SR, device=device)
    voice = shape(voice, curve(gen, batch, freq, 4, (-3, 3)))
    sound = torch.stack([voice, engines(gen, batch), other], 1)
    position, velocity = paths(gen, batch, 3)
    far = position.norm(dim=-1)
    # shortcut: 10도, 습도 70%의 ISO 9613-1 값(1/2/4/8kHz에서 3.7/9.7/33/117 dB/km)을 거듭제곱으로 근사. 날씨별 비교가 필요하면 원식 사용
    absorb = 10 ** (-far[..., None] * 0.0037 * (freq / 1000) ** 1.66 / 20)
    spec = torch.fft.rfft(sound) * absorb
    # 땅 반사 = 땅 아래 거울 위치에서 조금 약해진 같은 소리가 온다
    height = uniform(gen, (batch, 1), 0.3, 2.5)
    mirror = position.clone()
    mirror[..., 2] = -2 * height - position[..., 2]
    soft = 1 / (1 + (freq / (1000 * 8 ** uniform(gen, (batch, 1, 1), 0, 1))) ** 2)
    bounce = uniform(gen, (batch, 1, 1), 0, 0.95) * soft
    both = torch.cat([spec, spec * bounce], 1)
    mirrored = velocity * torch.tensor([1.0, 1.0, -1.0], device=device)
    true_mics = mics + 0.007 * normal(gen, batch, *mics.shape)  # 역산 오차 약 1cm와 도착 시간 오차를 흉내 낸다
    heard = propagate(torch.fft.irfft(both, LENGTH), torch.cat([position, mirror], 1),
                      torch.cat([velocity, mirrored], 1), true_mics, far.repeat(1, 2)[..., None, None])
    heard = heard[:, :3] + heard[:, 3:]
    levels = torch.stack([_level(gen, batch, drone_db, 0.65, (-22, 15)), _level(gen, batch, vehicle_db, 0.4, (-15, 15)),
                          _level(gen, batch, None, 0.5, (-15, 20))], 1)
    heard = heard / loudness(heard, (2,)) * (10 ** (levels / 20))[..., None, None]
    gain = 10 ** (1.5 * normal(gen, batch, mics.shape[0], 1) / 20)
    audio = (background(gen, batch, mics, noise) + heard.sum(1)) * gain
    track = position[:, None, :2] + velocity[:, None, :2] * STEP_TIME.to(device)[:, None, None]
    truth = track / track.norm(dim=-1, keepdim=True) * torch.isfinite(levels[:, None, :2, None])
    return audio / audio.square().mean((1, 2), keepdim=True).sqrt(), truth


class NoiseBank:
    """noise_bank.py가 저장한 실제 야외 소음을 무작위로 잘라 준다."""

    def __init__(self, folder, device, seed=0):
        self.path = folder / "bank.npy"
        self.mics = torch.tensor(np.load(folder / "bank_info.npz")["mics"], dtype=torch.float32, device=device)
        self.rng, self.device = np.random.default_rng(seed), device

    def draw(self, batch, count=8):
        """반환: (소음 (장면, 마이크, N), 마이크 위치).

        소리를 s배 느리게 재생하면 s배 큰 배열로 녹음한 것과 같다. 그래서 작은 배열로 큰 배열의 소음을 만든다.
        """
        scale = self.rng.uniform(1, 2.3)
        ring = self.rng.random() < 0.5  # 절반은 DDL과 비슷한 원형, 나머지는 아무 8개
        pick = np.arange(8) if ring else np.sort(self.rng.choice(len(self.mics), count, replace=False))
        size = int(2 * N / scale)  # 저장된 소음은 32kHz
        clips = np.load(self.path, mmap_mode="r")  # 열어 둔 채로 두면 파일 전체(4.6GB)가 메모리에 쌓인다
        parts = []
        for _ in range(batch):
            start = self.rng.integers(clips.shape[-1] - size)
            parts.append(clips[self.rng.integers(len(clips)), :, start:start + size][pick])
        spec = torch.fft.rfft(torch.tensor(np.stack(parts), device=self.device).float())
        turn = self.rng.uniform(0, 2 * np.pi)
        c, s = np.cos(turn), np.sin(turn)
        turn = torch.tensor([[c, s, 0], [-s, c, 0], [0, 0, 1]], dtype=torch.float32, device=self.device)
        # irfft는 모자란 높은 주파수를 0으로 채우고, 남는 것은 버린다
        return torch.fft.irfft(spec, N), self.mics[pick] @ turn * scale


def _swap(gen, sound, bank):
    """장면의 절반을 실제 녹음으로 바꾼다."""
    real = bank[torch.randint(len(bank), (len(sound),), generator=gen, device=gen.device)]
    return torch.where(uniform(gen, (len(sound), 1), 0, 1) < 0.5, real, sound)


def _level(gen, batch, value, chance, span):
    if value is not None:
        return torch.full((batch,), float(value), device=gen.device)
    level = uniform(gen, (batch,), *span)
    return torch.where(uniform(gen, (batch,), 0, 1) < chance, level, -math.inf)
