"""드론이 없는 실제 야외 소음에서 얼마나 자주 "드론이 있다"고 하는지 잰다. 학습에 쓰지 않은 장소의 녹음만 쓴다.

DDL에는 드론이 없는 구간이 없어서 다른 데이터(RealMAN)로 잰다. 그래서 문턱마다 DDL의 드론을 얼마나 잡는지도 함께 적는다.
"""
import argparse
from pathlib import Path

import numpy as np
import torch

from evaluate_ddl import OUT, build, classic, guess_mask, normalized, sessions, turns, windows
from scenes import N

SCALE = 2.1  # RealMAN 반지름 9cm 원을 DDL 배열 크기(약 19cm)로 키운다. field.NoiseBank 참고
BAND = (1000, 7000)


def quiet_windows(folder, scale=SCALE):
    """반환: 겹치지 않는 창 (창, 8, N), 마이크 위치, 창마다의 장소 이름."""
    clips, info = np.load(folder / "bank.npy", mmap_mode="r"), np.load(folder / "bank_info.npz")
    size = int(2 * N / scale)
    count = clips.shape[-1] // size
    audio = torch.empty(len(clips) * count, 8, N)  # 전부 겹쳐 두면 메모리를 두 배로 써서 녹음마다 채운다
    for i, clip in enumerate(clips):
        parts = torch.tensor(clip[:8, :count * size].reshape(8, count, size)).transpose(0, 1).float()
        audio[i * count:(i + 1) * count] = torch.fft.irfft(torch.fft.rfft(parts), N)
    return audio, info["mics"][:8] * scale, np.repeat([n.split("/")[0] for n in info["names"]], count)


def threshold(scores, rate):
    """드론 없는 창의 rate만큼만 넘는 문턱."""
    return float(np.quantile(scores, 1 - rate))


def main(names, folder, split, device):
    audio, mics, place = quiet_windows(folder)
    print(f"드론 없는 창 {len(audio)}개:", dict(zip(*np.unique(place, return_counts=True))))
    rotate, home = turns()
    as_mics = lambda m: torch.tensor(m, dtype=torch.float32, device=device)
    for name in ["기준선", *names]:
        if name == "기준선":
            sure = lambda x, m: np.linalg.norm(classic(x, m, BAND)[0], axis=1)
        else:
            model = build("mask", device)
            model.load_state_dict(torch.load(OUT / f"{name}.pt", weights_only=True, map_location=device))
            sure = lambda x, m: guess_mask(model, x, m)[2]
        hear = lambda clips, m: np.concatenate([sure(normalized(c.to(device)), as_mics(m)) for c in clips.split(256)])
        empty = hear(audio, mics)
        drone = []
        for s in sessions(split):
            clips, label, _ = windows(s)
            if len(label):
                drone.append((hear(clips, home @ rotate[s[:6]]), label[:, 1]))
        score, far = (np.concatenate(x) for x in zip(*drone))
        print(name)
        for rate in (0.01, 0.05):
            line = threshold(empty, rate)
            each = " ".join(f"{low}~{high}m {(score[(far > low) & (far <= high)] > line).mean():.0%}"
                            for low, high in ((5, 60), (60, 110), (110, 250)) if ((far > low) & (far <= high)).any())
            print(f"  거짓 경보 {rate:.0%}일 때 드론 탐지 {(score > line).mean():.0%} | {each}")
        if name != "기준선":
            print("  확률 0.5를 문턱으로 쓰면 거짓 경보", " ".join(f"{p} {(empty[place == p] > 0.5).mean():.1%}" for p in np.unique(place)),
                  f"| 드론 탐지 {(score > 0.5).mean():.0%}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("models", nargs="*", help="output/field 안의 mask 모델 이름")
    p.add_argument("--noise", type=Path, required=True, help="noise_bank.py --unseen이 만든 폴더")
    p.add_argument("--split", choices=("dev", "test"), default="dev")
    a = p.parse_args()
    main(a.models, a.noise, a.split, "cuda" if torch.cuda.is_available() else "cpu")
