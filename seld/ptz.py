"""소리로 추정한 방향으로 PTZ 카메라를 돌렸을 때 드론이 화면에 들어오는지 잰다."""
import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from doa import angle_error, direction, locate, record

WIDTH, HEIGHT, FOV = 1280, 720, 30  # FOV는 가로 화각(도)
FOCAL = WIDTH / 2 / np.tan(np.radians(FOV / 2))
CAMERA_HEIGHT = 2.0  # 마이크와 카메라는 같은 위치 (m)
SNRS = (10, 0, -5, -10, -15)
RENDER_SNRS = (0, -10)
OUT = Path(__file__).parent / "output" / "ptz"

# 드론 모양 (m). 언리얼도 이 목록을 읽어 만들기 때문에 화면과 정답 박스의 크기가 같다
PARTS = [
    {"shape": "Cube", "center": [0, 0, 0], "size": [0.30, 0.20, 0.10], "yaw": 0},
    {"shape": "Cube", "center": [0, 0, 0.02], "size": [0.80, 0.03, 0.03], "yaw": 45},
    {"shape": "Cube", "center": [0, 0, 0.02], "size": [0.80, 0.03, 0.03], "yaw": -45},
] + [{"shape": "Cylinder", "center": [0.28 * x, 0.28 * y, 0.06], "size": [0.30, 0.30, 0.01], "yaw": 0}
     for x in (1, -1) for y in (1, -1)]


def turn(points, yaw):
    c, s = np.cos(np.radians(yaw)), np.sin(np.radians(yaw))
    return points @ np.array([[c, s, 0], [-s, c, 0], [0, 0, 1]])


def drone_points():
    """박스 계산에 쓸 드론 겉면의 점들."""
    ring = np.radians(np.arange(0, 360, 15))
    outline = {"Cube": np.array([[x, y] for x in (-0.5, 0.5) for y in (-0.5, 0.5)]),
               "Cylinder": 0.5 * np.stack([np.cos(ring), np.sin(ring)], -1)}
    points = []
    for part in PARTS:
        flat = outline[part["shape"]]
        solid = np.concatenate([np.c_[flat, np.full(len(flat), z)] for z in (-0.5, 0.5)])
        points.append(turn(solid * part["size"], part["yaw"]) + part["center"])
    return np.concatenate(points)


def project(points, az, el):
    """카메라가 (az, el)을 볼 때 3D 점들의 픽셀 좌표. 카메라 뒤의 점은 nan."""
    forward, left, up = direction(az, el), direction(az + 90, 0), direction(az, el + 90)
    depth = points @ forward
    depth = np.where(depth > 0, depth, np.nan)
    return np.stack([WIDTH / 2 - FOCAL * (points @ left) / depth,
                     HEIGHT / 2 - FOCAL * (points @ up) / depth], -1)


def bounding_box(points, az, el):
    """드론 전체가 화면 안에 있으면 [x0, y0, x1, y1], 아니면 None."""
    pixels = project(points, az, el)
    low, high = pixels.min(0), pixels.max(0)
    if np.isnan(low).any() or (low < 0).any() or high[0] > WIDTH or high[1] > HEIGHT:
        return None
    return [*low.tolist(), *high.tolist()]


def flight(steps):
    """마이크 주위를 한 바퀴 돌며 거리와 높이가 바뀌는 경로. 반환: 위치(m), 진행 방향(도)."""
    a = np.linspace(0, 2 * np.pi, steps, endpoint=False)
    radius = 40 + 20 * np.sin(3 * a)
    path = np.stack([radius * np.cos(a), radius * np.sin(a), 18 + 12 * np.sin(5 * a + 1)], -1)
    step = np.roll(path, -1, 0) - path
    return path, np.degrees(np.arctan2(step[:, 1], step[:, 0]))


def make_plan(steps):
    rng = np.random.default_rng(42)
    shape, results, frames = drone_points(), [], []
    path, headings = flight(steps)
    for snr in SNRS:
        errors, seen = [], 0
        for i, (position, yaw) in enumerate(zip(path, headings)):
            # shortcut: 1초 녹음 동안 드론은 멈춰 있다고 가정, 추적 단계에서 이동과 도플러 추가
            az, el = locate(record(position, snr, rng))
            truth = np.degrees([np.arctan2(position[1], position[0]),
                                np.arcsin(position[2] / np.linalg.norm(position))])
            errors.append(angle_error(truth, (az, el)))
            box = bounding_box(turn(shape, yaw) + position, az, el)
            seen += box is not None
            if snr in RENDER_SNRS:
                frames.append({"image": f"snr{snr}_{i:03d}.png", "drone": position.tolist(),
                               "drone_yaw": float(yaw), "az": az, "el": el, "box": box})
        results.append({"snr_db": snr, "median_error_deg": float(np.median(errors)), "in_view": seen / steps})
        print(f"SNR {snr:>4} dB | 방향 오차 {np.median(errors):5.1f}° | 화면 안 {seen / steps:.0%}")
    OUT.mkdir(parents=True, exist_ok=True)
    plan = {"width": WIDTH, "height": HEIGHT, "fov": FOV, "camera_height": CAMERA_HEIGHT,
            "parts": PARTS, "results": results, "frames": frames}
    (OUT / "plan.json").write_text(json.dumps(plan, indent=1))


def iou(a, b):
    w, h = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    inter = max(w, 0) * max(h, 0)
    area = lambda r: (r[2] - r[0]) * (r[3] - r[1])
    return inter / (area(a) + area(b) - inter)


def check():
    """드론을 숨기고 찍은 배경과의 차이로 실제 드론 위치를 찾아 정답 박스와 비교한다."""
    scores, tiles = [], []
    for frame in json.loads((OUT / "plan.json").read_text())["frames"]:
        background = OUT / "background" / frame["image"]
        if not background.exists():
            continue
        image = Image.open(OUT / "images" / frame["image"]).convert("RGB")
        a, b = (np.asarray(x, int) for x in (image, Image.open(background).convert("RGB")))
        rows, cols = np.nonzero(np.abs(a - b).max(-1) > 12)
        if frame["box"]:
            drawn = [cols.min(), rows.min(), cols.max() + 1, rows.max() + 1] if len(rows) else [0, 0, 0, 0]
            scores.append(iou(frame["box"], drawn))
            x0, y0, x1, y1 = frame["box"]
            ImageDraw.Draw(image).rectangle([x0 - 4, y0 - 4, x1 + 4, y1 + 4], outline=(0, 255, 0), width=3)
        tiles.append(image.resize((480, 270)))
    if not scores:
        raise SystemExit("비교할 이미지가 없습니다. 언리얼 촬영을 먼저 실행하세요.")
    sheet = Image.new("RGB", (480 * 4, 270 * -(-len(tiles) // 4)))
    for i, tile in enumerate(tiles):
        sheet.paste(tile, (480 * (i % 4), 270 * (i // 4)))
    sheet.save(OUT / "preview.png")
    print(f"정답 박스와 화면 속 드론의 겹침(IoU): 평균 {np.mean(scores):.2f}, 최저 {min(scores):.2f} ({len(scores)}장)")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--steps", type=int, default=100)
    p.add_argument("--check", action="store_true", help="촬영된 이미지로 정답 박스 검사")
    a = p.parse_args()
    if a.steps < 1:
        p.error("steps must be positive")
    check() if a.check else make_plan(a.steps)
