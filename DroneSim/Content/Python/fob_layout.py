"""기지 배치표. 좌표는 모두 _orca_workspace/01_inventory/fob_layout_spec.json에서 읽는다. 그 파일은 Tools/fob_reference.py가 레퍼런스 조감도에서 잰다.

언리얼 없이도 읽힌다: fob_level.py는 이대로 놓고, Tools/fob_terrain.py는 같은 표로 바퀴 자국과 접지 음영을 그린다.
단위는 m, 원점은 기지 한가운데 지면, x 동쪽, y 남쪽. 부품의 앞은 +y, 트럭의 앞은 +x.
"""
import json
import math
import random
from pathlib import Path

SPEC = json.loads((Path(__file__).resolve().parents[3] / "_orca_workspace" / "01_inventory" / "fob_layout_spec.json").read_text(encoding="utf-8"))
OUTLINE = [q for i, f in enumerate(SPEC["fence"]) for q in f["points"][i > 0 and f["points"][0] == SPEC["fence"][i - 1]["points"][-1]:]]  # 방벽과 출입구를 잇는 다각형

ROOT = "/Game/FOB"
SHAPES = "/Engine/BasicShapes/"
CODEX = ROOT + "/Codex/"


def kit(name):
    return f"{ROOT}/Kit/{name}/{name}/StaticMeshes/{name}"


def scan(folder, group, mesh=None):
    return f"{ROOT}/Fab/{folder}/{group}/StaticMeshes/{mesh or group}"


CRATE = ROOT + "/Props/old_military_crate/old_military_crate_2k/StaticMeshes/old_military_crate_"
# 이름: 메시, 바닥에서 차지하는 크기의 절반(가로, 세로), 바닥에 닿는지
MESHES = {
    "bunker": (kit("SM_CommandBunker"), 7, 5, True), "radar_base": (kit("SM_RadarBase"), 4.6, 4.6, True), "radar": (kit("SM_Radar"), 0, 0, False),
    "tent": (kit("SM_FieldTent"), 3.1, 5.1, True), "truck": (kit("SM_CargoTruck"), 3.5, 1.3, True), "net": (kit("SM_CamoNet_L"), 0, 0, False),
    "net_small": (kit("SM_CamoNet_S"), 0, 0, False), "tower": (kit("SM_Watchtower"), 2.1, 2.1, True),
    # Codex가 블렌더로 만든 부품. 마스트는 당김줄이 마름모꼴이라, 45도 돌려 놓으면 벽과 나란한 2.3m 상자에 들어간다
    "mast": (CODEX + "SM_FOB_SensorMast", 2.3, 2.3, True), "ptz": (CODEX + "SM_FOB_PTZHead", 0, 0, False),
    "container": (CODEX + "SM_FOB_ISOContainer", 1.22, 3.03, True), "generator": (CODEX + "SM_FOB_Generator_FuelTank", 2, 1.95, True),
    "boom": (kit("SM_BoomGate"), .3, .3, True), "leaf": (kit("SM_GateLeaf"), .1, .1, True),
    "bags": (scan("sandbag_long", "military_trenches_barrier_sandbag_canvas_01_yd0laif_high"), 1.69, .18, True),
    "barrier": (scan("concrete_barrier", "old_concrete_barrier_vjcrfiy_high"), 1.6, .32, True),
    "barrel": (scan("metal_barrel", "rusty_metal_barrel_ui1maewga_high"), .3, .3, True),
    "jerrycan": (scan("jerrycan", "jerrycan_ucuwaddfa_high"), .16, .08, True),
    "trunk": (scan("military_trunk", "old_military_trunk_uh2ucdkfa_high"), .31, .21, True),
    "crate": (CRATE + "a", 0, 0, False), "lid": (CRATE + "lid_a", 0, 0, False), "cube": (SHAPES + "Cube", .5, .5, True), "cylinder": (SHAPES + "Cylinder", .5, .5, True),
}


def grow(points, by):
    """다각형의 꼭짓점을 바깥으로 by m 민다."""
    turn = math.copysign(1, sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:] + points[:1])))
    made = []
    for a, b, c in zip(points[-1:] + points, points, points[1:] + points[:1]):
        (ux, uy), (vx, vy) = ((turn * (q[1] - p[1]) / math.dist(p, q), turn * (p[0] - q[0]) / math.dist(p, q)) for p, q in ((a, b), (b, c)))
        reach = by / (1 + ux * vx + uy * vy)
        made.append((b[0] + reach * (ux + vx), b[1] + reach * (uy + vy)))
    return made


def within(x, y, points):
    """다각형 안인지"""
    odd = False
    for (ax, ay), (bx, by) in zip(points, points[1:] + points[:1]):
        odd ^= (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay)
    return odd


def props(p):
    """구역, 이름, MESHES의 이름, (x, y, 바닥 높이), 회전, 배율(수 또는 세 축), 바꿀 재질(없으면 None)."""
    rng = random.Random(7)
    made = []

    def put(zone, name, mesh, x, y, z=0, yaw=0, size=1, look=None):
        made.append((zone, f"{name}_{len(made)}", mesh, (x, y, z), yaw, tuple(size) if isinstance(size, list) else size, look))

    def row(zone, mesh, points, step, tiers, z, rise=.36):
        """꺾인 선을 따라 쌓은 줄. 단마다 돌려 같은 무늬가 겹치지 않게 한다."""
        for (ax, ay), (bx, by) in zip(points, points[1:]):
            count = max(1, round(math.dist((ax, ay), (bx, by)) / step))
            yaw = math.degrees(math.atan2(by - ay, bx - ax))
            for j in range(count):
                t = (j + .5) / count
                for k in range(tiers):
                    put(zone, mesh, mesh, ax + t * (bx - ax), ay + t * (by - ay), z + rise * k, yaw + 180 * ((j + k) % 2) + rng.uniform(-1.5, 1.5))

    def stack(x, y, yaw):
        """상자, 트렁크, 드럼통, 제리캔 한 무더기. 약 2.6 x 1.8m."""
        c, s = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
        at = lambda a, b: (x + c * a - s * b, y + s * a + c * b)
        for b in (-.45, .1):
            for k in range(rng.choice((1, 2, 3))):
                for a in (-.35, .5):  # 상자 메시는 기준점에서 -0.5m 비켜나 있다
                    put("Supplies", "Crate", "crate", *at(a, b), .3 * k, yaw, 1)
                    put("Supplies", "Lid", "lid", *at(a, b), .3 * k, yaw, 1)
        for i in range(rng.choice((1, 2, 3))):
            put("Supplies", "Barrel", "barrel", *at(1.05, -.6 + .62 * i), 0, rng.uniform(0, 360))
        for i in range(rng.choice((2, 3, 4))):
            put("Supplies", "Jerrycan", "jerrycan", *at(-.9 + .26 * i, .75), 0, yaw + 90 + rng.uniform(-8, 8))
        put("Supplies", "Trunk", "trunk", *at(.6, .85), 0, yaw + rng.uniform(-12, 12))

    for t in SPEC["objects"]:
        put(t["zone"], t["name"], t["mesh"], *t["at"], t["yaw"], t["size"], t["look"])
    for r in SPEC["rows"]:
        row(r["zone"], r["mesh"], r["points"], r["step"], r["tiers"], r["z"])
    for spot in SPEC["stacks"]:
        stack(*spot)
    x, y = p["helipad"][:2]
    put("Helipad", "Pad", "cylinder", x, y, -.35, 0, (30, 30, .45), "BrushedConcrete")
    return made


def footprints(p):
    """땅에 닿는 것마다 (구역, 이름, x, y, 가로 절반, 세로 절반, 회전)."""
    found = [("Towers", name, *t["at"][:2], *MESHES["mast"][1:3], t["yaw"]) for name, t in SPEC["towers"].items() if t["at"][2] < .2]
    for zone, name, mesh, (x, y, z), yaw, size, _ in props(p):
        _, a, b, grounded = MESHES[mesh]
        if grounded and z < .2 and zone != "Helipad":
            sx, sy = size[:2] if isinstance(size, tuple) else (size, size)
            found.append((zone, name, x, y, a * sx, b * sy, yaw))
    return found
