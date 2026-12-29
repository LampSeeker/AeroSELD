"""실제 야외 드론 녹음 DDL(Zenodo 6459183, CC BY 4.0)을 읽는다.

0.1초 조각을 녹음별로 이어 붙이고 96kHz를 16kHz로 줄여 저장한다. 방위는 doa.py에 맞춰
x=북쪽, y=서쪽, z=위로 바꾼다 (원본은 북쪽에서 시계방향).
"""
import argparse
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from doa import SR

ROOT = Path("D:/datasets/DDL")
RAW_SR = 96000
WAV_BYTES = 44 + 9600 * 8 * 4  # 정상 조각 = 0.1초, 8채널, 32비트
PIECE = SR // 10


def parse(name):
    """파일 이름 -> (순번, 방위°, 수평거리m, 고도m, 기온K)."""
    digits = lambda s: int(s.lstrip("0") or 0)
    return (int(name[-10:-4]), digits(name[18:21]), digits(name[21:24]), digits(name[24:27]), digits(name[27:31]) / 10)


def read_wav(data):
    """32비트 정수 8채널 wav. 반환: (채널, 샘플)."""
    start = data.index(b"data") + 8
    return np.frombuffer(data[start:], "<i4").reshape(-1, 8).T.astype(np.float32) / 2**31


def shrink(audio):
    """96kHz -> 16kHz. 8kHz보다 높은 소리를 먼저 없애 겹침 왜곡을 막는다."""
    n = audio.shape[-1] * SR // RAW_SR
    return (np.fft.irfft(np.fft.rfft(audio)[..., : n // 2 + 1], n) * SR / RAW_SR).astype(np.float32)


def sessions():
    """녹음별 조각 목록. 비어 있거나 여러 조각이 한 파일에 몰린 것은 정답 시각을 믿을 수 없어 뺀다.

    소리가 완전히 같은 복사본도 뺀다 (T004는 뒤 절반이 앞 절반의 복사본이다).
    """
    with zipfile.ZipFile(ROOT / "MLSP_2022_Real_Data.zip") as z:
        found, seen = {}, set()
        for item in sorted(z.infolist(), key=lambda i: i.filename[-10:]):
            if item.filename.endswith(".wav") and item.file_size == WAV_BYTES and (item.filename.split("/")[-2], item.CRC) not in seen:
                seen.add((item.filename.split("/")[-2], item.CRC))
                found.setdefault(item.filename.split("/")[-2], []).append(item.filename)
    return {k: sorted(v, key=lambda p: p[-10:]) for k, v in found.items()}


def convert(session, paths):
    """이어지는 조각끼리 묶어 변환한다. label 열: 묶음 번호, 순번, 방위, 거리, 고도, 기온."""
    out = ROOT / "16k" / f"{session}.npz"
    if out.exists():
        return
    label = np.array([parse(p.split("/")[-1]) for p in paths])
    group = np.r_[0, np.cumsum(np.diff(label[:, 0]) != 1)]
    parts = []
    with zipfile.ZipFile(ROOT / "MLSP_2022_Real_Data.zip") as z:
        for g in range(group[-1] + 1):
            audio = np.concatenate([read_wav(z.read(paths[i])) for i in np.flatnonzero(group == g)], 1)
            parts.append(np.stack([shrink(channel) for channel in audio]))
    out.parent.mkdir(exist_ok=True)
    partial = out.with_suffix(".tmp.npz")
    np.savez(partial, audio=np.concatenate(parts, 1), label=np.c_[group, label])
    partial.rename(out)
    print(session, f"{len(paths) / 10:.0f}초, 묶음 {group[-1] + 1}개", flush=True)


def load(session):
    data = np.load(ROOT / "16k" / f"{session}.npz")
    return data["audio"], data["label"]


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--only", help="이 글자가 들어간 녹음만 변환")
    a = p.parse_args()
    jobs = [(k, v) for k, v in sessions().items() if not a.only or a.only in k]
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(lambda job: convert(*job), jobs))
