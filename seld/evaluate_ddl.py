"""실제 야외 녹음에서 드론 방위를 얼마나 맞히는지, 기준선과 학습한 모델을 같은 2초 창으로 비교한다."""
import argparse
import json
from pathlib import Path

import numpy as np
import torch

from calibrate import CALIBRATION, OUT as MICS_FILE, align
from ddl import PIECE, ROOT, load
from masksrp import AZ, EL, GRID, MaskSrp
from scenes import N
from seld import Seld

OUT = Path(__file__).parent / "output" / "field"
WINDOW = 20  # 2초
MOVE, LOST, TRUST = 2.0, 0.003, {"mask": 0.5, "classic": 30.0}  # 추적 설정. 개발용 녹음으로만 정한다
# 개발용. 이 녹음만 보면서 고친다. 나머지는 시험용이고 모델 학습에도 선택에도 쓰지 않는다
DEV = (*CALIBRATION.values(), "290321-T006", "310321-T024", "310321-T012")
RANGES = ((5, 40), (40, 60), (60, 80), (80, 110), (110, 250))
BANDS = ((300, 7000), (100, 1000), (300, 2000), (300, 4000), (1000, 7000))


def turns():
    """날짜별 배열 회전. 더 정밀하게 풀린 31일 배치를 기준으로 하고, 역산용 녹음만으로 정한 값이다."""
    first, second = (np.array(m) for m in json.loads(MICS_FILE.read_text()).values())
    angle = np.radians(align(first, second)[0])
    turn = np.array([[np.cos(angle), np.sin(angle), 0], [-np.sin(angle), np.cos(angle), 0], [0, 0, 1]])
    return dict(zip(CALIBRATION, (turn, np.eye(3)))), second


def windows(session, step=WINDOW, at=WINDOW // 2):
    """반환: 소리 (창, 마이크, N), 창 안 at번째 조각의 [방위, 거리, 고도, 기온], 앞 창과 끊겼는지."""
    audio, label = load(session)
    extra = (N - WINDOW * PIECE) // 2
    starts = [i for i in range(0, len(label) - WINDOW + 1, step)
              if label[i, 0] == label[i + WINDOW - 1, 0] and label[i + at, 3] > 5]
    clips = np.empty((len(starts), len(audio), N), audio.dtype)  # 겹치는 창은 GB 단위라 복사본을 만들지 않는다
    for clip, start in zip(clips, starts):
        clip[:] = np.pad(audio[:, start * PIECE:(start + WINDOW) * PIECE], ((0, 0), (extra, extra)), "reflect")
    labels = [label[i + at, 2:] for i in starts]
    # 앞 창과 이어지지 않는 창에서는 추적을 새로 시작한다
    fresh = np.r_[True, np.diff(starts) != step] if starts else np.zeros(0, bool)
    return torch.from_numpy(clips), np.array(labels).reshape(-1, 4), fresh


@torch.no_grad()
def track(maps, fresh, trust, pick=4):
    """지난 위치에서 멀리 뛰지 않는다는 조건으로 방향 지도를 이어 간다. 미래의 소리는 쓰지 않는다.

    maps: (창, 시각, 방향) 로그 점수. trust: 한 시각의 점수를 얼마나 믿을지. 반환: 창마다 pick번째 시각의 방향.
    """
    grid = GRID.to(maps.device)
    angle = torch.rad2deg(torch.arccos((grid @ grid.T).clamp(-1, 1)))
    move = torch.softmax(-0.5 * (angle / MOVE) ** 2, 0)  # 0.256초 동안 몇 도쯤 움직이는지
    belief, found = None, []
    for window, start in zip((maps * trust).softmax(-1), fresh):
        if start:
            belief = torch.full_like(window[0], 1 / len(grid))
        for step, seen in enumerate(window):
            belief = ((1 - LOST) * (move @ belief) + LOST / len(grid)) * seen
            belief = belief / belief.sum()
            if step == pick:
                peak = grid[belief.argmax()]
                found.append((belief * (grid @ peak > np.cos(np.radians(2.5 * AZ)))) @ grid)
    return torch.stack(found).cpu().numpy()  # 벡터의 길이 = 그 방향에 대한 확신


def azimuth_error(vectors, label):
    """vectors: x=북, y=서 단위벡터 (창, 3)."""
    guess = np.degrees(np.arctan2(-vectors[:, 1], vectors[:, 0]))
    return np.abs((guess - label[:, 0] + 180) % 360 - 180)


def normalized(audio):
    return audio / audio.square().mean((1, 2), keepdim=True).sqrt()


@torch.no_grad()
def classic(audio, mics, band):
    """기준선: 학습 없이 band 안의 모든 주파수를 똑같이 믿는 SRP-PHAT. 반환: 2초 전체의 방향, 시각별 지도."""
    tool = MaskSrp().to(audio.device)
    freq = torch.fft.rfftfreq(1024, 1 / 16000)[8:456]
    keep = ((freq >= band[0]) & (freq <= band[1])).float().to(audio.device)
    steer, found, steps = tool.steering(mics), [], []
    for part in audio.split(32):
        total = (tool.spectra(part)[0] * keep).unflatten(2, (8, -1)).mean(3).transpose(1, 2)
        maps = torch.cat([total.real.flatten(2), total.imag.flatten(2)], 2) @ steer.T / (28 * keep.sum())
        total = maps.mean(1)
        found.append(tool.grid[total.argmax(1)] * total.amax(1, keepdim=True))  # 길이 = 결맞음 정도
        steps.append(maps)
    return torch.cat(found).cpu().numpy(), torch.cat(steps)


@torch.no_grad()
def guess_mask(model, audio, mics):
    """반환: 창 가운데의 방향, 시각별 지도, 드론이 있다는 확률.

    방향 벡터의 길이는 확률이 그 봉우리에 모인 정도다.
    """
    model.eval()
    found, steps, sure = [], [], []
    for part in audio.split(32):
        maps, present = model(part, mics)
        best = maps[:, 3:5, 0].mean(1).softmax(-1)
        peak = model.grid[best.argmax(1)]
        near = best * ((peak @ model.grid.T) > np.cos(np.radians(2.5 * AZ)))  # 봉우리 주변의 무게중심
        found.append(near @ model.grid)
        steps.append(maps[:, :, 0])
        sure.append(present[:, 3:5, 0].mean(1).sigmoid())
    return torch.cat(found).cpu().numpy(), torch.cat(steps), torch.cat(sure).cpu().numpy()


@torch.no_grad()
def guess_crnn(model, audio, turn):
    """이 모델은 31일 배치만 알기 때문에, 나온 방향을 배열이 돌아간 만큼 돌려 준다."""
    model.eval()
    out = torch.cat([model(part)[:, 3:5, 0].mean(1) for part in audio.split(32)]).cpu().numpy()
    return out @ turn


def build(kind, device):
    return (MaskSrp() if kind == "mask" else Seld(8)).to(device)


def predict(model, session, device, tracking=False):
    """반환: 방위 오차, 확신(추정 벡터의 길이), 정답."""
    turn, mics = turns()
    turn = turn[session[:6]]
    audio, label, fresh = windows(session)
    if not len(label):
        return np.zeros(0), np.zeros(0), label
    audio = normalized(audio.to(device))
    if isinstance(model, MaskSrp):
        vectors, maps, _ = guess_mask(model, audio, torch.tensor(mics @ turn, dtype=torch.float32, device=device))
        if tracking:
            vectors = track(maps, fresh, TRUST["mask"])
    elif isinstance(model, Seld):
        vectors = guess_crnn(model, audio, turn)
    else:
        vectors, maps = classic(audio, torch.tensor(mics @ turn, dtype=torch.float32, device=device), model)
        if tracking:
            vectors = track(maps, fresh, TRUST["classic"])
    return azimuth_error(vectors, label), np.linalg.norm(vectors, axis=1), label


def average_precision(good, sure):
    """확신이 큰 순서로 답을 내놓을 때의 정밀도를 평균한다. 모르는 창에서 확신하면 깎인다. 모든 창에 드론이 있다."""
    good = np.asarray(good)[np.argsort(-np.asarray(sure), kind="stable")]
    return float((np.cumsum(good) / np.arange(1, len(good) + 1) * good).sum() / len(good))


def report(name, results):
    """녹음마다 길이가 크게 달라, 녹음별 비율의 평균을 대표값으로 쓴다."""
    each = {s: float((e < 10).mean()) for s, (e, _, _) in results.items()}
    precision = np.mean([average_precision(e < 10, c) for e, c, _ in results.values()])
    print(f"{name:>22} 10° 이내 {np.mean(list(each.values())):4.0%} AP {precision:.3f} | " + " ".join(f"{s[-4:]} {v:.0%}" for s, v in each.items()), flush=True)
    return precision


def sessions(split):
    names = [p.stem for p in sorted((ROOT / "16k").glob("*.npz"))]
    return [n for n in names if (n in DEV) == (split == "dev")]


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--models", nargs="*", default=[], help="output/field 안의 이름. mask_ 또는 crnn_으로 시작")
    p.add_argument("--split", choices=("dev", "test"), default="dev")
    a = p.parse_args()
    device = "cuda" if torch.cuda.is_available() else "cpu"
    everything = {}
    for name in [*BANDS, *a.models]:
        if isinstance(name, tuple):
            model = name
        else:
            model = build(name.split("_")[0], device)
            model.load_state_dict(torch.load(OUT / f"{name}.pt", weights_only=True, map_location=device))
        for tracking in (False,) if isinstance(model, Seld) else (False, True):
            results = {s: predict(model, s, device, tracking) for s in sessions(a.split)}
            title = f"{name}{' + 추적' if tracking else ''}"
            everything[title] = {s: r for s, r in results.items() if len(r[0])}
            report(title, everything[title])
    for day in CALIBRATION:
        for low, high in RANGES:
            row = {}
            for name, results in everything.items():
                parts = [e[(l[:, 1] > low) & (l[:, 1] <= high)] for s, (e, _, l) in results.items() if s.startswith(day)]
                error = np.concatenate(parts) if parts else np.zeros(0)
                if len(error):
                    row[name] = f"{(error < 10).mean():.0%}"
            if row:
                print(day, f"{low}~{high}m ({len(error)}개)", row)
    OUT.mkdir(parents=True, exist_ok=True)
    np.save(OUT / f"{a.split}.npy", everything, allow_pickle=True)
