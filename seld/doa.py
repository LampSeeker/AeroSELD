import argparse
import json
from itertools import combinations
from pathlib import Path

import numpy as np
from PIL import Image

SR = 16000
C = 343.0  # 음속 (m/s)
FRAME = 1024
UP = 16  # 마이크 간격이 14cm라 시간차가 최대 약 7샘플뿐이어서, 1/16 샘플 단위로 잰다
MICS = 0.05 * np.array([[1, 1, 1], [1, -1, -1], [-1, 1, -1], [-1, -1, 1]])  # 정사면체 (m)
PAIRS = list(combinations(range(len(MICS)), 2))


def direction(az, el):
    """방위각·고도각(도) -> 단위벡터. x=정면, y=왼쪽, z=위."""
    az, el = np.radians(az), np.radians(el)
    return np.stack([np.cos(el) * np.cos(az), np.cos(el) * np.sin(az), np.sin(el)], -1)


def drone(n, rng):
    """프로펠러 배음(기본 주파수의 정수배) + 바람 가르는 광대역 소리."""
    t = np.arange(n) / SR
    f0 = rng.uniform(120, 220) * (1 + 0.02 * np.sin(2 * np.pi * rng.uniform(0.5, 2) * t))
    phase = 2 * np.pi * np.cumsum(f0) / SR
    tones = sum(np.sin(k * phase + rng.uniform(0, 2 * np.pi)) / k for k in range(1, 31))
    return tones + 0.3 * rng.standard_normal(n)


def record(position, snr_db, rng, seconds=1.0):
    """position(m)에 있는 드론을 마이크 4개로 녹음한다. 반환: (마이크, 샘플)."""
    # shortcut: 반사음·공기 흡음·다른 음원 없음, 실제 녹음과 비교하기 전에 추가
    n, pad = int(SR * seconds), 256
    source = drone(n + 2 * pad, rng)
    delay = (np.linalg.norm(position - MICS, axis=1) - np.linalg.norm(position)) / C
    freq = np.fft.rfftfreq(len(source), 1 / SR)
    shifted = np.fft.rfft(source) * np.exp(-2j * np.pi * freq * delay[:, None])
    clean = np.fft.irfft(shifted, len(source))[:, pad:-pad]
    noise = rng.standard_normal(clean.shape)
    return clean + noise * np.sqrt((clean**2).mean() / 10 ** (snr_db / 10))


def gcc_phat(audio, whiten=True, band=(0, SR)):
    """마이크 쌍마다 '시간차 -> 일치하는 정도'를 구한다. whiten=False면 PHAT을 끄고, band(Hz) 밖은 버린다. 반환: (쌍, 시간차)."""
    frames = audio[:, : audio.shape[1] // FRAME * FRAME].reshape(len(audio), -1, FRAME)
    spec = np.fft.rfft(frames * np.hanning(FRAME))
    cross = np.stack([(spec[i] * spec[j].conj()).sum(0) for i, j in PAIRS])
    # PHAT: 크기는 버리고 위상(=시간차)만 남겨 봉우리를 뾰족하게 만든다
    if whiten:
        cross = cross / (np.abs(cross) + 1e-12)
    freq = np.fft.rfftfreq(FRAME, 1 / SR)
    return np.fft.irfft(cross * ((freq >= band[0]) & (freq <= band[1])), FRAME * UP)


def direction_map(audio, whiten=True, band=(0, SR)):
    """모든 방향의 점수. 반환: (고도 0~90도, 방위 0~359도)."""
    az, el = np.meshgrid(np.arange(360), np.arange(91))
    gcc = gcc_phat(audio, whiten, band)
    score = np.zeros(az.shape)
    for corr, (i, j) in zip(gcc, PAIRS):
        lag = -direction(az, el) @ (MICS[i] - MICS[j]) / C
        score += corr[np.round(lag * SR * UP).astype(int) % len(corr)]
    return score


def locate(audio):
    score = direction_map(audio)
    el, az = np.unravel_index(score.argmax(), score.shape)
    return int(az), int(el)


def angle_error(a, b):
    return np.degrees(np.arccos(np.clip(direction(*a) @ direction(*b), -1, 1)))


def save_map(path, score, truth):
    """가로=방위각, 세로=고도각(위가 하늘). 초록 네모=정답."""
    gray = ((score - score.min()) / np.ptp(score) * 255).astype("uint8")
    rgb = np.repeat(gray[..., None], 3, -1)
    az, el = np.round(truth).astype(int)
    for d in range(-4, 5):
        for e, a in ((el - 4, az + d), (el + 4, az + d), (el + d, az - 4), (el + d, az + 4)):
            if 0 <= e <= 90:
                rgb[e, a % 360] = (0, 255, 0)
    Image.fromarray(rgb[::-1]).resize((1440, 364), Image.Resampling.NEAREST).save(path)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--trials", type=int, default=100)
    p.add_argument("--out", type=Path, default=Path("output"))
    a = p.parse_args()
    if a.trials < 1:
        p.error("trials must be positive")
    a.out.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(42)
    results = []
    for snr in (20, 10, 0, -5, -10, -15, -20):
        errors = []
        for _ in range(a.trials):
            truth = rng.uniform(0, 360), rng.uniform(5, 80)
            audio = record(direction(*truth) * rng.uniform(20, 100), snr, rng)
            errors.append(angle_error(truth, locate(audio)))
        save_map(a.out / f"map_snr{snr}.png", direction_map(audio), truth)
        results.append({"snr_db": snr, "median_deg": float(np.median(errors)),
                        "p90_deg": float(np.percentile(errors, 90)),
                        "within_10deg": float(np.mean(np.array(errors) < 10))})
        print("SNR {snr_db:>4} dB | 중앙값 {median_deg:6.1f}° | 90% {p90_deg:6.1f}° | 10° 이내 {within_10deg:.0%}".format(**results[-1]))
    (a.out / "metrics.json").write_text(json.dumps({"trials": a.trials, "results": results}, indent=2))


if __name__ == "__main__":
    main()
