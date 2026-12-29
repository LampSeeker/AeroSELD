"""통합 시연: 실제 야외 녹음 -> 방향 추정 -> 추적 -> PTZ 카메라. 언리얼이 카메라가 보는 화면을 찍는다.

실시간 장비처럼 지금까지의 2초만 듣고 0.2초마다 카메라에 명령한다. 소리와 드론의 움직임은 실제 녹음이고 화면만 가상이다.
순서: python demo.py 모델이름 -> 언리얼에서 forest.py 실행 -> python demo.py --film
"""
import argparse
import json
from pathlib import Path

import numpy as np
import torch
from PIL import Image, ImageDraw

from evaluate_ddl import (AZ, EL, GRID, OUT as MODELS, TRUST, WINDOW, build, classic, guess_mask, normalized,
                          sessions, track, turns, windows)
from ptz import CAMERA_HEIGHT, FOV, HEIGHT, PARTS, WIDTH, bounding_box, drone_points, turn as spin

SESSION = "290321-T005"  # 시험용 가운데 결과를 보기 전에 정했다
OUT = Path(__file__).parent / "output" / "demo"
HOP = 2                  # 0.2초마다 명령
SPEED = 60               # 카메라가 1초에 돌 수 있는 각도
SECONDS = 60             # 앞에서부터 영상으로 만들 길이
BAND = (1000, 7000)      # 개발용 녹음에서 가장 좋았던 기준선


@torch.no_grad()
def listen(model, session, device):
    """반환: 시각마다의 방향(길이=확신), 방향 지도, 그 순간의 정답."""
    rotate, mics = turns()
    mics = torch.tensor(mics @ rotate[session[:6]], dtype=torch.float32, device=device)
    audio, label, fresh = windows(session, HOP, WINDOW - 1)
    if not len(label):
        return np.zeros((0, 3)), None, label
    maps = []
    for part in audio.split(128):
        part = normalized(part.to(device))
        maps.append((classic(part, mics, model) if isinstance(model, tuple) else guess_mask(model, part, mics))[1][:, -1:])
    maps = torch.cat(maps)
    return track(maps, fresh, TRUST["classic" if isinstance(model, tuple) else "mask"], pick=0), maps[:, 0].cpu().numpy(), label


def steer(vectors, threshold):
    """추정 방향으로 카메라를 돌린다. 확신이 threshold보다 작으면 그 자리에서 기다린다. 반환: (시각, [방위, 고도])."""
    aim, path = np.zeros(2), []
    for v in vectors:
        size = np.linalg.norm(v)
        if size > threshold:
            goal = np.degrees([np.arctan2(v[1], v[0]), np.arcsin(np.clip(v[2] / size, -1, 1))])
            move = goal - aim
            move[0] = (move[0] + 180) % 360 - 180
            aim = aim + np.clip(move, -SPEED * HOP / 10, SPEED * HOP / 10)
            aim[0] %= 360
        path.append(aim)
    return np.array(path)


def places(label):
    """정답 위치(m). x=북, y=서, z=위."""
    bearing = np.radians(label[:, 0])
    return np.stack([label[:, 1] * np.cos(bearing), -label[:, 1] * np.sin(bearing), label[:, 2]], 1)


def in_view(aim, position):
    shape = drone_points()
    return float(np.mean([bounding_box(shape + p, *a) is not None for a, p in zip(aim, position)]))


def make_plan(name, device):
    model = build("mask", device)
    model.load_state_dict(torch.load(MODELS / f"{name}.pt", weights_only=True, map_location=device))
    report = {"session": SESSION, "model": name}
    for title, tool in (("model", model), ("baseline", BAND)):
        # 기다림 기준은 개발용 녹음의 평균 화면 안 비율이 가장 높은 값으로 정한다
        heard = [listen(tool, s, device) for s in sessions("dev")]
        scores = {q: np.mean([in_view(steer(v, q), places(l)) for v, _, l in heard]) for q in np.arange(0, 1, 0.1)}
        threshold = max(scores, key=scores.get)
        vectors, maps, label = listen(tool, SESSION, device)
        aim, position = steer(vectors, threshold), places(label)
        report[title] = {"threshold": float(threshold), "dev_in_view": float(scores[threshold]), "in_view": in_view(aim, position)}
        # 시연 녹음 하나만 보면 치우칠 수 있어 시험용 전체로도 잰다
        everyone = {s: in_view(steer(v, threshold), places(l)) for s in sessions("test")
                    for v, _, l in [listen(tool, s, device)] if len(l)}
        report[title] |= {"test_in_view": float(np.mean(list(everyone.values()))), "each": everyone}
        print(title, report[title], flush=True)
        if title == "model":
            kept = aim, position, maps, vectors
    aim, position, maps, vectors = kept
    count, shape = SECONDS * 10 // HOP, drone_points()
    heading = np.degrees(np.arctan2(*np.gradient(position, axis=0)[:, 1::-1].T))
    frames = [{"image": f"{i:04d}.png", "drone": position[i].tolist(), "drone_yaw": float(heading[i]), "az": float(aim[i, 0]),
               "el": float(aim[i, 1]), "box": bounding_box(spin(shape, heading[i]) + position[i], *aim[i])} for i in range(count)]
    OUT.mkdir(parents=True, exist_ok=True)
    np.savez(OUT / "sound.npz", maps=maps[:count], vectors=vectors[:count], position=position[:count])
    (OUT / "plan.json").write_text(json.dumps({"width": WIDTH, "height": HEIGHT, "fov": FOV, "camera_height": CAMERA_HEIGHT,
                                               "parts": PARTS, "results": report, "frames": frames}, indent=1))


def sky(scores, size=360):
    """위에서 내려다본 하늘. 가운데가 머리 위, 가장자리가 지평선, 위쪽이 북쪽."""
    y, x = np.mgrid[:size, :size]
    north, west = (size / 2 - y) / (size / 2), (size / 2 - x) / (size / 2)
    height = 90 * (1 - np.hypot(north, west))
    rows, cols = len(GRID) // (360 // AZ), 360 // AZ
    row = np.clip(np.round(height / EL), 0, rows - 1).astype(int)
    col = np.round(np.degrees(np.arctan2(west, north)) / AZ).astype(int) % cols
    middle = np.median(scores)  # 절반은 배경으로 어둡게 두고 봉우리만 드러낸다
    level = (np.clip((scores - middle) / (scores.max() - middle + 1e-9), 0, 1) ** 2).reshape(rows, cols)[row, col] * (height >= 0)
    return Image.fromarray(np.stack([20 + 225 * level, 26 + 150 * level, 38 + 40 * level], -1).astype("uint8"))


def spot(point, size=360):
    flat = 1 - np.degrees(np.arcsin(point[2] / np.linalg.norm(point))) / 90
    way = np.arctan2(point[1], point[0])
    return size / 2 * (1 - flat * np.sin(way)), size / 2 * (1 - flat * np.cos(way))


def film():
    """왼쪽은 카메라 화면(초록 네모=드론의 실제 위치), 오른쪽은 소리로 본 하늘(초록 원=정답, 흰 십자=추정)."""
    plan, sound = json.loads((OUT / "plan.json").read_text()), np.load(OUT / "sound.npz")
    pages = []
    for i, frame in enumerate(plan["frames"]):
        shot = Image.open(OUT / "images" / frame["image"]).convert("RGB").resize((640, 360))
        if frame["box"]:
            x0, y0, x1, y1 = (v / 2 for v in frame["box"])
            ImageDraw.Draw(shot).rectangle([x0 - 5, y0 - 5, x1 + 5, y1 + 5], outline=(90, 255, 120), width=2)
        heaven = sky(sound["maps"][i])
        draw = ImageDraw.Draw(heaven)
        x, y = spot(sound["position"][i])
        draw.ellipse([x - 9, y - 9, x + 9, y + 9], outline=(90, 255, 120), width=2)
        if np.linalg.norm(sound["vectors"][i]) > plan["results"]["model"]["threshold"]:
            x, y = spot(sound["vectors"][i])
            draw.line([x - 6, y, x + 6, y], fill="white", width=2)
            draw.line([x, y - 6, x, y + 6], fill="white", width=2)
        page = Image.new("RGB", (1000, 360))
        page.paste(shot, (0, 0))
        page.paste(heaven, (640, 0))
        pages.append(page)
    pages[0].save(OUT / "demo.webp", save_all=True, append_images=pages[1:], duration=100 * HOP, loop=0, quality=70)
    sheet = Image.new("RGB", (2000, 1440))
    for k, i in enumerate(np.linspace(0, len(pages) - 1, 8).astype(int)):
        sheet.paste(pages[i], (1000 * (k % 2), 360 * (k // 2)))
    sheet.save(OUT / "demo.png")
    print(f"{len(pages)}장, 드론이 화면 안에 있는 장면 {np.mean([f['box'] is not None for f in plan['frames']]):.0%}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("model", nargs="?", help="output/field 안의 mask 모델 이름")
    p.add_argument("--film", action="store_true", help="촬영된 화면을 영상으로 묶는다")
    a = p.parse_args()
    if a.film:
        film()
    elif a.model:
        make_plan(a.model, "cuda" if torch.cuda.is_available() else "cpu")
    else:
        p.error("모델 이름이나 --film이 필요합니다")
