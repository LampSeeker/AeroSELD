"""Summarize paired and available fixes from a completed standalone inbound pass."""
import argparse
import re
from collections import defaultdict
from pathlib import Path
from statistics import median


ENTRY = re.compile(
    r"AeroSELD compare pass=(\d+) seq=(\d+) dist_m=([\d.]+)"
    r" err7_m=([-\d.]+) err3_m=([-\d.]+) nodes=(\d+) overlap=(\d+)"
)
BANDS = ((800, 1401), (300, 800), (100, 300), (0, 100))


def report(path, epochs):
    text = path.read_text(encoding="utf-8", errors="replace")
    passes = set(map(int, re.findall(r"flight mode=2 pass=(\d+)\b", text)))
    if any(epoch + 1 not in passes for epoch in epochs):
        raise ValueError("A selected pass has not finished its approach")
    samples = defaultdict(list)
    rows = defaultdict(list)
    for match in ENTRY.finditer(text):
        run, _, distance, seven, three, nodes, overlap = map(float, match.groups())
        if run not in epochs:
            continue
        rows[run].append((distance, seven, three, nodes, overlap))
        for low, high in BANDS:
            if low <= distance < high:
                samples[low].append((seven, three))
                break
    if any(epoch not in rows for epoch in epochs):
        raise ValueError("No comparison frames in a selected pass")

    lines = [
        "# 1.4 km 분산 마이크 네트워크 실행 결과",
        "",
        f"UE 5.8 Standalone에서 기본 반사 설정(0.45)으로 고속 접근 {len(epochs)}회를 실행했다. "
        "거리는 UDP 장면 송신 시점의 기지 중심 수평거리이며 오차는 같은 시점 드론과 추정점 사이의 3D 직선거리다. "
        "전파 지연, 배열별 도달 시각 차이, 모델 시간창의 영향이 포함된다.",
        "",
        "| 구간 | 프레임 | 7노드 유효 · 중앙 오차 | 3노드 유효 · 중앙 오차 | 동시 유효 | 동시 유효 중앙 오차 7노드 / 3노드 | 감소율 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    paired_all = []
    for low, high in BANDS:
        band = samples[low]
        paired = [(a, b) for a, b in band if a >= 0 and b >= 0]
        paired_all.extend(paired)
        label = f"{min(1400, high):,}–{low:,} m"
        error, improvement = "—", "—"
        if paired:
            a, b = map(median, zip(*paired))
            error = f"{a:.1f} / {b:.1f} m"
            if b > 0:
                improvement = f"{100 * (1 - a / b):+.1f}%"
        seven = [a for a, _ in band if a >= 0]
        three = [b for _, b in band if b >= 0]
        seven_text = f"{len(seven)} · {median(seven):.1f} m" if seven else "0 · —"
        three_text = f"{len(three)} · {median(three):.1f} m" if three else "0 · —"
        lines.append(f"| {label} | {len(band)} | {seven_text} | {three_text} | {len(paired)} | {error} | {improvement} |")
    if paired_all:
        a, b = map(median, zip(*paired_all))
        lines.extend(["", f"전체 동시 유효 {len(paired_all)}프레임의 중앙 오차는 7노드 {a:.1f} m, 3노드 {b:.1f} m였다."])
    def first(run, index):
        distance = next((row[0] for row in rows[run] if row[index] >= 0), None)
        return f"{distance:,.1f} m" if distance is not None else "미검출"

    lines.extend(["", f"비교 프레임 {sum(map(len, rows.values()))}개. 패스별 첫 위치 추정의 기지 기준 수평거리는 다음과 같다.", "",
                  "| 패스 | 7노드 | 3노드 |", "| --- | ---: | ---: |"])
    lines.extend(f"| {run} | {first(run, 1)} | {first(run, 2)} |" for run in epochs)
    lines.extend(["", "3노드는 기존 등가중 최소제곱과 6 m RMS 잔차 기준을 사용한다. "
                  "7노드는 두 광선으로 만든 후보에 대해 5° 이내의 전방 광선 네 개 이상을 요구한 후 "
                  "신뢰도와 거리를 가중해 다시 푼다. 감소율은 동일 프레임에서 두 방식 모두 유효한 표본만 비교한다.",
                  "",
                  "합성 입력은 직접음과 중정 기준면의 1차 반사를 사용한다. 550 m 반구는 시각화용 기하 범위다. "
                  "산악 반사의 실측 응답과 탐지 확률은 추가 검증이 필요하다.",
                  "",
                  "[실행 캡처](../../docs/media/doa_multi_hemisphere.png)"])
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--pass", dest="epochs", type=int, action="append")
    args = parser.parse_args()
    args.output.write_text(report(args.log, args.epochs or [1]), encoding="utf-8")
