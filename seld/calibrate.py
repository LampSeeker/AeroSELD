"""DDL에 공개되지 않은 마이크 8개의 위치를, 드론이 도는 녹음에서 거꾸로 계산한다.

드론 방향 u(정답)와 마이크 쌍의 시간차 t(측정)를 알면 t = -u·(m_i - m_j)/c 에서 모르는 것은 위치 m뿐이다.
"""
import json
from itertools import combinations
from pathlib import Path

import numpy as np

from ddl import PIECE, load
from doa import SR

# 날짜별로 하나씩만 역산에 쓴다. 나머지 녹음은 모두 시험용이고, 결과를 보고 바꾸지 않는다
CALIBRATION = {"290321": "290321-T004", "310321": "310321-T003"}
OUT = Path(__file__).parent / "ddl_mics.json"
PAIRS = list(combinations(range(8), 2))
BLOCK = 5            # 0.5초씩 묶어 시간차를 잰다
FRAME, UP = 1600, 16
REACH = 384          # 살펴볼 최대 시간차 = 1.5ms (마이크 간격 약 50cm)
BAND = (300, 7000)


def sound_speed(kelvin):
    return 20.05 * np.sqrt(kelvin)


def correlations(session, block=BLOCK):
    """반환: 시간차별 점수 (묶음, 쌍, 2*REACH+1), 묶음별 [방위, 거리, 고도, 기온]."""
    audio, label = load(session)
    size, freq = 4096, np.fft.rfftfreq(4096, 1 / SR)
    keep = (freq > BAND[0]) & (freq < BAND[1])
    i, j = zip(*PAIRS)
    curves, labels = [], []
    for start in range(0, len(label) - block + 1, block):
        if label[start, 0] != label[start + block - 1, 0]:
            continue  # 중간에 빠진 조각이 있는 묶음
        x = audio[:, start * PIECE : (start + block) * PIECE]
        frames = np.stack([x[:, k : k + FRAME] for k in range(0, x.shape[1] - FRAME + 1, FRAME // 2)])
        spec = np.fft.rfft(frames * np.hanning(FRAME), size)
        cross = (spec[:, i] * spec[:, j].conj()).sum(0)
        curve = np.fft.irfft(np.where(keep, cross / (np.abs(cross) + 1e-20), 0), size * UP)
        curve = curve[:, np.arange(-REACH, REACH + 1)]
        curves.append((curve / np.abs(curve).max(1, keepdims=True)).astype(np.float32))
        labels.append(label[start + block // 2, 2:])
    return np.array(curves), np.array(labels)


def slowness(label):
    """드론 방향 단위벡터 / 음속. x=북, y=서, z=위."""
    bearing, elevation = np.radians(label[:, 0]), np.arctan2(label[:, 2], label[:, 1])
    unit = np.stack([np.cos(elevation) * np.cos(bearing), -np.cos(elevation) * np.sin(bearing), np.sin(elevation)], 1)
    return unit / sound_speed(label[:, 3])[:, None]


def solve(u, delay, weight):
    """가중 최소제곱. 위치의 중심은 원점으로 둔다."""
    rows = np.zeros((len(u), len(PAIRS), 8, 3))
    for q, (i, j) in enumerate(PAIRS):
        rows[:, q, i], rows[:, q, j] = -u, u
    w = weight.reshape(-1)
    a = np.vstack([rows.reshape(-1, 24) * w[:, None], np.tile(np.eye(3), 8) * 1e-3])
    return np.linalg.lstsq(a, np.r_[delay.reshape(-1) * w, np.zeros(3)], rcond=None)[0].reshape(8, 3)


def predicted(mics, u):
    return np.stack([-(u @ (mics[i] - mics[j])) for i, j in PAIRS], 1)


def fit(curves, u):
    step = SR * UP
    delay = (curves.argmax(-1) - REACH) / step
    weight = np.ones_like(delay)
    for scale in np.geomspace(1e-3, 2e-5, 40):  # 엉뚱한 봉우리의 영향력을 점점 줄인다
        mics = solve(u, delay, weight)
        weight = 1 / (1 + ((delay - predicted(mics, u)) / scale) ** 2)
    for reach in (40, 25, 15, 10, 6, 6, 6):     # 예상 위치 근처의 봉우리만 다시 고른다
        near = np.round(predicted(mics, u) * step).astype(int)[..., None] + REACH + np.arange(-reach, reach + 1)
        near = near.clip(0, 2 * REACH)
        value = np.take_along_axis(curves, near, 2)
        best = value.argmax(-1)[..., None]
        weight = np.take_along_axis(value, best, 2)[..., 0].clip(0) * ((best > 0) & (best < 2 * reach))[..., 0]
        mics = solve(u, (np.take_along_axis(near, best, 2)[..., 0] - REACH) / step, weight)
    return mics


def score(mics, curves, u):
    """정답 방향에서 읽은 평균 점수. 1이면 모든 쌍의 봉우리가 정확히 맞는다."""
    index = (np.round(predicted(mics, u) * SR * UP).astype(int) + REACH).clip(0, 2 * REACH)
    return float(np.take_along_axis(curves, index[..., None], 2).mean())


def align(a, b):
    """b를 수평으로 돌려 a에 맞춘다. 반환: 돌린 각도, 마이크별 남은 차이(m)."""
    za, zb = a[:, 0] + 1j * a[:, 1], b[:, 0] + 1j * b[:, 1]
    angle = np.angle((za * zb.conj()).sum())
    turned = zb * np.exp(1j * angle)
    return np.degrees(angle), np.sqrt(np.abs(za - turned) ** 2 + (a[:, 2] - b[:, 2]) ** 2)


if __name__ == "__main__":
    found = {}
    for day, session in CALIBRATION.items():
        curves, label = correlations(session)
        ok = label[:, 1] > 5
        curves, u = curves[ok], slowness(label[ok])
        mics = fit(curves, u)
        found[day] = mics
        half = np.arange(len(u)) // 40 % 2 == 0
        spread = np.linalg.norm(fit(curves[half], u[half]) - fit(curves[~half], u[~half]), axis=1)
        print(f"{session}: 점수 {score(mics, curves, u):.2f}, 절반씩 따로 풀었을 때 차이 최대 {spread.max() * 100:.1f}cm")
        print(np.round(mics * 100, 1))
    angle, gap = align(*found.values())
    print(f"두 날의 배치: {angle:.1f}° 돌리면 마이크별 차이 {np.round(gap * 100, 1)}cm")
    OUT.write_text(json.dumps({day: mics.round(4).tolist() for day, mics in found.items()}, indent=1))
