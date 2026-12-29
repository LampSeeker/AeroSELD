"""RealMAN(CC BY 4.0)의 실제 야외 다채널 소음에서 학습에 쓸 부분만 뽑아 32kHz로 저장한다.

flac 해독에만 soundfile이 필요해서 프로젝트 환경 대신 임시 환경으로 실행한다:
  uv run --no-project --python 3.13 --with soundfile --with numpy python noise_bank.py
--unseen을 붙이면 학습에 쓰지 않은 장소로 거짓 경보 시험용 묶음을 만든다.
"""
import argparse
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path("D:/datasets/RealMAN")
CLIPS = {"Park": 30, "Roadside2": 20, "SunkenPlaza2": 15, "Terrace2": 13}
UNSEEN = {"Terrace1": 20, "Roadside1": 20}
# 반지름 9cm 원(17~24), 반지름 6cm 원의 절반, 긴 직선 끝(25, 27), 위아래(28, 31)
CHANNELS = (*range(17, 25), 9, 11, 13, 15, 25, 27, 28, 31)
RATE, SECONDS = 32000, 58
TAR = "C:/Windows/System32/tar.exe"  # Git Bash의 tar는 rar를 못 연다


def positions():
    """RealMAN 공개 코드 audiowu_high_array_geometry의 좌표(m)."""
    ring = lambda r: np.array([[r * np.cos(a), r * np.sin(a), 0] for a in np.arange(8) * np.pi / 4])
    return np.concatenate([[[0, 0, 0]], ring(0.03), ring(0.06), ring(0.09), [[-0.12, 0, 0], [0.12, 0, 0], [0.15, 0, 0]],
                           [[0, 0, 0.09], [0, 0, 0.045], [0, 0, -0.045], [0, 0, -0.09]]])


def read(path):
    import soundfile
    sound, rate = soundfile.read(path)
    sound = sound[:rate * SECONDS]
    size = RATE * SECONDS
    return np.fft.irfft(np.fft.rfft(sound)[:size // 2 + 1], size) * RATE / rate


def main(root, wanted_clips):
    clips, names = [], []
    with tempfile.TemporaryDirectory(dir=root) as folder:
        for scene, count in wanted_clips.items():
            listed = subprocess.run([TAR, "tf", str(root / f"{scene}.rar")], capture_output=True, text=True, check=True).stdout.split()
            stems = sorted({n.rsplit("_CH", 1)[0] for n in listed if n.endswith(".flac")})
            stems = [stems[i] for i in np.linspace(0, len(stems) - 1, min(count, len(stems))).astype(int)]
            wanted = Path(folder) / "wanted.txt"
            wanted.write_text("\n".join(f"{s}_CH{c}.flac" for s in stems for c in CHANNELS))
            subprocess.run([TAR, "xf", str(root / f"{scene}.rar"), "-C", folder, "-T", str(wanted)], check=True)
            for stem in stems:
                with ThreadPoolExecutor(6) as pool:
                    sound = np.stack(list(pool.map(read, [Path(folder) / f"{stem}_CH{c}.flac" for c in CHANNELS])))
                sound -= sound.mean(1, keepdims=True)
                clips.append((sound / np.abs(sound).max() * 32000).astype(np.int16))
                names.append(stem)
            print(scene, len(stems), "개", flush=True)
    np.save(root / "bank.npy", np.stack(clips))
    np.savez(root / "bank_info.npz", mics=positions()[list(CHANNELS)], names=names)
    print("저장", len(clips), "개 x", SECONDS, "초")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--unseen", action="store_true")
    unseen = p.parse_args().unseen
    main(ROOT / "unseen" if unseen else ROOT, UNSEEN if unseen else CLIPS)
