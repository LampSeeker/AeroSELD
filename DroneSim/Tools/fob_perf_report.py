"""fob_perf.py가 남긴 측정을 표로 요약한다: python fob_perf_report.py [-g] base1 base2 ... (-g: GPU 패스도)

이름을 a+b처럼 묶으면 여러 번 잰 값의 가운데를 쓴다. 기다린 시간이 섞이지 않은 스레드별 시간(ms)이고, 1프레임 최댓값과 99백분위도 낸다.
"""
import csv
import re
import statistics
import sys
from pathlib import Path

HOME = Path(__file__).resolve().parents[1] / "Saved" / "perf"
SHOW = {"FrameTime": "frame", "GameThreadTime": "game", "RenderThreadTime": "draw", "GPUTime": "gpu", "RHIThreadTime": "rhit",
        "GPUMem/LocalUsedMB": "vramMB", "RHI/DrawCalls": "draws", "SceneCulling/NumUpdatedInstances": "moved",
        "Exclusive/RenderThread/EventWait/Visibility": "waitVis", "Exclusive/GameThread/TickActors": "tickAct", "PhysicalUsedMB": "ramMB"}


def load(path):
    rows = list(csv.reader(open(path, encoding="utf-8", errors="replace")))
    head = [r for r in rows if "FrameTime" in r][-1]  # 재는 동안 열이 늘 수 있어 끝에 다시 적힌 머리글을 쓴다
    at = {n: head.index(n) for n in SHOW if n in head}
    data = [r for r in rows if not r[0].startswith('[') and len(r) > at["FrameTime"] and re.fullmatch(r"[\d.]+", r[at["FrameTime"]])][2:]
    return {n: [float(r[i] or 0) if i < len(r) else 0. for r in data] for n, i in at.items()}


def passes(log, spot):
    """ProfileGPU의 그래픽 파이프: 패스 이름별 (자기만의 시간, 깊이, 하위까지의 시간)"""
    text = open(log, encoding="utf-8", errors="replace").read()
    text = text[text.index(f"FOBPERF {spot}"):]
    text = text[text.index("Graphics pipeline 0"):]
    made = []
    for line in text.splitlines()[1:]:
        if "GPU Profile for Frame" in line or "FOBPERF" in line:
            break
        found = re.findall(r"([\d.]+) ms", line)
        if len(found) == 2:
            label = re.split(r"[^\x00-\x7f]", line)[-2] if re.search(r"[^\x00-\x7f]\s*$", line) else re.split(r"[^\x00-\x7f]", line)[-1]
            made.append((label.strip(), len(label) - len(label.lstrip()), float(found[0]), float(found[1])))
    return made


def main(args):
    gpu = "-g" in args
    for group in (a for a in args if a != "-g"):
        log = open(HOME / f"{group.split('+')[0]}.log", encoding="utf-8", errors="replace").read()
        # 화면 없이 실행하면 ResX가 무시될 수 있다. 실제로 그린 해상도를 함께 적는다
        print(f"{group} {set(re.findall(r'(\d+x\d+ -> \d+x\d+)', log))}\n{'':14}{'fps':>7}{'p99':>8}{'max':>8}" + "".join(f"{v:>9}" for v in SHOW.values()))
        for spot in ("forest", "gate", "yard", "outer"):
            if not (HOME / group.split("+")[0] / f"{spot}_stand.csv").exists():  # outer는 3km로 넓힌 뒤에 생긴 지점이다
                continue
            for how in ("stand", "walk"):
                runs = [load(HOME / n / f"{spot}_{how}.csv") for n in group.split("+")]
                mid = {n: statistics.median(statistics.median(r[n]) for r in runs) for n in runs[0]}
                every = sorted(v for r in runs for v in r["FrameTime"])
                print(f"{spot + ' ' + how:14}{1000 / mid['FrameTime']:7.0f}{every[int(.99 * len(every))]:8.1f}{every[-1]:8.1f}"
                      + "".join(f"{mid.get(n, 0):9.{0 if v in ('vramMB', 'draws', 'moved', 'ramMB') else 2}f}" for n, v in SHOW.items()))
            if gpu:
                for label, depth, own, total in passes(HOME / f"{group.split('+')[0]}.log", spot):
                    if total >= .25:
                        print(f"      {total:7.2f} {own:7.2f}  {' ' * depth}{label[:100]}")


if __name__ == "__main__":
    main(sys.argv[1:])
