"""FOB 맵의 배치 계획과 산악 높이맵을 만든다. 언리얼 없이 실행한다: python DroneSim/Tools/fob_terrain.py

기지의 외곽, 언덕, 시설 자리는 fob_reference.py가 만든 배치 설계도에서 읽는다.

결과는 _orca_workspace/02_custom_assets/terrain/ 에 둔다.
  HM_MountainFOB.png   16비트 높이맵 3025 x 3025 (1픽셀 1m)
  T_FOB_SiteMask.png   지면 재질용 마스크, 4032m 사방 (R 자갈길, G 도로, B 이끼와 풀)
  T_FOB_BaseMask.png   기지 둘레 256m 사방의 세밀한 마스크 (R 바퀴 자국, G 젖음과 물웅덩이, B 접지 음영)
  T_FOB_BaseMask_N.png 같은 자리의 요철 노멀 (DirectX 방향)
  T_FOB_Grunge.png     시설에 입히는 얼룩. 이어 붙는다 (R 얼룩, G 빗물 자국, B 젖은 자리)
  clutter.json         풀, 자갈, 파편, 절벽을 심을 점 {종류: [[x, y, z, roll, yaw, 배율], ...]}. fob_pcg.py가 심는다
  outskirts.json       반경 1km 밖에 드문드문 심을 가문비. 형식은 clutter.json의 한 종류와 같다
  plan.json            좌표는 m, 원점은 기지 한가운데 지면, x 동쪽, y 남쪽 (언리얼과 같은 방향)

지형은 3024m 사방이고 가운데 1000m 사방이 부지다. 가운데 2016m 사방은 3km로 넓히기 전과 똑같이 나와야 한다(terrain).
그 밖은 outskirts()가 산으로 두른다. 10m 간격의 땅 높이는 01_inventory/terrain_heightmap_3km.json에 따로 내보낸다.
"""
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.append(str(Path(__file__).resolve().parents[1] / "Content" / "Python"))
import fob_layout
from fob_reference import mound

OUT = Path(__file__).resolve().parents[2] / "_orca_workspace" / "02_custom_assets" / "terrain"
GRID = OUT.parents[1] / "01_inventory" / "terrain_heightmap_3km.json"
SEED, SIZE = 58, 3025  # 언리얼 지형 조각(126m)의 배수에 1을 더한 크기라야 한다
HALF = (SIZE - 1) / 2
CORE, KEEP = 1008, 1000  # 땅을 손대지 않는 사각형의 절반 폭, 식생을 손대지 않는 반경(m). 사각형 귀퉁이의 땅이 바뀌면 PCG의 나무 추첨이 안쪽까지 다시 섞인다
FLOOR = -8  # 지형 끝이 내려앉는 높이. 그 밖은 fob_level.py가 같은 높이에 까는 들판이다
SITE = 1000
OUTLINE = np.array(fob_layout.OUTLINE)  # 방벽. 배치 설계도에서 온다
FLAT = 12  # 방벽 밖으로 이만큼까지 완전히 평평하다
HELIPAD = (150, -5, 22)  # x, y, 반지름
DETAIL = 256  # 세밀한 마스크가 덮는 폭(m)
OUT_OF = {name: lambda far, g=g: tuple(np.add(g["at"], np.multiply(g["out"], far))) for name, g in fob_layout.SPEC["gates"].items()}  # 출입구에서 바깥으로 far m
RIDGE, MAX_GRADE = 130, 0.10
# 능선에 솟은 봉우리: x, y, 높이, 밑면 반지름. 도로가 지나는 골짜기를 피해 둔다. 사이의 낮은 곳이 안부가 된다
PEAKS = ((-70, -500, 184, 310), (-330, -330, 132, 241), (130, -390, 96, 172), (420, -270, 168, 288), (430, 40, 108, 218), (330, 330, 136, 264),
         (-420, 20, 148, 264), (-380, 330, 104, 218), (60, 520, 120, 264), (-120, -830, 200, 379), (700, -120, 208, 368), (-760, -180, 208, 391))
ROADS = {
    # 기지 가까이는 조감도의 길을 따른다: 정문 앞에서 남서쪽으로 빠지고, 남쪽 울타리 밖으로 갈래가 하나 있다
    "main": {"width": 7, "points": [OUT_OF["southwest"](-6), OUT_OF["southwest"](0), OUT_OF["southwest"](13), (-54, 44), (-78, 58), (-100, 88), (-112, 140), (-125, 210), (-150, 300), (-110, 400), (-140, 520), (-230, 680), (-260, 840), (-300, 1008)]},
    "north": {"width": 5, "points": [OUT_OF["north"](-6), OUT_OF["north"](0), (42.6, -47), (54.9, -59.5), (62, -75), (80, -115), (110, -155), (150, -190), (215, -280), (225, -400), (300, -520), (420, -640), (520, -800), (560, -1008)]},
    "helipad": {"width": 5, "points": [OUT_OF["southwest"](13), (-27, 50), (-10, 68), (25, 92), (80, 92), (125, 60), (148, 17)]},
}

# 반경 1km 밖으로 이어지는 길. 산 사이로 굽혀서, 기지에서 길을 따라 지형 끝이 내다보이지 않게 한다
FAR_ROADS = {
    "main_far": {"width": 7, "points": [(-300, 1008), (-325, 1110), (-270, 1210), (-150, 1290), (-90, 1390), (-130, 1512)]},
    "north_far": {"width": 5, "points": [(560, -1008), (580, -1110), (520, -1200), (400, -1270), (370, -1370), (430, -1512)]},
}
WIDTH = {name: road["width"] for name, road in {**ROADS, **FAR_ROADS}.items()}
OUTER_TREES = 1250  # 반경 1km 밖의 1제곱km당 가문비 수. 안쪽은 평균 7656, 바로 안쪽 고리(500~1000m)는 5196이다. 25%를 넘으면 fob_build.py check가 실패한다


def smooth(low, high, x):
    t = np.clip((x - low) / (high - low), 0, 1)
    return t * t * (3 - 2 * t)


def noise(rng, x, y, cell):
    """약 cell m마다 오르내리는 -1~1 얼룩(펄린). 격자 방향이 드러나지 않게 매번 돌려 놓는다."""
    turn, wrap = rng.uniform(0, 2 * np.pi), 64
    way = rng.uniform(0, 2 * np.pi, (wrap, wrap))
    gx, gy, shift = np.cos(way), np.sin(way), rng.uniform(0, wrap, 2)
    u = (np.cos(turn) * x - np.sin(turn) * y) / cell + shift[0]
    v = (np.sin(turn) * x + np.cos(turn) * y) / cell + shift[1]
    i, j = np.floor(u).astype(int), np.floor(v).astype(int)
    u, v = u - i, v - j

    def corner(a, b):
        at = (j + b) % wrap, (i + a) % wrap
        return gx[at] * (u - a) + gy[at] * (v - b)

    fu, fv = u ** 3 * (u * (6 * u - 15) + 10), v ** 3 * (v * (6 * v - 15) + 10)
    return 1.5 * ((corner(0, 0) * (1 - fu) + corner(1, 0) * fu) * (1 - fv) + (corner(0, 1) * (1 - fu) + corner(1, 1) * fu) * fv)


def curve(points, step=4):
    """점을 지나는 부드러운 선(Catmull-Rom)을 약 step m 간격으로 끊는다."""
    p = np.array([points[0], *points, points[-1]], float)
    made = []
    for a, b, c, d in zip(p, p[1:], p[2:], p[3:]):
        t = np.linspace(0, 1, max(2, int(np.hypot(*(c - b)) / step)), endpoint=False)[:, None]
        made.append(0.5 * (2 * b + (c - a) * t + (2 * a - 5 * b + 4 * c - d) * t ** 2 + (3 * b - a - 3 * c + d) * t ** 3))
    return np.vstack([*made, p[-1:]])


def nearest(x, y, line, reach, height=None):
    """격자 x, y에서 선까지의 거리와, 가장 가까운 자리의 선 높이. reach m보다 먼 곳은 계산하지 않고 큰 값으로 둔다."""
    best, level = np.full(x.shape, 1e9), np.zeros(x.shape)
    height = np.zeros(len(line)) if height is None else height
    for (ax, ay), (bx, by), ha, hb in zip(line, line[1:], height, height[1:]):
        near = (slice(*np.searchsorted(y[:, 0], (min(ay, by) - reach, max(ay, by) + reach))),
                slice(*np.searchsorted(x[0], (min(ax, bx) - reach, max(ax, bx) + reach))))
        px, py, dx, dy = x[near] - ax, y[near] - ay, bx - ax, by - ay
        t = np.clip((px * dx + py * dy) / (dx * dx + dy * dy), 0, 1)
        d = np.hypot(px - t * dx, py - t * dy)
        closer = d < best[near]
        best[near] = np.where(closer, d, best[near])
        level[near] = np.where(closer, ha + t * (hb - ha), level[near])
    return best, level


def wall_gap(x, y):
    """방벽까지의 거리(m). 기지 안쪽은 음수."""
    best, odd = np.full(np.shape(x), 1e9), np.zeros(np.shape(x), bool)
    for (ax, ay), (bx, by) in zip(OUTLINE, np.roll(OUTLINE, -1, 0)):
        dx, dy = bx - ax, by - ay
        t = np.clip(((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy), 0, 1)
        best = np.minimum(best, np.hypot(x - ax - t * dx, y - ay - t * dy))
        if dy:
            odd ^= ((ay > y) != (by > y)) & (x < ax + (y - ay) * dx / dy)
    return np.where(odd, -best, best)


def flat_gap(x, y):
    """평탄 구역(기지, 착륙장)까지의 거리. 안쪽은 0."""
    base = np.maximum(wall_gap(x, y) - FLAT, 0)
    pad = np.maximum(np.hypot(x - HELIPAD[0], y - HELIPAD[1]) - HELIPAD[2], 0)
    return np.minimum(base, pad)


def sample(z, points):
    i, j = np.clip(np.asarray(points).T + (len(z) - 1) / 2, 0, len(z) - 1.001)
    a, b, u, v = i.astype(int), j.astype(int), i % 1, j % 1
    return (z[b, a] * (1 - u) + z[b, a + 1] * u) * (1 - v) + (z[b + 1, a] * (1 - u) + z[b + 1, a + 1] * u) * v


def road_level(z, line, start=0):
    """도로를 따라 땅 높이를 고르고, 기울기를 MAX_GRADE 아래로 누른다. 첫 자리의 높이는 start다."""
    width = 15
    level = np.convolve(np.pad(sample(z, line), width // 2, mode="edge"), np.ones(width) / width, "valid") - start
    level[flat_gap(*line.T) < 12] = 0
    level[0] = 0
    along = np.r_[0, np.cumsum(np.hypot(*np.diff(line, axis=0).T))]
    rise = MAX_GRADE * abs(along[:, None] - along)  # 두 자리 사이에 허용되는 높이차
    limit = rise[:, level == 0].min(1)  # 평탄 구역에 닿는 자리는 0으로 고정
    return start + (np.clip(level, -limit, limit) + rise).min(1)


def cut_road(z, x, y, line, level, half):
    gap, level = nearest(x, y, line, 25, level)
    keep = smooth(half + 1, half + 16, gap)
    return z * keep + level * (1 - keep)


def terrain(lines):
    """난수를 뽑는 순서와 lines를 바꾸면 안쪽의 땅과 나무가 모두 달라진다. 바깥은 outskirts()에서 바꾼다."""
    rng = np.random.default_rng(SEED)
    y, x = np.mgrid[-HALF:HALF + 1, -HALF:HALF + 1]
    z = sum(amp * noise(rng, x, y, cell) for cell, amp in ((260, 7), (110, 3), (45, 1.2), (17, .45), (6, .15)))
    wx, wy = (v + 70 * noise(rng, x, y, 300) + 9 * noise(rng, x, y, 90) for v in (x, y))  # 능선이 곧지 않게 좌표를 흔든다
    ridges = sum(amp * (1 - np.sqrt(noise(rng, wx, wy, cell) ** 2 + .004)) ** 2 for cell, amp in ((520, .66), (230, .24), (100, .10)))
    valley = np.minimum(nearest(x, y, lines["main"][::6], 420)[0], nearest(x, y, lines["north"][::6], 420)[0])
    z += RIDGE * ridges * smooth(110, 620, np.hypot(x, y)) * (.12 + .88 * smooth(20, 420, valley))
    for px, py, tall, wide in PEAKS:
        z += tall * np.clip(1 - np.hypot(wx - px, wy - py) / wide, 0, 1) ** 1.35 * (.55 + .75 * ridges) * smooth(15, 170, valley)
    levels = {}
    z *= smooth(0, 70, flat_gap(x, y))
    for name, line in lines.items():
        levels[name] = road_level(z, line)
        z = cut_road(z, x, y, line, levels[name], ROADS[name]["width"] / 2)
    z *= smooth(0, 12, flat_gap(x, y))
    return z + mound(x, y), levels


def outskirts(z, lines, levels):
    """CORE 사각형 밖을 봉우리와 골짜기로 두르고, 지형 끝은 들판 높이로 내린다. 반환: 땅, 바깥 길의 높이."""
    rng = np.random.default_rng(SEED + 6)
    y, x = np.mgrid[-HALF:HALF + 1, -HALF:HALF + 1]
    wx, wy = (v + 180 * noise(rng, x, y, 380) + 12 * noise(rng, x, y, 80) for v in (x, y))
    rough = sum(amp * (1 - np.sqrt(noise(rng, wx, wy, cell) ** 2 + .004)) ** 2 for cell, amp in ((420, .6), (190, .28), (80, .12)))
    valley = np.min([nearest(x, y, line, 300)[0] for line in lines.values()], 0)
    bumps = (95 * np.clip(1 - abs((wx ** 6 + wy ** 6) ** (1 / 6) - 1270) / 280, 0, 1)) ** 4  # 봉우리 사이가 푹 꺼지지 않게 이어 주는 낮은 능선
    for k in range(30):  # 사각형 둘레를 따라 돌며 세운다
        way = 2 * np.pi * (k + rng.uniform(-.3, .3)) / 30
        far = rng.uniform(1200, 1370) / max(abs(np.cos(way)), abs(np.sin(way)))
        px, py = far * np.cos(way), far * np.sin(way)
        tall, wide = rng.uniform(130, 235), rng.uniform(290, 420)
        bumps += (tall * smooth(0, 1.15, 1 - np.hypot(wx - px, wy - py) / wide)) ** 4
    peaks = bumps ** .25  # 겹친 봉우리를 부드럽게 합친다. 큰 쪽을 고르면 칼로 벤 듯한 골이 생긴다
    wide = 210 * (1 + .7 * noise(rng, x, y, 260))  # 너비가 들쭉날쭉해야 테두리로 보이지 않는다
    # 바깥에는 절벽 메시를 두지 않으므로, 바위 등줄기를 땅에 직접 새긴다. 두 겹의 능선 무늬를 곱해 골이 갈라지게 한다
    crags = sum(amp * (1 - 2 * abs(noise(rng, x + .3 * wx, y + .3 * wy, cell))) for cell, amp in ((85, 13), (38, 5.5), (16, 1.8))) * smooth(20, 130, peaks)
    out = 1 - (1 - smooth(0, 1, (abs(x) - CORE) / wide)) * (1 - smooth(0, 1, (abs(y) - CORE) / wide))
    z = z + out * ((peaks * (.6 + .55 * rough) + crags) * smooth(12, 200, valley) - .6 * z * (1 - smooth(20, 260, valley)))
    ragged = 1 + .6 * noise(rng, x, y, 210)  # 끝선이 액자처럼 반듯하지 않게
    z = FLOOR + (z - FLOOR) * smooth(0, 230, (HALF - abs(x)) * ragged) * smooth(0, 230, (HALF - abs(y)) * ragged)
    far = {}
    for (name, line), start in zip(lines.items(), levels):
        far[name] = road_level(z, line, start)
        z += (cut_road(z, x, y, line, far[name], WIDTH[name] / 2) - z) * smooth(0, 12, np.maximum(abs(x), abs(y)) - CORE)
    return z, far


def outer_trees(z, lines):
    """반경 1km 밖의 가문비. 무리와 빈터가 생기게 심고, 급경사와 길은 비운다."""
    rng = np.random.default_rng(SEED + 7)
    q = rng.uniform(-HALF + 12, HALF - 12, (60000, 2))
    dy, dx = np.gradient(z)
    q = q[(np.hypot(*q.T) > KEEP + 4) & (sample(np.hypot(dx, dy), q) < 1)]
    for name, line in lines.items():
        q = q[nearest_line(q, line) > WIDTH[name] / 2 + 6]
    x, y = q.T
    q = q[np.argsort(rng.random(len(q)) ** (1 / smooth(-.5, .6, noise(rng, x, y, 90)).clip(.05)))[::-1]]
    count, grid, kept = round(OUTER_TREES * ((SIZE - 1) ** 2 - np.pi * KEEP ** 2) / 1e6), set(), []
    for x, y in q:
        cell = int(x // 6), int(y // 6)
        if len(kept) < count and cell not in grid:
            grid.add(cell)
            kept.append((x, y))
    q = np.array(kept)
    return np.column_stack([q, sample(z, q), np.zeros(count), rng.uniform(0, 360, count), rng.uniform(.6, 1.8, count)]).round(3).tolist()


def nearest_line(q, line):
    return np.min([np.hypot(*(q - p).T) for p in line], 0)


def skyline(z, x=0, y=0, eye=2, reach=960):
    """(x, y)에 서서 1도마다 올려다본 능선의 높이각(도). 나무는 빼고 땅만 잰다. eye는 눈의 해발 높이."""
    way, far = np.radians(np.arange(360)), np.arange(100, reach, 4)
    spots = np.stack([x + np.cos(way)[:, None] * far, y + np.sin(way)[:, None] * far], -1)
    rise = np.degrees(np.arctan2(sample(z, spots.reshape(-1, 2)).reshape(spots.shape[:2]) - eye, far))
    return np.where(abs(spots).max(-1) < HALF, rise, -90).max(1)


def site_mask(lines, size=4096, width=4 * CORE):
    """지형보다 넓게 그린다. 크기가 2의 거듭제곱이라야 밉이 생기고, 픽셀 자리가 2016m를 2048로 그리던 때와 같다."""
    rng = np.random.default_rng(SEED + 1)
    axis = ((np.arange(size) + .5) / size - .5) * width
    x, y = np.meshgrid(axis, axis)
    ragged = 1.6 * noise(rng, x, y, 7) + .8 * noise(rng, x, y, 2.5)
    lane = np.full(x.shape, 1e9)
    for path in fob_layout.SPEC["tracks"]:
        lane = np.minimum(lane, nearest(x, y, curve(path), 12)[0])
    pad = np.hypot(x - HELIPAD[0], y - HELIPAD[1]) - HELIPAD[2]
    gravel = 1 - smooth(-3, 3, np.minimum(lane - 5.5, pad - 5) + 2 * ragged)
    # 길을 벗어난 기지 안팎은 이끼와 풀이 얼룩덜룩하게 덮는다
    green = smooth(-.45, .3, noise(rng, x, y, 11) + .5 * noise(rng, x, y, 4)) * (1 - .6 * smooth(20, 70, flat_gap(x, y)))
    road = np.zeros_like(x)
    for name, line in lines.items():
        half = WIDTH[name] / 2
        road = np.maximum(road, 1 - smooth(half - .8, half + 1.5, nearest(x, y, line, 10)[0] + ragged))
    return np.stack([gravel, road, green * (1 - gravel) * (1 - road)], -1)


def base_ground(lines, plan, size=4096):
    """바퀴 자국, 물웅덩이, 접지 음영과 그 요철. 반환: 마스크, 노멀."""
    rng = np.random.default_rng(SEED + 3)
    axis = ((np.arange(size) + .5) / size - .5) * DETAIL
    x, y = np.meshgrid(axis, axis)
    wobble = .25 * noise(rng, x, y, 9)
    ruts, tread, lane = np.zeros_like(x), np.zeros_like(x), np.full(x.shape, 1e9)
    for path in [curve(t, 1.5) for t in fob_layout.SPEC["tracks"]] + [line for line in lines.values()]:
        path = path[(abs(path) < DETAIL / 2 + 10).all(1)]
        along = np.r_[0, np.cumsum(np.hypot(*np.diff(path, axis=0).T))]
        for shift, depth in ((0, 1), (.55, .6)):  # 같은 길을 조금 비켜 두 번 지나간다
            gap, where = nearest(x + shift, y + .6 * shift, path, 5, along)
            lane = np.minimum(lane, gap)
            wheel = abs(gap + wobble - 1.0)
            press = depth * (1 - smooth(.16, .34, wheel)) * ((where > 0) & (where < along[-1]))
            ruts = np.maximum(ruts, press)
            tread = np.maximum(tread, press * (.5 + .5 * np.sin(2 * np.pi * (where / .3 + wheel * 2))))
    ruts *= smooth(-.55, .1, noise(rng, x, y, 13))  # 마른 자리에서는 자국이 끊긴다
    shade = np.zeros_like(x)
    boxes = [(*np.add(a, b) / 2, np.hypot(*np.subtract(b, a)) / 2, .35, np.degrees(np.arctan2(b[1] - a[1], b[0] - a[0])))
             for f in fob_layout.SPEC["fence"] for a, b in zip(f["points"], f["points"][1:])]
    for px, py, a, b, yaw in boxes + [f[2:] for f in fob_layout.footprints(plan)]:
        reach, c, d = np.hypot(a, b) + 2, np.cos(np.radians(yaw)), np.sin(np.radians(yaw))
        near = tuple(slice(*np.searchsorted(axis, (v - reach, v + reach))) for v in (py, px))
        u, v = x[near] - px, y[near] - py
        out = np.hypot(np.maximum(abs(c * u + d * v) - a, 0), np.maximum(abs(c * v - d * u) - b, 0))
        shade[near] = np.maximum(shade[near], np.exp(-out / (.35 + .15 * min(a, b, 3))))
    low = noise(rng, x, y, 11) + .4 * noise(rng, x, y, 3) + .1 * noise(rng, x, y, .8) + .05 * noise(rng, x, y, .25)  # 물가가 들쭉날쭉하게
    track = 1 - smooth(1.2, 3.5, lane)
    pool = smooth(.4, .62, low) * np.maximum(track, .6 * smooth(.5, .75, low)) * (shade < .5)
    damp = np.clip(.6 * smooth(-.25, .4, low) * (1 - smooth(2, 6, lane)) + .5 * ruts + .55 * smooth(.05, .5, shade), 0, .6)
    wet = np.maximum(damp, pool)
    height = -.07 * ruts + .03 * tread * (1 - pool) - .05 * smooth(.25, .5, low) * track + .015 * noise(rng, x, y, .5) * (1 - pool)
    edge = 1 - smooth(DETAIL / 2 - 8, DETAIL / 2 - 1, np.maximum(abs(x), abs(y)))  # 마스크 밖과 이어지게
    dy, dx = np.gradient(height * edge * (1 - .9 * pool), DETAIL / size)
    long = np.sqrt(dx ** 2 + dy ** 2 + 1)
    return np.stack([ruts, wet, shade], -1) * edge[..., None], np.stack([-dx, -dy, np.ones_like(dx)], -1) / long[..., None]


def grunge(size=1024):
    """시설용 얼룩. 주파수로 걸러 만들어 사방이 이어 붙는다. 값은 순위로 펴서 0~1에 고르게 퍼진다."""
    rng = np.random.default_rng(SEED + 5)
    v, u = np.meshgrid(np.fft.fftfreq(size, 1 / size), np.fft.rfftfreq(size, 1 / size), indexing="ij")

    def cloud(wide, tall, rough):
        """그림 한 장에 가로 wide개, 세로 tall개쯤의 무늬. rough가 클수록 부드럽다."""
        made = np.fft.irfft2(np.fft.rfft2(rng.normal(size=(size, size))) / (1 + np.hypot(u / wide, v / tall)) ** rough, (size, size))
        flat = np.empty(size * size)
        flat[made.ravel().argsort()] = np.linspace(0, 1, size * size)
        return flat.reshape(size, size)

    streaks = smooth(.62, .97, cloud(60, 1.6, 3.2)) * smooth(.25, .75, cloud(4, 3, 3))
    return np.stack([cloud(5, 5, 2.1), streaks, smooth(.55, .92, cloud(6, 6, 2.4))], -1)


def clutter(z, lines, plan):
    """기지 둘레의 인공적인 직선을 가리는 풀, 자갈, 파편과 급경사의 절벽. 길과 시설 안쪽에는 놓지 않는다."""
    rng = np.random.default_rng(SEED + 4)
    boxes = np.array([f[2:] for f in fob_layout.footprints(plan)], float)
    tracks = [curve(t, 1) for t in fob_layout.SPEC["tracks"]]
    lanes = np.vstack(tracks)
    outer = {name: np.vstack([line[::1]]) for name, line in lines.items()}
    ways = np.vstack([np.column_stack([line, np.full(len(line), ROADS[n]["width"] / 2)]) for n, line in outer.items()])

    def free(q, lane=1.5, inside=.05):
        """길 위도 시설 안도 방벽 속도 아닌 점만"""
        keep = np.ones(len(q), bool)
        for k in range(0, len(q), 2000):
            part = q[k:k + 2000]
            d = np.hypot(part[:, None, 0] - lanes[None, :, 0], part[:, None, 1] - lanes[None, :, 1]).min(1) > lane
            d &= (np.hypot(part[:, None, 0] - ways[None, :, 0], part[:, None, 1] - ways[None, :, 1]) - ways[None, :, 2]).min(1) > lane - 1.7
            c, s = np.cos(np.radians(boxes[:, 4])), np.sin(np.radians(boxes[:, 4]))
            u, v = part[:, None, 0] - boxes[None, :, 0], part[:, None, 1] - boxes[None, :, 1]
            d &= ~((abs(c * u + s * v) < boxes[:, 2] + inside) & (abs(c * v - s * u) < boxes[:, 3] + inside)).any(1)
            keep[k:k + 2000] = d
        keep &= np.hypot(q[:, 0] - HELIPAD[0], q[:, 1] - HELIPAD[1]) > 16
        return q[keep & (abs(wall_gap(*q.T)) > .42)]

    def clumps(centers, size, count):
        """중심마다 평균 count개를 size m 안팎으로 모아 심는다."""
        many = np.repeat(centers, rng.poisson(count, len(centers)), 0)
        return free(many + rng.normal(0, size, many.shape))

    def beside(line, near, far, step):
        """선의 양옆 near~far m, 평균 step m마다"""
        along = np.r_[0, np.cumsum(np.hypot(*np.diff(line, axis=0).T))]
        t = rng.uniform(0, along[-1], int(2 * along[-1] / step))
        x, y = (np.interp(t, along, line[:, k]) for k in (0, 1))
        ahead = np.column_stack([np.interp(t + .5, along, line[:, k]) - np.interp(t - .5, along, line[:, k]) for k in (0, 1)])
        ahead /= np.maximum(np.hypot(*ahead.T), 1e-6)[:, None]
        off = rng.choice((-1, 1), len(t)) * (near + (far - near) * rng.random(len(t)) ** 1.6)
        return np.column_stack([x - ahead[:, 1] * off, y + ahead[:, 0] * off])

    wall = np.vstack([OUTLINE, OUTLINE[:1]])
    foot = beside(wall, .45, 1.5, .55)
    sides = []
    for x, y, a, b, yaw in boxes:  # 시설 밑동
        ring = np.array([(-a, -b), (a, -b), (a, b), (-a, b), (-a, -b)])
        c, s = np.cos(np.radians(yaw)), np.sin(np.radians(yaw))
        q = beside(ring, .08, .4, 1.3)
        sides.append(np.column_stack([x + c * q[:, 0] - s * q[:, 1], y + s * q[:, 0] + c * q[:, 1]]))
    sides = np.vstack(sides)
    verge = np.vstack([beside(t, 1.9, 4.5, 1.3) for t in tracks])
    road = np.vstack([beside(line[(abs(line) < 480).all(1)], ROADS[n]["width"] / 2 - .2, ROADS[n]["width"] / 2 + 3.5, .55) for n, line in outer.items()])
    apron = rng.uniform(OUTLINE.min(0) - 34, OUTLINE.max(0) + 34, (9000, 2))
    yard, apron = apron[wall_gap(*apron.T) < -1], apron[wall_gap(*apron.T) > 0]
    cap = rng.uniform(OUTLINE.min(0), OUTLINE.max(0), (9000, 2))
    cap = cap[mound(*cap.T) > .3]  # 흙언덕은 풀로 덮는다
    some = lambda q, share: q[rng.random(len(q)) < share]
    spots = {
        "grass": (np.vstack([clumps(foot, .3, 11), clumps(sides, .16, 2.5), clumps(some(verge, .7), .4, 5), clumps(road, .5, 9), clumps(some(apron, .7), .6, 8), clumps(some(yard, .45), .5, 4), clumps(cap, .5, 7)]), .7, 1.9),
        "fern": (np.vstack([clumps(some(foot, .2), .3, 1.4), clumps(some(road, .3), .5, 1.5), clumps(some(apron, .2), .6, 1.7), clumps(some(cap, .15), .5, 1.5)]), .5, 1.1),
        "gravel": (np.vstack([free(some(foot, .16)), free(some(verge, .22)), free(some(road, .1)), free(some(apron, .05)), free(some(yard, .04))]), .35, .95),
        "stone": (np.vstack([clumps(foot, .4, 3), clumps(verge, .6, 4), clumps(road, .6, 5), clumps(some(apron, .5), .7, 3), clumps(some(yard, .5), .6, 2), clumps(sides, .2, .4)]), .05, .4),
        "twig": (np.vstack([clumps(some(foot, .4), .5, 1.5), clumps(some(road, .5), .6, 2), clumps(some(apron, .4), .8, 2.5)]), 1, 3.2),
        "rubble": (np.vstack([clumps(some(foot, .3), .3, 3), clumps(some(sides, .12), .2, 1.5)]), .5, 1.7),
        "slab": (free(some(beside(wall, 1.3, 2, 1.5), .05), 3, .6), .8, 1.1),
    }
    made = {}
    for kind, (q, small, large) in spots.items():
        size = small + (large - small) * rng.random(len(q)) ** 2  # 작은 것이 많다
        made[kind] = np.column_stack([q, sample(z, q), np.zeros(len(q)), rng.uniform(0, 360, len(q)), size])

    # 절벽: 급경사에서 서로 떨어진 자리를 골라, 앞면(+y)이 내리막을 보게 세우고 비탈 쪽으로 눕힌다
    dy, dx = np.gradient(sum(np.roll(z, (i, j), (0, 1)) for i in (-6, 0, 6) for j in (-6, 0, 6)) / 9)
    slope = np.degrees(np.arctan(np.hypot(dx, dy)))
    row, col = np.nonzero(slope[20:-20, 20:-20] > 34)
    order = rng.permutation(len(row))[:60000]
    taken, cliffs = [], {k: [] for k in ("GraniteCliff", "SharpCliff", "NordicCliff", "NordicMassif")}
    grid = {}
    for k in order:
        i, j = row[k] + 20, col[k] + 20
        x, y = j - CORE, i - CORE
        if flat_gap(x, y) < 60 or np.hypot(ways[:, 0] - x, ways[:, 1] - y).min() < 28:
            continue
        kind = rng.choice(list(cliffs), p=(.56, .24, .15, .05))
        size = rng.uniform(.9, 2.2) * (.6 if kind == "NordicMassif" else 1)
        reach = {"GraniteCliff": 17, "SharpCliff": 12, "NordicCliff": 10, "NordicMassif": 24}[kind] * size
        cell = int(x // 90), int(y // 90)
        near = [q for a in (-1, 0, 1) for b in (-1, 0, 1) for q in grid.get((cell[0] + a, cell[1] + b), ())]
        if any(np.hypot(q[0] - x, q[1] - y) < .5 * (q[2] + reach) for q in near):
            continue
        grid.setdefault(cell, []).append((x, y, reach))
        lean = -slope[i, j] * .25  # 비탈보다 훨씬 서 있어야 앞면이 땅 밖으로 나온다
        sink = {"GraniteCliff": 3.5, "SharpCliff": 2.5, "NordicCliff": 3, "NordicMassif": 9}[kind] * size
        yaw = np.degrees(np.arctan2(dx[i, j], -dy[i, j])) + rng.uniform(-14, 14)
        cliffs[kind].append((x, y, z[i, j] - sink, lean, yaw, size))
    # 바깥은 가문비만 둔다. 고른 뒤에 빼야 안쪽 절벽의 자리가 그대로다
    made.update({kind: [q for q in v if np.hypot(q[0], q[1]) < KEEP] for kind, v in cliffs.items()})
    assert all(len(v) for v in made.values()), {k: len(v) for k, v in made.items()}
    return {k: np.asarray(v).round(3).tolist() for k, v in made.items()}


def check_layout(plan):
    """길을 막거나 서로 겹친 큰 물건을 찾는다."""
    solid = [f for f in fob_layout.footprints(plan) if min(f[4:6]) >= .5 or f[1].startswith("bags")]
    lanes = np.vstack([curve(t, 1) for t in fob_layout.SPEC["tracks"]])
    wrong = []

    def corners(f):
        _, _, x, y, a, b, yaw = f
        c, d = np.cos(np.radians(yaw)), np.sin(np.radians(yaw))
        return np.array([(x + c * u * a - d * v * b, y + d * u * a + c * v * b) for u, v in ((-1, -1), (1, -1), (1, 1), (-1, 1))]), np.array([(c, d), (-d, c)])

    for i, f in enumerate(solid):
        _, name, x, y, a, b, yaw = f
        c, d = np.cos(np.radians(yaw)), np.sin(np.radians(yaw))
        u, v = lanes[:, 0] - x, lanes[:, 1] - y
        if np.hypot(np.maximum(abs(c * u + d * v) - a, 0), np.maximum(abs(c * v - d * u) - b, 0)).min() < 1.7:
            wrong.append(f"{name} blocks a track")
        for g in solid[:i]:
            if min(g[4:6]) < .5 and min(a, b) < .5 or f[1].split("_")[0] == g[1].split("_")[0]:
                continue
            (p, m), (q, n) = corners(f), corners(g)
            if all(min((p @ k).max(), (q @ k).max()) - max((p @ k).min(), (q @ k).min()) > .15 for k in np.vstack([m, n])):
                wrong.append(f"{name} overlaps {g[1]}")
        if f[0] != "Gate" and -.5 < wall_gap(*corners(f)[0].T).max() < 6:
            wrong.append(f"{name} cuts the wall")
    return wrong


def export_grid(z):
    """10m 간격의 땅 높이. 센서 배치 계산이 읽는다."""
    step, edge = 10, 1500
    axis = np.arange(-edge, edge + 1, step)
    at = (axis + HALF).astype(int)
    grid = z[np.ix_(at, at)].round(2)
    # 10m 칸 사이를 선형으로 이은 값이 실제 땅과 얼마나 다른지 함께 적는다. 시야 계산의 여유로 쓴다
    q = np.random.default_rng(0).uniform(-edge, edge - 1, (200000, 2))
    (i, j), (u, v) = ((q + edge) // step).astype(int).T, ((q + edge) % step / step).T
    guess = (grid[j, i] * (1 - u) + grid[j, i + 1] * u) * (1 - v) + (grid[j + 1, i] * (1 - u) + grid[j + 1, i + 1] * u) * v
    off = np.percentile(abs(guess - sample(z, q)), [50, 95, 99, 100]).round(2).tolist()
    head = {"map": "/Game/FOB/Maps/L_MountainFOB", "unit": "m", "axes": "x east, y south, z up (Unreal location / 100)", "origin": "center of the base, ground z = 0",
            "step_m": step, "x_min": -edge, "y_min": -edge, "columns": len(axis), "rows": len(axis),
            "index": "ground_z[row][column] is the ground at x = x_min + column * step_m, y = y_min + row * step_m",
            "z_min": float(grid.min()), "z_max": float(grid.max()),
            "bilinear_error_m": dict(zip(("p50", "p95", "p99", "max"), off)), "note": "bare ground only, without trees, cliffs and buildings"}
    rows = ",\n".join(json.dumps(row) for row in grid.tolist())
    GRID.write_text(json.dumps(head, indent=1)[:-2] + ',\n "ground_z": [\n' + rows + "\n]}\n", encoding="utf-8")
    print("grid", head["rows"], "x", head["columns"], "bilinear error p50/p95/p99/max", off)


def main():
    lines = {name: curve(road["points"]) for name, road in ROADS.items()}
    far_lines = {name: curve(road["points"]) for name, road in FAR_ROADS.items()}
    wide, levels = terrain(lines)
    rim = int(HALF - CORE)
    core = wide[rim:-rim, rim:-rim]
    z, far_levels = outskirts(wide, far_lines, (levels["main"][-1], levels["north"][-1]))
    assert abs(z[rim:-rim, rim:-rim] - core).max() < 1e-6, "the outskirts changed the ground inside"
    low, high = float(z.min()), float(z.max())
    middle, scale = float(core.min() + core.max()) / 2, 100  # 높이 512m까지 담는다. 다른 배율이면 PCG가 경사를 잘못 읽는다(5.8.4: 법선에 Z 배율이 빠짐)
    pixels = np.round((z - middle) * 100 * 128 / scale + 32768)
    y, x = np.mgrid[-HALF:HALF + 1, -HALF:HALF + 1]
    inside = (flat_gap(x, y) == 0) & (mound(x, y) == 0)
    grades = {name: float(np.max(abs(np.diff(levels[name])) / np.hypot(*np.diff(line, axis=0).T))) for name, line in lines.items()}
    grades.update({name: float(np.max(abs(np.diff(far_levels[name])) / np.hypot(*np.diff(line, axis=0).T))) for name, line in far_lines.items()})
    assert 0 < pixels.min() and pixels.max() < 65535, "height map is clipped"
    assert abs(z[inside]).max() < .01, "the base is not flat"
    assert max(grades.values()) <= MAX_GRADE + .001, grades
    ridge = skyline(z)
    rise = [float(np.ptp(np.take(ridge, range(k, k + 60), mode="wrap"))) for k in range(0, 360, 30)]
    assert min(rise) > 5, f"the skyline is flat somewhere: {np.round(rise, 1)}"  # 화각 60도 안에 봉우리와 골짜기가 함께 보여야 한다
    assert skyline(z, reach=2200).min() > 1, "the edge of the land is visible from the base"
    # 능선이 눈높이보다 낮은 방향으로는 산 너머의 들판이 내다보인다. 마스트 높이 9m로 잰다
    seats = np.vstack([[(0, 0)], *(np.column_stack([r * np.cos(t), r * np.sin(t)]) for r in (200, 400, 650, 900) for t in [np.radians(np.arange(0, 360, 15))])])
    print(f"directions looking over the rim, from {len(seats)} spots within 900 m: {np.mean([skyline(z, *q, sample(z, q) + 9, 2200) <= 0 for q in seats]):.1%}")
    print("skyline", np.round(ridge[::30], 1), "relief per 60 deg", np.round(rise, 1))

    OUT.mkdir(parents=True, exist_ok=True)
    Image.fromarray(pixels.astype(np.uint16)).save(OUT / "HM_MountainFOB.png")
    rng = np.random.default_rng(SEED + 2)
    checks = np.vstack([[(0, 0), fob_layout.SPEC["towers"]["SensorTower_North"]["at"][:2], HELIPAD[:2]], np.round(rng.uniform(-950, 950, (24, 2))), np.round(rng.uniform(-1490, 1490, (40, 2)))])
    plan = {
        "size_m": SIZE - 1, "core_m": 2 * CORE, "keep_m": KEEP, "mask_m": 4 * CORE, "floor_m": FLOOR, "site_m": SITE, "z_scale": scale, "z_middle": middle,
        "helipad": HELIPAD,
        "roads": {n: {"width": ROADS[n]["width"], "points": np.column_stack([line, levels[n]])[::3].round(3).tolist()} for n, line in lines.items()},
        "far_roads": {n: {"width": WIDTH[n], "points": np.column_stack([line, far_levels[n]])[::3].round(3).tolist()} for n, line in far_lines.items()},
        "checks": np.column_stack([checks, sample(z, checks)]).round(3).tolist(),
    }
    wrong = check_layout(plan)
    assert not wrong, "\n".join(wrong)
    plan["detail_m"] = DETAIL

    def paint(name, picture, **settings):
        Image.fromarray(np.round(picture * 255).astype(np.uint8)).save(OUT / f"T_FOB_{name}.png", **settings)

    def paint_base():
        mask, bumps = base_ground(lines, plan)
        paint("BaseMask", mask, compress_level=1)
        paint("BaseMask_N", bumps / 2 + .5, compress_level=1)

    with ThreadPoolExecutor(4) as pool:  # 서로 무관한 그림들이라 동시에 만든다
        jobs = [pool.submit(lambda: paint("SiteMask", site_mask({**lines, **far_lines}), compress_level=1)), pool.submit(paint_base),
                pool.submit(lambda: paint("Grunge", grunge())), pool.submit(clutter, core, lines, plan)]
        points = [job.result() for job in jobs][-1]
    (OUT / "clutter.json").write_text(json.dumps(points), encoding="utf-8")
    (OUT / "outskirts.json").write_text(json.dumps(outer_trees(z, {**lines, **far_lines})), encoding="utf-8")
    export_grid((pixels - 32768) * scale / 12800 + middle)
    print("clutter", {k: len(v) for k, v in points.items()})
    (OUT / "plan.json").write_text(json.dumps(plan, indent=1), encoding="utf-8")
    site = z[int(HALF - SITE / 2):int(HALF + SITE / 2) + 1, int(HALF - SITE / 2):int(HALF + SITE / 2) + 1]
    slope = np.degrees(np.arctan(np.hypot(*np.gradient(z))))
    print(f"height {low:.1f}..{high:.1f} m, inside the site {site.min():.1f}..{site.max():.1f} m")
    print("slope percentiles 50/90/99:", np.percentile(slope, [50, 90, 99]).round(1), "road grades", {k: round(v, 3) for k, v in grades.items()})
    return z


if __name__ == "__main__":
    main()
