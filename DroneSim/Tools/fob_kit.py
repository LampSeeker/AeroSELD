"""FOB 맵에 쓸 군용 시설을 만든다: T-월, 철조망, 망루, 벙커, 막사, 위장막, 트럭, 레이더, 안테나 폴, 검문소.

실행: blender -b --factory-startup -P fob_kit.py -- [출력 폴더]   결과: 부품마다 glb 하나와 미리보기 kit.png
단위는 m, 바닥 가운데가 원점이다. 트럭 앞은 +x, 건물 입구와 레이더 앞은 -y. 재질 이름은 언리얼에서 실제 재질로 바꾼다.
"""
import math
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector

OUT = Path(sys.argv[sys.argv.index("--") + 1] if "--" in sys.argv else Path(__file__).parents[1] / "Saved" / "fob_kit")
COLORS = {"Concrete": (.33, .32, .29), "Olive": (.09, .105, .055), "Canvas": (.15, .155, .085), "CamoNet": (.11, .13, .06),
          "Wood": (.2, .14, .085), "Steel": (.17, .175, .18), "Rubber": (.018, .018, .018), "Glass": (.03, .045, .05),
          "Lamp": (1, .85, .6), "Burlap": (.3, .25, .16), "Dirt": (.12, .09, .06)}
RNG = np.random.default_rng(4)


class Part:
    """재질별로 도형을 쌓아 메시 하나로 만든다."""

    def __init__(self, name, bevel=0.012):
        self.name, self.bevel, self.points, self.faces, self.slots, self.names = name, bevel, [], [], [], []

    def add(self, points, faces, mat):
        if mat not in self.names:
            self.names.append(mat)
        base = len(self.points)
        self.points += [tuple(map(float, p)) for p in points]
        self.faces += [tuple(base + i for i in f) for f in faces]
        self.slots += [self.names.index(mat)] * len(faces)

    def box(self, size, at, mat, turn=(0, 0, 0), top=1.0):
        """top: 윗면의 크기 비율."""
        sx, sy, sz = (s / 2 for s in size)
        raw = [(x * sx * (top if z > 0 else 1), y * sy * (top if z > 0 else 1), z * sz) for z in (-1, 1) for y in (-1, 1) for x in (-1, 1)]
        spin = Matrix.Rotation(math.radians(turn[2]), 3, "Z") @ Matrix.Rotation(math.radians(turn[1]), 3, "Y") @ Matrix.Rotation(math.radians(turn[0]), 3, "X")
        self.add([spin @ Vector(p) + Vector(at) for p in raw],
                 [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)], mat)

    def prism(self, outline, low, high, mat, axis="x"):
        """outline을 axis 방향으로 low~high까지 밀어낸다. x축이면 (y, z), y축이면 (x, z), z축이면 (x, y)."""
        put = {"x": lambda a, b, t: (t, a, b), "y": lambda a, b, t: (a, t, b), "z": lambda a, b, t: (a, b, t)}[axis]
        n = len(outline)
        area = sum(outline[i][0] * outline[(i + 1) % n][1] - outline[(i + 1) % n][0] * outline[i][1] for i in range(n))
        if (area < 0) != (axis == "y"):
            outline = outline[::-1]
        points = [put(a, b, t) for t in (low, high) for a, b in outline]
        self.add(points, [tuple(range(n))[::-1], tuple(range(n, 2 * n))] + [(i, (i + 1) % n, n + (i + 1) % n, n + i) for i in range(n)], mat)

    def tube(self, path, r, mat, sides=10, r2=None):
        path = [Vector(p) for p in path]
        rings, side = [], None
        for i, p in enumerate(path):
            along = (path[min(i + 1, len(path) - 1)] - path[max(i - 1, 0)]).normalized()
            if side is None:
                side = along.cross(Vector((0, 0, 1)) if abs(along.z) < .9 else Vector((1, 0, 0)))
            side = (side - along * side.dot(along)).normalized()
            up, size = along.cross(side), r if r2 is None else r + (r2 - r) * i / (len(path) - 1)
            rings += [p + size * (math.cos(a) * side + math.sin(a) * up) for a in np.arange(sides) * 2 * math.pi / sides]
        n, m = sides, len(path)
        self.add(rings, [tuple(range(n))[::-1], tuple(range(n * (m - 1), n * m))]
                 + [(j * n + i, j * n + (i + 1) % n, (j + 1) * n + (i + 1) % n, (j + 1) * n + i) for j in range(m - 1) for i in range(n)], mat)

    def sheet(self, grid, mat):
        """grid: (행, 열, 3) 점들로 이어진 천."""
        h, w = grid.shape[:2]
        self.add(grid.reshape(-1, 3), [(r * w + c, r * w + c + 1, (r + 1) * w + c + 1, (r + 1) * w + c) for r in range(h - 1) for c in range(w - 1)], mat)

    def build(self):
        mesh = bpy.data.meshes.new(self.name)
        mesh.from_pydata(self.points, [], self.faces)
        for name in self.names:
            mat = bpy.data.materials.get(name)
            if not mat:
                mat = bpy.data.materials.new(name)
                mat.use_nodes = True
                shader = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
                shader.inputs["Base Color"].default_value = (*COLORS[name], 1)
                shader.inputs["Roughness"].default_value = .25 if name == "Glass" else .8
            mesh.materials.append(mat)
        mesh.polygons.foreach_set("material_index", self.slots)
        thing = bpy.data.objects.new(self.name, mesh)
        bpy.context.scene.collection.objects.link(thing)
        if self.bevel:
            mod = thing.modifiers.new("Bevel", "BEVEL")
            mod.width, mod.segments, mod.limit_method, mod.angle_limit = self.bevel, 2, "ANGLE", math.radians(40)
            bpy.context.view_layer.objects.active = thing
            bpy.ops.object.modifier_apply(modifier="Bevel")
        mesh = thing.data
        mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
        mesh.set_sharp_from_angle(angle=math.radians(35))
        # UV 1 = 1m. 면이 향한 쪽에서 그대로 비춰, 어느 부품이든 재질의 크기가 같다
        uv = mesh.uv_layers.new(name="UVMap").data
        for face in mesh.polygons:
            a, b = {0: (1, 2), 1: (0, 2), 2: (0, 1)}[max(range(3), key=lambda k: abs(face.normal[k]))]
            for i in face.loop_indices:
                p = mesh.vertices[mesh.loops[i].vertex_index].co
                uv[i].uv = p[a], p[b]
        return thing


def drape(size, step, pins, slack, rounds=1500):
    """기둥과 말뚝(pins: x, y, z)에 걸린 그물의 처진 모양."""
    nx, ny = round(size[0] / step) + 1, round(size[1] / step) + 1
    x, y = np.meshgrid(np.linspace(-size[0] / 2, size[0] / 2, nx), np.linspace(-size[1] / 2, size[1] / 2, ny))
    z = np.full(x.shape, np.mean([p[2] for p in pins]))
    held = [(round((p[1] + size[1] / 2) / step), round((p[0] + size[0] / 2) / step), p[2]) for p in pins]
    for _ in range(rounds):
        wide = np.pad(z, 1, "edge")
        z = (wide[:-2, 1:-1] + wide[2:, 1:-1] + wide[1:-1, :-2] + wide[1:-1, 2:]) / 4 - slack * step ** 2
        z = np.maximum(z, .03)
        for r, c, h in held:
            z[max(r - 1, 0):r + 2, max(c - 1, 0):c + 2] = h
    bump = RNG.standard_normal(z.shape)
    for _ in range(4):
        bump = (np.roll(bump, 1, 0) + np.roll(bump, -1, 0) + np.roll(bump, 1, 1) + np.roll(bump, -1, 1)) / 4
    return np.stack([x, y, np.maximum(z + .25 * bump * (z > .1), .02)], -1)


def t_wall():
    p = Part("SM_TWall", .02)
    side = [(-.6, 0), (.6, 0), (.6, .22), (.16, .5), (.1, 3), (-.1, 3), (-.16, .5), (-.6, .22)]
    p.prism(side, -.74, .74, "Concrete")
    for x in (-.4, .4):
        p.tube([(x, 0, 3), (x, 0, 3.07), (x + .05, 0, 3.12), (x + .1, 0, 3.07), (x + .1, 0, 3)], .012, "Steel", 6)
    return p


def razor_wire():
    """3m짜리 윤형 철조망. 이어 놓으면 계속된다."""
    p = Part("SM_RazorWire", 0)
    for lift, spin in ((0, 1), (0, -1)):
        t = np.linspace(0, 2 * math.pi * 9, 9 * 26 + 1)
        r = .36 + .015 * np.sin(5 * t)
        path = np.stack([-1.5 + 3 * t / t[-1], r * np.cos(t) * spin, .38 + lift + r * np.sin(t)], 1)
        p.tube(path, .0045, "Steel", 4)
        for i in range(1, len(path) - 1, 2):
            q, d = Vector(path[i]), (Vector(path[i + 1]) - Vector(path[i])).normalized()
            o = d.cross(Vector((1, 0, 0))).normalized()
            for s in (1, -1):
                tip = q + s * o * .032
                p.add([q - d * .012, q + d * .012, tip + d * .02, tip - d * .02], [(0, 1, 2, 3)], "Steel")
    for x in (-1.5, 0):
        p.tube([(x, 0, -.35), (x, 0, 0), (x, .3, .5)], .018, "Steel", 6)
        p.tube([(x, 0, 0), (x, -.3, .5)], .018, "Steel", 6)
    return p


def chain_fence():
    """3m 펜스 한 칸. 철망은 재질의 구멍으로 표현한다."""
    p = Part("SM_FencePanel", 0)
    for x in (-1.5, 1.5):
        p.tube([(x, 0, 0), (x, 0, 2.2)], .035, "Steel", 10)
    for z in (.12, 2.12):
        p.tube([(-1.5, 0, z), (1.5, 0, z)], .022, "Steel", 8)
    p.add([(-1.5, 0, .12), (1.5, 0, .12), (1.5, 0, 2.12), (-1.5, 0, 2.12)], [(0, 1, 2, 3)], "ChainLink")
    return p


def watchtower():
    p, deck = Part("SM_Watchtower"), 5.2
    foot, head = 1.9, 1.35
    for sx in (-1, 1):
        for sy in (-1, 1):
            p.box((.5, .5, .3), (sx * foot, sy * foot, .1), "Concrete")
            lean = [(sx * foot, sy * foot, .2), (sx * head, sy * head, deck)]
            p.tube(lean, .11, "Wood", 8)
            p.box((.14, .14, 2.5), (sx * head, sy * head, deck + 1.35), "Wood")
    at = lambda z: foot + (head - foot) * (z - .2) / (deck - .2)
    for a, b in ((.5, 2.7), (2.7, 4.9)):
        for s in (-1, 1):
            for d in (-1, 1):
                p.tube([(-d * at(a), s * at(a), a), (d * at(b), s * at(b), b)], .05, "Wood", 6)
                p.tube([(s * at(a), -d * at(a), a), (s * at(b), d * at(b), b)], .05, "Wood", 6)
            p.box((2 * at(b), .1, .14), (0, s * at(b), b), "Wood")
            p.box((.1, 2 * at(b), .14), (s * at(b), 0, b), "Wood")
    for i in range(17):
        p.box((.185, 3.3, .05), (-1.6 + .2 * i, 0, deck + .1), "Wood")
    for i in range(5):  # 난간 판자. 뒤쪽(+y)은 사다리 자리를 비운다
        z = deck + .28 + .2 * i
        p.box((3, .035, .185), (0, -1.45, z), "Wood", (0, RNG.uniform(-.4, .4), 0))
        p.box((.035, 2.95, .185), (-1.45, 0, z), "Wood")
        p.box((.035, 2.95, .185), (1.45, 0, z), "Wood")
        p.box((1.9, .035, .185), (-.5, 1.45, z), "Wood")
    peak = [(-2.05, -2.05, deck + 2.55), (2.05, -2.05, deck + 2.55), (2.05, 2.05, deck + 2.55), (-2.05, 2.05, deck + 2.55), (0, 0, deck + 3.5)]
    p.add(peak + [(x, y, z - .06) for x, y, z in peak], [(0, 1, 4), (1, 2, 4), (2, 3, 4), (3, 0, 4), (6, 5, 9), (7, 6, 9), (8, 7, 9), (5, 8, 9),
                                                      (0, 5, 6, 1), (1, 6, 7, 2), (2, 7, 8, 3), (3, 8, 5, 0)], "Canvas")
    for x in (.62, 1.12):
        p.tube([(x, 2.15, 0), (x, 1.62, deck + 1.1)], .035, "Wood", 8)
    for i in range(19):
        z = .3 + .29 * i
        p.tube([(.62, 2.15 - .53 * z / (deck + 1.1), z), (1.12, 2.15 - .53 * z / (deck + 1.1), z)], .022, "Wood", 6)
    p.box((.45, .3, .3), (0, -1.45, deck + 1.5), "Olive")
    p.tube([(0, -1.6, deck + 1.5), (0, -1.68, deck + 1.5)], .13, "Lamp", 16)
    return p


def bunker():
    """반지하 지휘 벙커. 지면 위로 2.6m만 나오고 벽은 안으로 기운다."""
    p, w, d, h = Part("SM_CommandBunker", .06), 7, 5, 2.6
    lean = .45
    corner = lambda k: [(-w + k, -d + k), (w - k, -d + k), (w - k, d - k), (-w + k, d - k)]
    cut, door = 1.7, 1.15  # 입구 홈의 깊이와 반폭
    a, b = [(-door, -d - .02), (-door, -d + cut), (door, -d + cut), (door, -d - .02)], [(-door, -d + lean - .02), (-door, -d + cut), (door, -d + cut), (door, -d + lean - .02)]
    low = [(-w, -d), *a, (w, -d), (w, d), (-w, d)]
    high = [(-w + lean, -d + lean), *b, (w - lean, -d + lean), (w - lean, d - lean), (-w + lean, d - lean)]
    n = len(low)
    p.add([(x, y, -.8) for x, y in low] + [(x, y, h) for x, y in high], [(i, (i + 1) % n, n + (i + 1) % n, n + i) for i in range(n)], "Concrete")
    p.box((2 * w - .5, 2 * d - .5, .45), (0, 0, h + .2), "Concrete", top=.96)      # 지붕 슬래브 (입구 위 처마가 된다)
    for s in (-1, 1):
        p.box((2 * w - 1.4, .3, .5), (0, s * (d - .75), h + .65), "Concrete")
        p.box((.3, 2 * d - 1.5, .5), (s * (w - .75), 0, h + .65), "Concrete")
        p.box((.45, 2.6, 1.9), (s * (door + .25), -d - 1, .5), "Concrete", top=.9)  # 입구 옆 날개벽
        p.box((.3, .14, .2), (s * .85, -d + cut - .08, 1.75), "Lamp")
        for x in (3.1, 5.0):  # 총안: 튀어나온 틀과 어두운 틈
            p.box((1.5, .4, .7), (s * x, -d + .2, 1.45), "Concrete", (-9, 0, 0))
            p.box((1.15, .1, .2), (s * x, -d - .02, 1.45), "Rubber", (-9, 0, 0))
    p.box((1.3, .12, 2.1), (0, -d + cut - .05, 1), "Olive")
    p.box((2.2, .1, 2.5), (0, -d + cut + .02, 1.2), "Rubber")
    for z in (.45, 1.55):
        p.box((1.1, .06, .07), (0, -d + cut - .13, z), "Steel")
    p.box((1.6, 1.2, .9), (3.6, 1.5, h + .85), "Olive")
    for x in (-4, -2.8):
        p.tube([(x, 2.2, h + .3), (x, 2.2, h + 1.3), (x + .15, 2.2, h + 1.42), (x + .35, 2.2, h + 1.35)], .13, "Steel", 14)
    p.tube([(0, 0, h + .3), (0, 0, h + 5.2)], .06, "Steel", 10, .025)
    for z in (3.2, 4.1):
        p.tube([(-.7, 0, h + z), (.7, 0, h + z)], .018, "Steel", 6)
    return p


def tent():
    """10 x 6m 야전 막사. 골조 사이의 천은 살짝 처진다."""
    p, length, half, eave, ridge = Part("SM_FieldTent", 0), 10, 3, 1.9, 3.3
    y = np.linspace(-length / 2, length / 2, 61)
    dip = np.abs(np.sin(np.pi * (y + length / 2) / 2)) ** .7
    across = np.concatenate([np.linspace(-half - .06, -half, 7)[:-1], np.linspace(-half, half, 33), np.linspace(half, half + .06, 7)[1:]])
    grid = np.zeros((len(y), len(across), 3))
    for j, x in enumerate(across):
        if j < 6 or j >= len(across) - 6:
            k = (5 - j) / 6 if j < 6 else (j - len(across) + 6) / 6
            z = eave * (1 - (k + 1 / 6)) + .02
            ripple = .05 * np.sin(y * 5.1 + (3 if x > 0 else 0)) * (1 - z / eave)
            grid[:, j] = np.stack([x + np.sign(x) * (ripple + .03 * dip * -1), y, np.full(len(y), z)], 1)
        else:
            u = 1 - abs(x) / half
            grid[:, j] = np.stack([np.full(len(y), x), y, eave + (ridge - eave) * u - .1 * dip * np.sin(np.pi * min(u + .12, 1)) - .03 * dip], 1)
    p.sheet(grid, "Canvas")
    for s in (-1, 1):
        e, wide = s * (length / 2 - .01), half + .06
        p.add([(-wide, e, 0), (-.9, e, 0), (-.75, e, 2.2), (0, e, ridge - .01), (-half, e, eave)], [(0, 1, 2, 3, 4)], "Canvas")
        p.add([(wide, e, 0), (.9, e, 0), (.75, e, 2.2), (0, e, ridge - .01), (half, e, eave)], [(0, 1, 2, 3, 4)], "Canvas")
        p.add([(-.75, e, 2.2), (.75, e, 2.2), (0, e, ridge - .01)], [(0, 1, 2)], "Canvas")
        for q in (-1, 1):  # 말아 올린 출입문
            p.tube([(q * .92, e + s * .05, .05), (q * .8, e + s * .08, 1.2), (q * .74, e + s * .05, 2.2)], .1, "Canvas", 10)
    for v in np.linspace(-length / 2, length / 2, 6):
        for s in (-1, 1):
            p.tube([(s * half, v, eave), (s * (half + 1.3), v, .02)], .01, "Burlap", 5)
            p.tube([(s * (half + 1.3), v, -.1), (s * (half + 1.36), v, .16)], .018, "Steel", 6)
            p.tube([(s * (half - .06), v * .985, 0), (s * (half - .06), v * .985, eave - .05), (0, v * .985, ridge - .1)], .03, "Steel", 8)
    p.box((2 * half - .1, length - .1, .06), (0, 0, .0), "Wood")
    for v in (-2.5, .5, 3):  # 문으로 보이는 침상과 상자
        for s in (-1, 1):
            p.box((.8, 1.9, .08), (s * 2.1, v, .5), "Canvas")
            p.box((.7, 1.8, .4), (s * 2.1, v, .24), "Olive")
    return p


def camo_net(name, size, tall):
    p, (a, b) = Part(name, 0), (size[0] / 2, size[1] / 2)
    poles = [(x * a * .58, y * b * .55, tall * RNG.uniform(.9, 1.05)) for x in (-1, 0, 1) for y in (-1, 1)] + [(0, 0, tall * 1.18)]
    pegs = [(x * a, y * b, .5 + .5 * (abs(x) < 1 and abs(y) < 1)) for x in (-1, -.5, 0, .5, 1) for y in (-1, 1)] + [(x * a, 0, .6) for x in (-1, 1)]
    p.sheet(drape(size, .2, poles + pegs, .05), "CamoNet")
    for x, y, z in poles:
        p.tube([(x, y, 0), (x, y, z)], .035, "Steel", 8)
        p.tube([(x, y, z - .02), (x, y, z + .03)], .16, "Olive", 12)
    for x, y, z in pegs:
        p.tube([(x, y, z), (x * 1.1, y * 1.1, 0)], .008, "Burlap", 5)
    return p


def wheel(p, x, y, r=.53, wide=.3):
    s = 1 if y > 0 else -1
    turn = np.arange(33) * 2 * math.pi / 32
    ring = [(r * .58, -.5), (r * .93, -.5), (r, -.34), (r, .34), (r * .93, .5), (r * .58, .5)]
    points = [(x + q * math.cos(t), y + k * wide, r + q * math.sin(t)) for t in turn[:-1] for q, k in ring]
    m, n = len(ring), 32
    p.add(points, [(i * m + j, i * m + j + 1, (i + 1) % n * m + j + 1, (i + 1) % n * m + j) for i in range(n) for j in range(m - 1)], "Rubber")
    for i in range(24):  # 굵은 트레드
        t = i * 2 * math.pi / 24
        for k in (-1, 1):
            u = t + (0 if k > 0 else math.pi / 24)
            p.box((.055, wide * .46, .05), (x + (r + .008) * math.cos(u), y + k * wide * .24, r + (r + .008) * math.sin(u)), "Rubber", (0, 90 - math.degrees(u), 0))
    p.tube([(x, y - wide * .34, r), (x, y + s * wide * .22, r)], r * .6, "Olive", 24)
    p.tube([(x, y, r), (x, y + s * wide * .5, r)], r * .24, "Olive", 16)
    for i in range(8):
        a = i * math.pi / 4
        q = (x + r * .4 * math.cos(a), r + r * .4 * math.sin(a))
        p.tube([(q[0], y, q[1]), (q[0], y + s * wide * .29, q[1])], .022, "Steel", 6)


def truck():
    """6x6 화물 트럭. 길이 약 7m."""
    p = Part("SM_CargoTruck", .014)
    for s in (-1, 1):
        p.box((6.5, .09, .22), (-.1, s * .42, .86), "Olive")
        for x in (2.35, -1.35, -2.65):
            wheel(p, x, s * 1.0)
            p.box((1.0, .07, .08), (x, s * .48, .68), "Steel")
        for x in (-1.35, -2.65):
            wheel(p, x, s * .66)
        arch = [(2.35 + .74 * math.cos(t), .53 + .66 * math.sin(t)) for t in np.linspace(math.radians(8), math.radians(172), 13)]
        inner = [(2.35 + .69 * math.cos(t), .53 + .61 * math.sin(t)) for t in np.linspace(math.radians(172), math.radians(8), 13)]
        p.prism(arch + inner, *sorted((s * .78, s * 1.22)), "Olive", "y")
        p.box((.95, .4, .06), (1.2, s * 1.0, .72), "Steel")                       # 발판
        p.box((.8, .42, .42), (.35, s * .92, .72), "Olive")                       # 연료통, 공구함
        p.tube([(3.12, s * .72, 1.14), (3.22, s * .72, 1.14)], .13, "Olive", 18)
        p.tube([(3.2, s * .72, 1.14), (3.235, s * .72, 1.14)], .11, "Lamp", 18)
        p.box((.05, .12, .08), (3.19, s * .95, 1.1), "Lamp")
        p.box((.86, .05, .78), (1.08, s * .985, 1.42), "Olive")                   # 문
        p.box((.14, .035, .035), (.8, s * 1.02, 1.55), "Steel")
        p.box((.72, .03, .46), (1.08, s * .97, 2.05), "Glass")
        p.tube([(1.55, s * .98, 1.75), (1.68, s * 1.28, 1.85), (1.68, s * 1.28, 2.2)], .013, "Steel", 6)
        p.box((.03, .17, .27), (1.68, s * 1.28, 2.05), "Olive")
        p.tube([(-3.42, s * .8, .98), (-3.45, s * .8, .98)], .06, "Lamp", 12)
    p.prism([(1.62, .98), (3.12, .98), (3.12, 1.5), (2.95, 1.6), (1.62, 1.72)], -.6, .6, "Olive", "y")  # 보닛
    for i in range(9):
        p.box((.05, .045, .5), (3.14, -.44 + .11 * i, 1.24), "Olive")
    p.box((.03, 1.0, .5), (3.125, 0, 1.24), "Rubber")
    for i in range(5):
        for s in (-1, 1):
            p.box((.16, .02, .035), (2.0 + .2 * i, s * .605, 1.38), "Rubber")
    p.box((.14, 2.3, .24), (3.42, 0, .84), "Olive")
    for s in (-1, 1):
        p.box((.3, .09, .16), (3.25, s * .42, .86), "Olive")
        p.tube([(3.5, s * .55, .9), (3.56, s * .55, .95), (3.56, s * .55, .82), (3.5, s * .55, .8)], .02, "Steel", 6)
    p.prism([(.52, .98), (1.66, .98), (1.66, 1.75), (1.52, 2.36), (.52, 2.36)], -.96, .96, "Olive", "y")  # 운전실
    p.box((.03, 1.7, .5), (1.62, 0, 2.03), "Glass", (0, -13, 0))
    p.box((.05, .05, .56), (1.63, 0, 2.03), "Olive", (0, -13, 0))
    p.box((1.25, 2.02, .07), (1.05, 0, 2.39), "Canvas")
    p.tube([(.5, 1.0, 1.0), (.42, 1.08, 1.1), (.42, 1.08, 2.75), (.36, 1.08, 2.85)], .055, "Steel", 12)
    bed, front, back = 1.18, .3, -3.4
    p.box((front - back, 2.4, .12), ((front + back) / 2, 0, bed), "Olive")
    for s in (-1, 1):  # 적재함 옆판
        for i in range(4):
            p.box((front - back, .045, .16), ((front + back) / 2, s * 1.18, bed + .2 + .21 * i), "Wood")
        for x in np.linspace(back + .1, front - .1, 6):
            p.box((.08, .05, .95), (x, s * 1.225, bed + .45), "Olive")
    p.box((.05, 2.4, .62), (back, 0, bed + .35), "Olive")
    p.box((.05, 2.4, .9), (front, 0, bed + .45), "Olive")
    # 천막: 활대 사이가 살짝 꺼진다
    x = np.linspace(back - .03, front + .03, 41)
    dip = np.abs(np.sin(np.pi * (x - x[0]) / (x[-1] - x[0]) * 5)) ** .8
    bow = [(-1.24, bed + .72), (-1.23, bed + 1.2), (-1.17, bed + 1.55), (-1.0, bed + 1.78), (-.6, bed + 1.9), (0, bed + 1.95)]
    bow = bow + [(-a, b) for a, b in bow[-2::-1]]
    fine = np.linspace(0, 1, 41)
    knots = np.linspace(0, 1, len(bow))
    yy, zz = (np.interp(fine, knots, [q[k] for q in bow]) for k in (0, 1))
    grid = np.stack([np.repeat(x[:, None], 41, 1), yy * (1 - .025 * dip[:, None]), bed + (zz - bed) * (1 - .025 * dip[:, None])], -1)
    p.sheet(grid, "Canvas")
    p.add(np.stack([np.full(41, front + .02), yy, zz], 1), [tuple(range(41))], "Canvas")
    p.add(np.stack([np.full(41, back + .5), yy * .98, bed + (zz - bed) * .98], 1), [tuple(range(41))], "Rubber")  # 어두운 짐칸 안쪽
    return p


def radar():
    """굽은 직사각형 반사판 레이더. 반사판은 -y를 본다."""
    p = Part("SM_Radar", .01)
    p.box((1.5, 1.5, .5), (0, 0, .25), "Olive", top=.85)
    p.tube([(0, 0, .5), (0, 0, 1.1)], .42, "Olive", 24, .3)
    p.tube([(0, 0, 1.1), (0, 0, 1.3)], .55, "Steel", 28)
    p.box((1.1, .8, .7), (0, .25, 1.65), "Olive")
    for s in (-1, 1):
        p.box((.16, .5, 1.3), (s * .62, .1, 1.9), "Olive")
        p.tube([(s * .62, .15, 2.4), (s * .3, -.02, 2.4)], .1, "Steel", 14)
    wide, tall, centre = 4.6, 2.1, 2.75
    u, v = np.meshgrid(np.linspace(-1, 1, 47), np.linspace(-1, 1, 23))
    trim = 1 - .16 * np.abs(v) ** 4  # 모서리를 둥글린다
    x, z = u * wide / 2 * trim, v * tall / 2 * (1 - .12 * np.abs(u) ** 6)
    y = -.13 * x ** 2 - .16 * z ** 2 + .1
    for off in (0, .045):
        grid = np.stack([x, y + off, centre + z], -1)
        p.sheet(grid if off else grid[::-1], "Canvas" if not off else "Olive")
    rim = np.concatenate([np.stack([x[0], y[0], z[0]], 1), np.stack([x[:, -1], y[:, -1], z[:, -1]], 1)[1:], np.stack([x[-1], y[-1], z[-1]], 1)[::-1][1:],
                          np.stack([x[:, 0], y[:, 0], z[:, 0]], 1)[::-1][1:]])
    p.tube(rim + [0, .02, centre], .04, "Olive", 8)
    for k in range(3, 47, 8):
        p.tube(np.stack([x[:, k], y[:, k] + .07, centre + z[:, k]], 1), .025, "Olive", 6)
        p.tube([(x[4, k], y[4, k] + .07, centre + z[4, k]), (x[11, k] * .55, .42, centre), (x[18, k], y[18, k] + .07, centre + z[18, k])], .02, "Olive", 6)
    p.tube([(-1.6, .42, centre), (1.6, .42, centre)], .05, "Olive", 10)
    p.tube([(0, -.1, 1.75), (0, -1.3, 1.8), (0, -1.75, 2.25), (0, -1.8, 2.62)], .055, "Olive", 10)
    p.box((.5, .3, .3), (0, -1.75, 2.75), "Olive", (15, 0, 0))
    for s in (-1, 1):
        p.tube([(s * .2, -1.75, 2.75), (s * 1.3, -.14, 2.0)], .018, "Steel", 6)
    return p


def radar_base():
    """레이더를 올리는 8 x 8m 콘크리트 진지."""
    p, h = Part("SM_RadarBase", .05), 2.2
    p.box((9, 9, h + .6), (0, 0, h / 2 - .3), "Concrete", top=.89)
    p.box((8.3, 8.3, .2), (0, 0, h + .05), "Concrete")
    for s in (-1, 1):
        for x in (-2.8, 0, 2.8):
            p.box((.6, .5, h + .2), (x, s * 4.35, h / 2 - .1), "Concrete", top=.75)
            if not (s > 0 and x == 0):
                p.box((.5, .6, h + .2), (s * 4.35, x, h / 2 - .1), "Concrete", top=.75)
    for i in range(9):
        p.box((1.4, .34, .25 * (i + 1)), (-1.4, -7.2 + .32 * i, .125 * (i + 1)), "Concrete")
    rail = 4.0
    posts = [(-rail + 2 * i, s * rail) for i in range(5) for s in (-1, 1)] + [(s * rail, -rail + 2 * i) for i in range(1, 4) for s in (-1, 1)]
    for x, y in posts:
        p.tube([(x, y, h), (x, y, h + 1.1)], .03, "Steel", 8)
    for z in (h + .55, h + 1.1):
        for s in (-1, 1):
            p.tube([(s * rail, -rail, z), (s * rail, rail, z)], .025, "Steel", 8)
        p.tube([(-rail, rail, z), (rail, rail, z)], .025, "Steel", 8)
        p.tube([(-.6, -rail, z), (rail, -rail, z)], .025, "Steel", 8)
        p.tube([(-rail, -rail, z), (-2.2, -rail, z)], .025, "Steel", 8)
    return p


def sensor_pole():
    """모서리의 전술 안테나 폴. 음향 센서 접시 4개와 PTZ 카메라를 단다. 카메라 앞은 -y."""
    p, h = Part("SM_SensorPole", .008), 8.5
    p.box((1.8, 1.8, .3), (0, 0, .1), "Concrete")
    p.tube([(0, 0, .2), (0, 0, h)], .11, "Olive", 18, .08)
    p.tube([(0, 0, .25), (0, 0, .33)], .26, "Steel", 18)
    p.box((.75, .5, 1.15), (.5, .3, .82), "Olive")
    p.box((.55, .45, .7), (-.5, -.2, .6), "Olive")
    p.box((.36, .22, .5), (0, -.18, 5.6), "Olive")
    p.tube([(.5, .05, 1.2), (.2, 0, 1.7), (.13, .05, 3), (.12, .05, 6.6)], .022, "Rubber", 8)
    for a in range(4):
        c, s = math.cos(a * math.pi / 2 + math.pi / 4), math.sin(a * math.pi / 2 + math.pi / 4)
        p.tube([(0, 0, 7), (c * .6, s * .6, 7)], .035, "Olive", 8)
        p.tube([(c * .55, s * .55, 7), (c * .66, s * .66, 7), (c * .82, s * .82, 7)], .16, "Olive", 20, .27)
        p.tube([(c * .82, s * .82, 7), (c * .85, s * .85, 7)], .25, "Steel", 20)
    p.tube([(0, 0, h - .05), (0, 0, h + .22)], .13, "Steel", 16)
    p.box((.2, .24, .3), (0, 0, h + .36), "Olive")
    for s in (-1, 1):
        p.box((.26, .62, .28), (s * .26, -.04, h + .42), "Olive")
        p.tube([(s * .26, -.34, h + .42), (s * .26, -.42, h + .42)], .1, "Steel", 18)
        p.tube([(s * .26, -.41, h + .42), (s * .26, -.425, h + .42)], .085, "Glass", 18)
    p.tube([(0, .1, h + .5), (0, .1, h + 2)], .012, "Steel", 6)
    return p


def light_pole():
    p, h = Part("SM_LightPole", .008), 7
    p.box((.6, .6, .4), (0, 0, .1), "Concrete")
    p.tube([(0, 0, .2), (0, 0, h)], .08, "Steel", 14, .05)
    p.tube([(-.5, 0, h), (.5, 0, h)], .03, "Steel", 8)
    for s in (-1, 1):
        p.box((.42, .16, .3), (s * .42, -.08, h + .1), "Olive", (25, 0, 0))
        p.box((.36, .02, .24), (s * .42, -.165, h + .065), "Lamp", (25, 0, 0))
    return p


def checkpoint():
    """초소. 창은 -y."""
    p = Part("SM_GuardBooth", .012)
    p.box((2.4, 2.4, .2), (0, 0, .1), "Concrete")
    for s in (-1, 1):
        for q in (-1, 1):
            p.box((.1, .1, 2.4), (s * 1.0, q * 1.0, 1.4), "Olive")
        p.box((.06, 2, 1), (s * 1.0, 0, .7), "Olive")
        p.box((.03, 1.94, 1.14), (s * 1.0, 0, 1.75), "Glass")
    p.box((2, .06, 1), (0, -1, .7), "Olive")
    p.box((1.94, .03, 1.14), (0, -1, 1.75), "Glass")
    p.box((1.0, .06, 2.1), (-.45, 1, 1.25), "Olive")
    p.box((.9, .06, 2.4), (.55, 1, 1.4), "Olive")
    p.box((2, 2, .3), (0, 0, 2.45), "Olive")
    p.box((2.8, 2.8, .12), (0, -.1, 2.65), "Steel", (4, 0, 0))
    return p


def boom_gate():
    """폭 6m 도로용 차단기. 원점은 기둥, 막대는 +x."""
    p = Part("SM_BoomGate", .01)
    p.box((.5, .5, 1.1), (0, 0, .55), "Olive")
    for i in range(13):
        p.box((.5, .09, .13), (-.6 + .5 * i, -.32, 1.0), "Olive" if i % 2 else "Concrete")
    p.box((.4, .3, .5), (-.95, -.32, 1.0), "Steel")
    p.box((.1, .1, .95), (5.7, -.32, .45), "Steel")
    return p


def gate():
    """열린 채로 세워 두는 철문 한 짝(3 x 2.4m). 원점은 경첩, 문은 +x."""
    p = Part("SM_GateLeaf", .008)
    p.box((.2, .2, 2.9), (0, 0, 1.45), "Steel")
    for z in (.2, 1.3, 2.5):
        p.box((2.9, .07, .08), (1.55, 0, z), "Steel")
    for x in (.14, 1.55, 2.96):
        p.box((.08, .07, 2.38), (x, 0, 1.35), "Steel")
    p.box((2.8, .02, 1.1), (1.55, 0, .75), "Olive")
    p.add([(.14, 0, 1.3), (2.96, 0, 1.3), (2.96, 0, 2.5), (.14, 0, 2.5)], [(0, 1, 2, 3)], "ChainLink")
    return p


def hesco():
    """흙을 채운 1.1m 방호 상자."""
    p, s, h = Part("SM_Hesco", 0), .55, 1.2
    t = np.linspace(-1, 1, 13)
    for axis in (0, 1):
        for side in (-1, 1):
            u, v = np.meshgrid(t, np.linspace(0, 1, 13))
            bulge = .06 * (1 - u ** 4) * np.sin(np.pi * v)
            wall = [u * s, np.full(u.shape, side * s) + side * bulge]
            grid = np.stack([wall[axis], wall[1 - axis], v * h], -1)
            p.sheet(grid if side * (1 - 2 * axis) < 0 else grid[:, ::-1], "Burlap")
            for k in t[::2]:
                for line in ([(k * s, side * (s + .062 * (1 - k ** 4) * math.sin(math.pi * q) + .008), q * h) for q in np.linspace(0, 1, 9)],
                             [(q * s, side * (s + .062 * (1 - q ** 4) * math.sin(math.pi * (k + 1) / 2) + .008), (k + 1) / 2 * h) for q in t]):
                    p.tube(line if axis == 0 else [(b, a, c) for a, b, c in line], .004, "Steel", 4)
    u, v = np.meshgrid(t, t)
    p.sheet(np.stack([u * s, v * s, h - .06 + .05 * RNG.random(u.shape)], -1), "Dirt")
    return p


COLORS["ChainLink"] = (.3, .31, .32)
KIT = [t_wall, razor_wire, chain_fence, watchtower, bunker, tent, lambda: camo_net("SM_CamoNet_L", (12, 9), 3.2),
       lambda: camo_net("SM_CamoNet_S", (8, 6), 2.7), truck, radar, radar_base, sensor_pole, light_pole, checkpoint, boom_gate, gate, hesco]


def preview(things):
    """한 줄에 늘어놓고 미리보기 두 장을 찍는다."""
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.samples, scene.cycles.use_denoising = 32, True
    try:
        prefs = bpy.context.preferences.addons["cycles"].preferences
        prefs.compute_device_type = "OPTIX"
        prefs.get_devices()
        for d in prefs.devices:
            d.use = True
        scene.cycles.device = "GPU"
    except (KeyError, TypeError):
        pass
    x = y = row = 0
    for t in sorted(things, key=lambda t: -t.dimensions.y):
        if x + t.dimensions.x > 44:
            x, y, row = 0, y - row - 3, 0
        low = min(v.co.x for v in t.data.vertices), min(v.co.y for v in t.data.vertices)
        t.location = x - low[0], y - low[1] - t.dimensions.y, 0
        x, row = x + t.dimensions.x + 1.6, max(row, t.dimensions.y)
    bpy.ops.mesh.primitive_plane_add(size=300)
    floor = bpy.data.materials.new("Floor")
    floor.diffuse_color = (.2, .2, .2, 1)
    bpy.context.object.data.materials.append(floor)
    world = bpy.data.worlds.new("Sky")
    scene.world = world
    world.use_nodes = True
    next(n for n in world.node_tree.nodes if n.type == "BACKGROUND").inputs[0].default_value = (.55, .62, .7, 1)
    sun = bpy.data.objects.new("Sun", bpy.data.lights.new("Sun", "SUN"))
    sun.data.energy, sun.rotation_euler = 3, (math.radians(50), 0, math.radians(-35))
    scene.collection.objects.link(sun)
    camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
    scene.collection.objects.link(camera)
    scene.camera = camera
    scene.render.resolution_x, scene.render.resolution_y = 1800, 1100
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = 50
    aim = Vector((22, y / 2 - 3, 0))
    camera.location = aim + Vector((-12, -60, 45))
    camera.rotation_euler = (aim - camera.location).to_track_quat("-Z", "Y").to_euler()
    scene.render.filepath = str(OUT / "kit.png")
    bpy.ops.render.render(write_still=True)
    camera.data.type, camera.data.lens = "PERSP", 45
    scene.render.resolution_x, scene.render.resolution_y = 960, 620
    for t in things:
        if t.name in ("SM_CargoTruck", "SM_CommandBunker", "SM_FieldTent", "SM_Radar", "SM_Watchtower", "SM_SensorPole", "SM_CamoNet_L", "SM_GuardBooth"):
            for o in things:
                o.hide_render = o is not t
            size = max(t.dimensions)
            box = [t.matrix_world @ Vector(c) for c in t.bound_box]
            aim = sum(box, Vector()) / 8
            camera.location = aim + Vector((.75, -1.15, .38)) * size * 1.25
            camera.rotation_euler = (aim - camera.location).to_track_quat("-Z", "Y").to_euler()
            scene.render.filepath = str(OUT / f"{t.name}.png")
            bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    bpy.ops.wm.read_factory_settings(use_empty=True)
    OUT.mkdir(parents=True, exist_ok=True)
    made = [make().build() for make in KIT]
    for t in made:
        bpy.ops.object.select_all(action="DESELECT")
        t.select_set(True)
        bpy.ops.export_scene.gltf(filepath=str(OUT / f"{t.name}.glb"), use_selection=True, export_apply=True)
        print("KIT", t.name, [round(v, 2) for v in t.dimensions], len(t.data.polygons), [m.name for m in t.data.materials])
    bpy.context.view_layer.update()
    preview(made)
