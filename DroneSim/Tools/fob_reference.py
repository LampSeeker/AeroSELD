"""레퍼런스 조감도에서 잰 픽셀을 m 좌표로 바꿔 배치 설계도를 만든다: python DroneSim/Tools/fob_reference.py [조감도.jpg]

결과: _orca_workspace/01_inventory/fob_layout_spec.json. 배치를 바꿀 때는 이 파일의 픽셀을 고치고 다시 실행한다.

1. 세 타워의 동심원(반지름 42m)과 기둥 기울기로 조감도의 카메라(화각, 기울기, 높이)를 역산한다
2. 물건마다 바닥에 닿는 픽셀을 그 카메라로 지면에 내려 좌표를 얻는다
3. 나침반에 맞춰 돌리고 기지 한가운데를 원점으로 옮긴다 (x 동쪽, y 남쪽, m)
"""
import json
import sys
from pathlib import Path

import numpy as np

SPEC = Path(__file__).resolve().parents[2] / "_orca_workspace" / "01_inventory" / "fob_layout_spec.json"
IMAGE, SIZE = "reference/조감도.jpg", (1344, 756)
DOME, HEAD = 42, 8.3  # 방위구 반지름, 타워 바닥에서 PTZ 머리(마스트 8m + 짐벌 축)까지
HEADING = 5  # 조감도의 위쪽이 가리키는 나침반 방위. 서, 북, 동 타워와 구역 이름이 모두 제 방향에 놓이는 값
MIDDLE = (-2, 179)  # 원점으로 삼을 곳. 카메라 바로 아래에서 오른쪽, 앞으로 m
# 이미지에서 따라 그린 동심원: 바깥 원, 가운데 원
RINGS = {
    "West": ([(201, 271), (301, 256), (401, 256), (500, 276), (600, 332), (624, 397), (607, 452), (538, 524), (448, 569), (301, 613), (201, 621), (100, 610), (0, 579)],
             [(59, 438), (100, 497), (201, 526), (301, 518), (401, 484), (459, 450), (487, 389), (448, 332), (358, 302), (262, 304), (179, 325), (86, 380)]),
    "North": ([(361, 224), (400, 273), (448, 303), (500, 319), (600, 333), (699, 328), (771, 314), (872, 266), (897, 220), (872, 171), (487, 128), (423, 151), (387, 176), (573, 115), (717, 117), (785, 131)],
              [(447, 214), (484, 257), (530, 276), (600, 286), (656, 287), (724, 275), (778, 253), (805, 224), (799, 185), (753, 156), (627, 140), (538, 153), (484, 172)]),
    "East": ([(739, 345), (812, 300), (901, 262), (997, 251), (1102, 257), (1223, 280), (1304, 315), (1344, 335), (712, 399), (732, 464), (773, 520), (833, 568), (914, 615), (974, 633), (1075, 653)],
             [(851, 397), (860, 442), (901, 490), (957, 522), (1022, 542), (1102, 553), (1155, 551), (1211, 538), (1276, 502), (1306, 450), (1292, 397), (1243, 349), (1143, 313), (1062, 300), (981, 306), (901, 333)])}
POLES = {"West": ((290, 490), (265, 345)), "North": ((626, 295), (625, 170)), "East": ((1066, 508), (1088, 371))}  # 기둥 밑, 기둥 머리


def flat(cam, px, drop):
    """픽셀이 카메라보다 drop m 낮은 수평면에 닿는 곳(카메라 바로 아래 기준 오른쪽, 앞)"""
    f, p, r = cam
    u, v = (np.asarray(px, float) - np.array(SIZE) / 2).T
    u, v = np.cos(r) * u - np.sin(r) * v, np.sin(r) * u + np.cos(r) * v
    return (np.stack([u, f * np.cos(p) - v * np.sin(p)]) * drop / (f * np.sin(p) + v * np.cos(p))).T


def pixel(cam, right, ahead, drop):
    """flat의 반대"""
    f, p, r = cam
    deep = ahead * np.cos(p) + drop * np.sin(p)
    u, v = f * right / deep, f * (drop * np.cos(p) - ahead * np.sin(p)) / deep
    return np.stack([np.cos(r) * u + np.sin(r) * v + SIZE[0] / 2, np.cos(r) * v - np.sin(r) * u + SIZE[1] / 2], -1)


def calibrate():
    """화각, 기울기, 좌우 기울기와 타워마다 (원이 놓인 높이, 중심, 가운데 원 비율)를 최소제곱으로 맞춘다."""
    def errors(q):
        cam, out = (q[0] * 1000, q[1], q[2]), []
        for (outer, middle), (drop, right, ahead, share) in zip(RINGS.values(), q[3:].reshape(3, 4)):
            for points, radius in ((outer, DOME), (middle, DOME * share)):
                gap = np.hypot(*(flat(cam, points, 100 * drop) - (100 * right, 100 * ahead)).T) - radius
                out += list(gap * .7 * cam[0] / 100 / np.hypot(ahead, drop))  # 대략 픽셀로
        down = np.array([np.sin(q[2]), np.cos(q[2])]) * cam[0] / np.tan(q[1]) + np.array(SIZE) / 2  # 기둥은 모두 이 점(바로 아래)을 향한다
        for foot, head in POLES.values():
            a, b = np.subtract(head, foot), down - foot
            out.append(2 * (a[0] * b[1] - a[1] * b[0]) / np.hypot(*b))
        return np.array(out)

    q, damp = np.array([1.43, .53, 0, .9, -.45, 1.3, .6, .9, 0, 2, .65, .9, .5, 1.4, .6]), .01
    for _ in range(300):
        now = errors(q)
        slope = np.stack([(errors(q + step) - now) / 1e-6 for step in np.eye(len(q)) * 1e-6], 1)
        square = slope.T @ slope
        step = np.linalg.solve(square + damp * np.diag(np.diag(square) + 1e-9), -slope.T @ now)
        better = (errors(q + step) ** 2).sum() < (now ** 2).sum()
        q, damp = (q + step, max(damp * .4, 1e-9)) if better else (q, damp * 4)
    off = np.sqrt((errors(q) ** 2).mean())
    assert off < 5, f"camera fit is off by {off:.1f} px"
    return (q[0] * 1000, q[1], q[2]), float(off)


CAM, FIT = calibrate()
HIGH = 112  # 카메라 높이. 서쪽, 동쪽 기둥 밑이 원의 중심 아래에 오는 높이(114.6, 109.2)의 평균


def world(q):
    """카메라 기준 (오른쪽, 앞) → 지도 (동쪽, 남쪽)"""
    right, ahead = (np.asarray(q, float) - MIDDLE).T
    c, s = np.cos(np.radians(HEADING)), np.sin(np.radians(HEADING))
    return np.stack([right * c + ahead * s, right * s - ahead * c], -1)


def project(x, y, z=0):
    """지도 좌표 → 조감도 픽셀"""
    c, s = np.cos(np.radians(HEADING)), np.sin(np.radians(HEADING))
    return pixel(CAM, x * c + y * s + MIDDLE[0], x * s - y * c + MIDDLE[1], HIGH - z)


def at(px, z=0):
    return world(flat(CAM, px, HIGH - z))


# 흙언덕: 가운데 픽셀, 반지름(좌우, 앞뒤), 높이. 지하 벙커 입구가 앞쪽에 박힌다
MOUND = {"at": at((640, 303)), "radii": (21, 15), "height": 5.5}
PORTAL = at((695, 336))
TURN = HEADING + 6.6  # 입구가 향하는 방향의 회전(조감도의 상인방 기울기)


def local(origin, yaw, x, y):
    c, s = np.cos(np.radians(yaw)), np.sin(np.radians(yaw))
    return origin[0] + c * x - s * y, origin[1] + s * x + c * y


def mound(x, y):
    """언덕의 높이(m). 입구 통로 자리는 파낸다. fob_terrain.py가 지형에 더한다."""
    cx, cy = MOUND["at"]
    u, v = local((0, 0), -HEADING, x - cx, y - cy)
    t = np.clip((1.02 - np.hypot(u / MOUND["radii"][0], v / MOUND["radii"][1])) / .62, 0, 1)
    u, v = local((0, 0), -TURN, x - PORTAL[0], y - PORTAL[1])
    return MOUND["height"] * t * t * (3 - 2 * t) * np.where((abs(u) < 3) & (v > -6.5), 0, 1)


def facing(a, b, z=0):
    """a에서 b를 보는 방향의 yaw (메시의 +x가 향한다)"""
    dx, dy = at(b, z) - at(a, z)
    return float(np.degrees(np.arctan2(dy, dx)))


def layout():
    things, rows, stacks = [], [], []

    def put(zone, name, mesh, px, yaw=0, size=1, z=0, look=None, move=(0, 0), why=None):
        x, y = at(px, z) + move
        things.append({"zone": zone, "name": name, "mesh": mesh, "at": [x, y, z], "yaw": yaw, "size": size, "look": look, "px": px, **({"why": why} if why else {})})

    def bags(zone, *points, tiers=3, mesh="bags", step=3.3, z=0):
        rows.append({"zone": zone, "mesh": mesh, "step": step, "tiers": tiers, "z": z, "points": [at(q, z).tolist() for q in points]})

    def stack(*spots, yaw=0):
        stacks.extend([*at(q).tolist(), yaw] for q in spots)

    # 외곽: 조감도에서 콘크리트인 곳과 철망인 곳을 나눈다
    west, corner_w, n1, n2, n3, ngl = (389, 504), (244, 420), (566, 248), (674, 243), (769, 286), (806, 292)
    ngr, n4, ne, corner_e, se, s, s1, east = (860, 302), (896, 306), (989, 333), (1076, 417), (918, 623), (676, 649), (501, 554), (453, 538)
    fence = [{"kind": kind, "points": [at(q).tolist() for q in line]} for kind, line in (
        ("concrete", (west, corner_w)), ("mesh", (corner_w, n1, n2, n3)), ("concrete", (n3, ngl)),
        ("concrete", (ngr, n4)), ("mesh", (n4, ne, corner_e, se, s, s1)), ("concrete", (s1, east)))]
    gates = {}
    for name, a, b in (("southwest", west, east), ("north", ngl, ngr)):
        a, b = at(a), at(b)
        side = np.array([a[1] - b[1], b[0] - a[0]]) / np.hypot(*(b - a))
        middle = (a + b) / 2
        side *= np.sign(side @ middle)  # 기지 바깥쪽
        gates[name] = {"at": middle.tolist(), "out": side.tolist(), "half": float(np.hypot(*(b - a)) / 2)}

    # 남서쪽: 정문 차단기, 문짝, 길가 방호벽
    x, y = gates["southwest"]["at"]
    wide = facing(west, east)
    for k, end in enumerate((west, east)):
        put("Gate", f"Boom_{k}", "boom", end, wide + 180 * k, move=[(m - e) * .1 for m, e in zip((x, y), at(end))])
        put("Gate", f"Leaf_{k}", "leaf", end, wide + 180 * k + (70 if k == 0 else -70))
    put("Gate", "Barrier_0", "barrier", (358, 503), facing((340, 500), (378, 503)))
    put("Gate", "Barrier_1", "barrier", (459, 560), facing((443, 550), (475, 566)))

    # 서쪽: 망루, 모래주머니, 뒤쪽 대형 막사
    put("West", "Watchtower_W", "tower", (401, 466), wide)
    bags("West", (419, 486), (462, 462), (432, 436), tiers=4)
    put("West", "Tent_W", "tent", (352, 414), facing((315, 418), (362, 439)) - 90, (1.15, 1.2, 1.25))
    stack((400, 402), yaw=30)

    # 북서쪽: 모래주머니 마당이 딸린 콘크리트 벙커와 위장막
    front = facing((498, 395), (570, 361))
    put("NorthWest", "Bunker_NW", "bunker", (498, 366), front)
    bags("NorthWest", (500, 391), (547, 414), (613, 379), (580, 353), tiers=4)
    put("NorthWest", "Net_NW", "net", (428, 358), front, (.9, 1, 1.35))
    stack((463, 396), yaw=front)
    stack((566, 387), yaw=20)

    # 북쪽 가운데: 언덕 앞 지하 벙커 입구, 언덕 위 소형 장비
    def portal(name, dx, dy, size, z=0, yaw=0, look="BrushedConcrete"):
        things.append({"zone": "North", "name": f"Portal_{name}", "mesh": "cube", "at": [*local(PORTAL, TURN, dx, dy), z], "yaw": TURN + yaw, "size": size, "look": look, "px": None})

    for side in (-1, 1):
        portal(f"Side_{side}", side * 3.2, -3.4, (.9, 6.8, 4.3))
        portal(f"Wing_{side}", side * 5.1, -.5, (3.6, .7, 2.9), yaw=side * 38)
    portal("Roof", 0, -3.6, (7.6, 6.6, .8), 3.8)
    portal("Lintel", 0, .05, (8.2, .9, 1.1), 3.75)
    portal("Door", 0, -6.2, (5.6, .3, 3.8), look="OlivePaintedSteel")
    things[-2]["px"] = (695, 290)
    top = MOUND["height"]
    put("North", "Shelter_N", "tent", (672, 268), TURN + 80, (.55, .6, .6), top - .15)
    put("North", "Generator_N", "generator", (640, 281), TURN, z=top - .1, move=(-1.2, -4.8), why="마스트 당김줄(반지름 3.3m)을 피해 언덕 뒤쪽으로 4.9m 옮김")
    bags("North", (622, 327), (650, 352), (667, 355), (680, 345), tiers=3)

    # 북동쪽: 위장막을 씌운 막사 2동, 뾰족한 위장막, 차량 위장막, 망루
    for name, px, a, b in (("A", (892, 341), (840, 330), (945, 350)), ("B", (830, 365), (782, 365), (880, 375))):
        yaw = facing(a, b)
        put("NorthEast", f"Tent_NE_{name}", "tent", px, yaw + 90)
        put("NorthEast", f"Net_NE_{name}", "net", px, yaw, (1, 1.15, 1.12))
    put("NorthEast", "Net_NE_Peak", "net_small", (792, 413), facing((745, 390), (838, 400)), (1.15, 1.15, 1.2))
    stack((776, 425), (800, 419), yaw=15)
    yaw = facing((856, 395), (975, 450))
    put("NorthEast", "Net_NE_Vehicle", "net", (929, 417), yaw, (1.25, 1.25, 1.45))
    put("NorthEast", "Truck_NE", "truck", (905, 412), yaw + 90)
    stack((958, 440), yaw=yaw)
    put("East", "Watchtower_E", "tower", (1013, 369), facing((989, 333), (1076, 417)), move=(-1.6, .3), why="조감도 자리는 울타리에 걸려 안쪽으로 1.6m 옮김")
    stack((976, 474), yaw=40)

    # 남동쪽: 콘크리트 단상 위 레이더, 위장막 차고
    yaw = facing((761, 538), (872, 581))
    put("SouthEast", "RadarPlatform", "radar_base", (841, 535), yaw + 180, (1.4, 1.4, 1.6))
    deck = 2.35 * 1.6
    things.append({"zone": "SouthEast", "name": "Radar", "mesh": "radar", "at": [*at((841, 535)), deck], "yaw": facing((841, 500), (800, 560)) - 90, "size": 1.6, "look": None, "px": (845, 500)})
    c = at((841, 535))
    ring = [local(c, yaw, u * 5.7, v * 5.7) for u, v in ((-.5, -1), (-1, -1), (-1, 1), (1, 1), (1, -1), (.5, -1))]
    rows.append({"zone": "SouthEast", "mesh": "bags", "step": 3.3, "tiers": 3, "z": deck, "points": [[float(v) for v in q] for q in ring]})
    yaw = facing((551, 528), (636, 570))
    put("SouthEast", "Net_Garage", "net", (622, 533), yaw, (1.1, 1.15, 1.45))
    put("SouthEast", "Truck_S0", "truck", (590, 533), yaw + 90)
    put("SouthEast", "Truck_S1", "truck", (640, 536), yaw + 90)
    stack((672, 579), yaw=yaw)
    stack((728, 587), (742, 586), yaw=5)
    bags("SouthWest", (523, 502), (591, 464), tiers=4)

    # 한가운데: 모래주머니 안의 전술 차량과 적재함
    bags("Center", (700, 402), (672, 409), (652, 435), (668, 452), (697, 463), tiers=4)
    put("Center", "Truck_Center", "truck", (707, 438), facing((690, 425), (735, 455)))
    put("Center", "Container_Center", "container", (721, 409), facing((700, 400), (740, 418)) - 90)

    # Y자 길: 정문에서 가운데로, 거기서 북문과 남동쪽으로 갈라진다. 서쪽 망루 앞으로 도는 곁길 하나
    out = np.array(gates["southwest"]["at"]) + 4 * np.array(gates["southwest"]["out"])
    north = np.array(gates["north"]["at"]) + 4 * np.array(gates["north"]["out"])
    way = lambda *points: [at(q).tolist() for q in points]
    tracks = [[out.tolist(), *way((421, 521), (500, 470), (570, 437), (628, 405), (680, 372), (745, 337)), way((833, 297))[0], north.tolist()],
              way((570, 437), (630, 455), (690, 487), (722, 520), (738, 562)),
              way((500, 470), (497, 440), (470, 425), (440, 420)), way((680, 372), (692, 355), (695, 337))]

    # 센서 타워: 조감도에서는 서쪽, 동쪽 타워가 울타리 밖 5~7m에 있지만, 지시대로 방벽 안쪽 2.9m에 세운다. 당김줄이 벽에 닿지 않는 거리다
    towers = {}
    for name, px, wall in (("West", (290, 490), (corner_w, west)), ("North", (626, 283), None), ("East", (1066, 508), (se, corner_e))):
        z, why = 0, None
        if wall:
            a, b = (at(q) for q in wall)
            along = (b - a) / np.hypot(*(b - a))
            inward = np.array([-along[1], along[0]])
            inward *= np.sign(inward @ -a)
            seen = at(px)
            spot = a + along * ((seen - a) @ along) + 2.9 * inward
            why = f"조감도 자리에서 방벽 안쪽으로 {np.hypot(*(spot - seen)):.1f}m 옮김"
        else:
            spot = at(px, top)
            z = float(mound(*spot))
        towers[f"SensorTower_{name}"] = {"at": [*spot, z], "head": [*spot, z + HEAD], "dome_center": [*spot, 0], "dome_radius": DOME, "yaw": facing(*wall) if wall else TURN, "px": px, **({"why": why} if why else {})}
    # 드론은 북동쪽 울타리 밖 숲 가장자리 상공. 자취는 숲 쪽에서 날아온 길
    drones = {}
    for name, px, z, trail in (("TargetDrone_01", (931, 107), 30, ((60, -40, 16), (35, -17, 9), (14, -5, 3))), ("TargetDrone_02", (991, 161), 28, ((85, -25, 14), (50, -12, 7), (22, -5, 2)))):
        spot = np.array([*at(px, z), z])
        drones[name] = {"at": spot.tolist(), "trail": [(spot + step).tolist() for step in trail] + [spot.tolist()], "px": px}

    return {"fence": fence, "gates": gates, "mound": {"at": MOUND["at"], "radii": MOUND["radii"], "height": MOUND["height"]}, "tracks": tracks,
            "clearings": [[*at((425, 665)), 24], [*at((905, 235)), 9], [*at((960, 712)), 17], [*at((400, 810)), 24], [*at((640, 830)), 24], [*at((880, 800)), 22]],  # 울타리 밖에서 나무를 비우는 곳: 정문 앞 갈림길, 북문 밖, 남동쪽 울타리 앞, 카메라 앞을 가리는 세 곳
            "towers": towers, "drones": drones, "objects": things, "rows": rows, "stacks": stacks}


def main():
    made = layout()
    camera = world((0, 0))
    spec = {"about": "DroneSim/Tools/fob_reference.py가 만든다. 손으로 고치지 않는다. 단위 m, x 동쪽, y 남쪽, z 위, yaw는 언리얼 방향(+x에서 +y로). px는 조감도에서 바닥에 닿는 픽셀",
            "reference": {"image": IMAGE, "size": SIZE, "scale": f"세 방위구의 반지름을 {DOME}m로 두고 역산", "fit_error_px": FIT, "roll_deg": np.degrees(CAM[2])},
            "camera": {"at": [*camera, HIGH], "pitch": -np.degrees(CAM[1]), "yaw": HEADING - 90, "fov": 2 * np.degrees(np.arctan(SIZE[0] / 2 / CAM[0]))}, **made}
    clean = lambda v: {k: clean(q) for k, q in v.items()} if isinstance(v, dict) else [clean(q) for q in v] if isinstance(v, (list, tuple, np.ndarray)) else round(float(v), 2) if isinstance(v, (float, np.floating)) else v
    spec = clean(spec)
    far = {}
    for t in [*spec["objects"], *({"name": k, "at": v["at"], "px": v["px"]} for k, v in [*spec["towers"].items(), *spec["drones"].items()])]:
        if t["px"]:
            gap = np.hypot(*(project(*t["at"]) - t["px"]))
            if gap > 12:
                far[t["name"]] = round(float(gap))
    SPEC.write_text(json.dumps(spec, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"camera fit {FIT:.1f} px, fov {spec['camera']['fov']}, pitch {spec['camera']['pitch']}, at {spec['camera']['at']}")
    print("objects", len(spec["objects"]), "rows", len(spec["rows"]), "stacks", len(spec["stacks"]), "| more than 12 px from the picture:", far)
    if sys.argv[1:]:
        from PIL import Image, ImageDraw
        sheet = Image.open(sys.argv[1]).convert("RGB")
        draw = ImageDraw.Draw(sheet)
        for line in [f["points"] for f in spec["fence"]] + spec["tracks"] + [r["points"] for r in spec["rows"] if not r["z"]]:
            draw.line([tuple(project(*q)) for q in line], fill=(255, 220, 0), width=2)
        for name, t in spec["towers"].items():
            ring = np.linspace(0, 2 * np.pi, 90)
            x, y, z = t["dome_center"]
            draw.line([tuple(project(x + DOME * np.cos(a), y + DOME * np.sin(a), z)) for a in ring], fill=(0, 255, 90), width=2)
        for t in spec["objects"]:
            draw.text(tuple(project(*t["at"])), t["name"], fill=(255, 80, 80), anchor="mm")
        sheet.save(SPEC.parents[2] / "DroneSim" / "Saved" / "fob" / "spec_on_reference.png")


if __name__ == "__main__":
    main()
