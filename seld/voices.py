"""실제로 녹음한 소리를 학습용 음원 텐서로 바꾼다. DDL 녹음은 쓰지 않는다.

드론: DroneNoise Database (Salford 대학, CC BY 4.0) - 기종 4개가 10m 높이에서 지나가거나 떠 있는 소리
주변: SONYC-Backgrounds (뉴욕 대학, CC BY 4.0) - 도시 센서의 10초 배경 녹음
"""
import argparse
import struct
import tarfile
from pathlib import Path

import numpy as np
import torch

from doa import SR
from field import LENGTH, loudness

DATA = Path("D:/datasets")
FORMATS = {(1, 16): ("<i2", 2**15), (1, 32): ("<i4", 2**31), (3, 32): ("<f4", 1)}


def read(data):
    """wav 바이트 -> 첫 채널, 16kHz."""
    spot = data.index(b"fmt ") + 8
    kind, channels, rate, _, _, bits = struct.unpack("<HHIIHH", data[spot:spot + 16])
    if (kind, bits) not in FORMATS:
        raise ValueError(f"지원하지 않는 wav 형식: {kind}, {bits}비트")
    code, full = FORMATS[kind, bits]
    frame = bits // 8 * channels
    start = data.index(b"data", spot) + 8
    body = data[start:start + min(struct.unpack("<I", data[start - 4:start])[0], len(data) - start) // frame * frame]
    sound = np.frombuffer(body, code).reshape(-1, channels)[:, 0].astype(np.float64) / full
    size = len(sound) * SR // rate
    spec = np.fft.rfft(sound)[:size // 2 + 1]
    spec = np.pad(spec, (0, size // 2 + 1 - len(spec)))
    return np.fft.irfft(spec, size) * SR / rate


def cut(sound, count):
    """겹치지 않는 조각 가운데 큰 소리부터 count개. 반환: (개수, LENGTH), 세기 1."""
    parts = torch.tensor(sound[:len(sound) // LENGTH * LENGTH].reshape(-1, LENGTH), dtype=torch.float32)
    level = loudness(parts, ())[:, 0]
    best = level.argsort(descending=True)[:count]
    return (parts / level[:, None])[best]


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("kind", choices=("drones", "others"))
    a = p.parse_args()
    parts = []
    if a.kind == "drones":
        for path in sorted((DATA / "DroneNoise").glob("Ed_*.wav")):
            sound = read(path.read_bytes())
            # 지나가는 녹음(F15)은 머리 위를 지날 때만 크고, 제자리 비행(H00)은 내내 크다
            parts.append(cut(sound, 8 if "_H00_" in path.name else 2))
    else:
        with tarfile.open(DATA / "SONYC" / "SONYC-Backgrounds.tar.gz") as archive:
            for item in archive:
                if item.isfile() and item.name.endswith(".wav"):
                    parts.append(cut(read(archive.extractfile(item).read()), 2))
    out = torch.cat(parts)
    torch.save(out, DATA / f"{a.kind}.pt")
    print(a.kind, f"녹음 {len(parts)}개, 조각 {len(out)}개 x {LENGTH / SR:.1f}초")
