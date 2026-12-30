"""PCG 그래프 다섯 개를 만들고 L_MountainFOB에 놓는다.

PCG_FOB_Canopy       반경 1km 안의 가문비 숲. 기지와 도로는 비우고, 급경사에는 바위를 드러낸다
PCG_FOB_Outskirts    반경 1km 밖. 가문비만 안쪽의 25% 아래로 드문드문 심는다. 풀, 자갈, 바위는 심지 않는다
PCG_FOB_Undergrowth  1km 부지 안의 어린 가문비, 고사리, 바위
PCG_FOB_Perimeter    방벽. FOB_Wall 스플라인을 따라 세운 스캔 콘크리트 벽, FOB_Fence를 따라 세운 철망, 그 위의 철조망
PCG_FOB_Clutter      방벽, 시설, 길 가장자리의 풀과 자갈과 파편, 능선의 절벽. 자리는 Tools/fob_terrain.py가 정한다

가문비(Quixel Megaplants)는 스켈레탈 메시라 스킨 메시 스포너로 심는다. 줄기만 보이면 DefaultEngine.ini의 r.Nanite 두 줄을 확인한다.
"""
import json
import math
import random

import unreal

import fob_layout
import fob_level
import fob_megascans
import fob_textures
import render

FOLDER = f"{fob_textures.ROOT}/PCG"
SPRUCE = "/Game/Megaplant_Library/Tree_Norway_Spruce/Tree_Norway_Spruce_01/Tree_Norway_Spruce_01_"  # A 29m, B 23m, C 18m, D 8m
NEEDLES = "/Game/Megaplant_Library/Tree_Norway_Spruce/Materials/MI_Norway_Spruce_Foliage_01"
SCAN = fob_textures.ROOT + "/Fab/boulder_{0}/mossy_forest_boulder_{1}_high/StaticMeshes/mossy_forest_boulder_{1}_high"
ROCKS = [SCAN.format(*b) for b in (("long", "wfgpefjaw"), ("low", "wfxsbfgaw"), ("round", "wfstchwaw"), ("tall", "wjwtbb3"))]
PANEL = 151  # 세운 벽 한 장의 폭(cm)
STONES = ["Quarry_" + i for i in ("xb5gbjo", "xbkgdbu", "xbsgdgh", "xbshdih", "xbshfee")]
CRAGS = STONES[:2] + ["Quarry_" + i for i in ("xcghcfe", "xcdeajb", "xckjagi")]
# fob_terrain.py가 정한 점의 종류: 심을 Megascans, 땅에 묻는 깊이(cm)
CLUTTER = {
    "grass": (["WildGrass", "TundraGrass", "ThatchingGrass", "GrassClumps"], 1), "fern": (["LadyFern", "BrackenFern"], 2),
    "gravel": (["Quarry_" + i for i in ("xbtgah3", "xbteejw", "xbtefbk", "xckjajs", "xbkndhe", "xbrgfar")], 3), "stone": (STONES, 2),
    "twig": (["TreeDebris", "Twigs", "PineCones"], 0), "rubble": (["ConcreteRubble", "BrokenSlab"], 0),
    "slab": (["BrokenBarrier", "ConcreteBarrier", "BrokenWall"], 4),
    **{name: ([name], 0) for name in ("GraniteCliff", "SharpCliff", "NordicCliff", "NordicMassif")},
}


def scans(*names):
    """Megascans 메시 경로. 납작해서 안 보이는 조각(잎 부스러기)은 뺀다."""
    return [p for name in names for p in fob_megascans.meshes(name) if not p.endswith(("ThatchingGrass_VarE", "ThatchingGrass_VarG"))]
CLEAR, ROAD = 200, 750  # 스플라인 둘레로 비우는 거리(cm)
CLIFF = .84  # 이보다 급하면(약 33도) 바위를 드러낸다
FULL, FAR_SHARE = 250, .55  # 기지에서 이 거리(m) 안쪽은 숲을 그대로 두고, 바깥은 이 비율만 심는다
SEEN = {"grass": 150, "fern": 150, "gravel": 80, "twig": 80, "rubble": 200, "stone": 150}  # 이보다 멀면(m) 몇 픽셀뿐이라 그리지 않는다. 없으면 끝까지 그린다
STEEPEST = .7  # 나무가 서는 가장 급한 땅(법선의 z, 약 46도)


def needles():
    """가문비 잎 재질. 원본은 두고 인스턴스를 하나 더 만들어, 짙은 흑녹색으로 낮추고 반사를 줄인다."""
    made, new = fob_textures.instance("MI_FOB_SpruceNeedles", unreal.load_asset(NEEDLES))
    if new:
        lib = fob_textures.lib
        for key, tint in (("BaseColor Tint", (.25, .36, .27)), ("BaseColor Noise Tint", (.26, .4, .3)), ("Translucency Tint", (.03, .05, .03))):
            lib.set_material_instance_vector_parameter_value(made, key, unreal.LinearColor(*tint, 1))
        lib.set_material_instance_static_switch_parameter_value(made, "mask out Branches", False)  # 켜 두면 잔가지가 물들지 않아 허옇게 드러난다
        # 멀리 있는 잎의 밝은 반점은 바늘잎의 반사광이다. 거칠게 해서 없앤다
        for key, value in (("Roughness Min", .75), ("Specular", .15), ("Specular Max", .2), ("Specular Min", .05)):
            lib.set_material_instance_scalar_parameter_value(made, key, value)
        lib.update_material_instance(made)
        render.assets.save_loaded_asset(made)
    return made


class Graph:
    """PCG 그래프 하나를 노드로 짠다. 이미 있으면 비우고 다시 짠다."""

    def __init__(self, name):
        path = f"{FOLDER}/{name}"
        self.graph = unreal.load_asset(path) if render.assets.does_asset_exist(path) else \
            fob_textures.create(name, unreal.PCGGraph, unreal.PCGGraphFactory(), FOLDER)
        for old in list(self.graph.get_editor_property("nodes")):
            self.graph.remove_node(old)
        self.column = 0

    def node(self, kind, *sources, pin="In", **settings):
        node, made = self.graph.add_node_of_type(getattr(unreal, f"PCG{kind}Settings"))
        for key, value in settings.items():
            made.set_editor_property(key, value)
        for source in sources:
            self.link(source, node, pin)
        self.column += 1
        node.set_node_position(self.column * 260, 0)
        return node

    def link(self, source, node, pin="In", out=0):
        outs = [str(p.get_editor_property("properties").get_editor_property("label")) for p in source.get_editor_property("output_pins")]
        ins = [str(p.get_editor_property("properties").get_editor_property("label")) for p in node.get_editor_property("input_pins")]
        if pin not in ins:
            raise RuntimeError(f"no pin {pin}, only {ins}")
        self.graph.add_edge(source, outs[out], node, pin)

    def splines(self, tag):
        pick = unreal.PCGActorSelectorSettings(actor_filter=unreal.PCGActorFilter.ALL_WORLD_ACTORS, select_multiple=True,
                                               actor_selection=unreal.PCGActorSelection.BY_TAG, actor_selection_tag=tag)
        return self.node("GetSpline", actor_selector=pick)

    def sample(self, source, **params):
        return self.node("SplineSampler", source, pin="Spline", sampler_params=unreal.PCGSplineSamplerParams(**params))

    def cleared(self):
        """기지, 착륙장, 도로를 덮는 점들. 높이 차이가 있어도 걸리도록 위아래로 길게 늘린다."""
        inside = self.sample(self.splines("FOB_Clear"), dimension=unreal.PCGSplineSamplingDimension.ON_INTERIOR, interior_sample_spacing=400)
        along = self.sample(self.splines("FOB_Road"), mode=unreal.PCGSplineSamplingMode.DISTANCE, distance_increment=300)
        grow = lambda source, r: self.node("BoundsModifier", source, mode=unreal.PCGBoundsModifierMode.SET, affect_steepness=True, steepness=1,
                                           bounds_min=unreal.Vector(-r, -r, -4000), bounds_max=unreal.Vector(r, r, 4000))
        return grow(inside, 200 + CLEAR), grow(along, ROAD)

    def scatter(self, land, cleared, seed, per_m2, slope, invert=False):
        """땅 위에 점을 뿌리고, 경사와 제외 구역으로 거른다."""
        points = self.node("SurfaceSampler", land, pin="Surface", points_per_squared_meter=per_m2, looseness=1, seed=seed)
        points = self.node("NormalToDensity", points)
        points = self.node("DensityFilter", points, lower_bound=slope, upper_bound=1, invert_filter=invert)
        points = self.node("Difference", points, pin="Source", density_function=unreal.PCGDifferenceDensityFunction.BINARY,
                           mode=unreal.PCGDifferenceMode.DISCRETE)
        for source in cleared:
            self.link(source, points, "Differences")
        return points

    def spread(self, points, seed, scale, radius, upright=True, sink=0, lean=0):
        """크기와 방향을 바꾸고, 서로 radius(배율 1일 때 cm)보다 가까운 점을 솎는다."""
        low, high = (unreal.Vector(*s) if isinstance(s, tuple) else unreal.Vector(s, s, s) for s in scale)
        points = self.node("TransformPoints", points, seed=seed, absolute_rotation=upright, rotation_min=unreal.Rotator(roll=-lean, pitch=-lean, yaw=0),
                           rotation_max=unreal.Rotator(roll=lean, pitch=lean, yaw=360), absolute_scale=True, uniform_scale=not isinstance(scale[0], tuple),
                           scale_min=low, scale_max=high, offset_min=unreal.Vector(0, 0, -sink), offset_max=unreal.Vector(0, 0, -sink))
        points = self.node("BoundsModifier", points, mode=unreal.PCGBoundsModifierMode.SET,
                           bounds_min=unreal.Vector(-radius, -radius, 0), bounds_max=unreal.Vector(radius, radius, 2 * radius))
        return self.node("SelfPruning", points, seed=seed)

    def fixed(self, spots, sink=0):
        """미리 정한 자리 [[x, y, z, roll, yaw, 배율], ...] (m, 도)"""
        rng, made = random.Random(len(spots)), []
        for x, y, z, roll, yaw, size in spots:
            point = unreal.PCGPoint()
            # 씨앗이 메시를 고른다. 모두 같으면 한 종류만 심긴다
            point.set_editor_properties({"density": 1, "seed": rng.randrange(1, 2 ** 31 - 1), "transform": unreal.Transform(
                unreal.Vector(100 * x, 100 * y, 100 * z - sink), unreal.Rotator(roll=roll, pitch=0, yaw=yaw), unreal.Vector(size, size, size))})
            made.append(point)
        return self.node("CreatePoints", points_to_create=made, coordinate_space=unreal.PCGCoordinateSpace.WORLD, cull_points_outside_volume=False)

    def thin(self, points, seed):
        """기지에서 먼 나무를 솎는다."""
        pick = self.node("RandomChoice", points, fixed_mode=False, ratio=FAR_SHARE, seed=seed)
        near, out = pick, 1
        for axis in "XY":
            target, limits = unreal.PCGAttributePropertyInputSelector(), []
            target.import_text(f"PCGBegin($Position.{axis})PCGEnd")
            for edge in (-100 * FULL, 100 * FULL):
                value = unreal.PCGMetadataTypesConstantStruct()
                value.set_editor_properties({"type": unreal.PCGMetadataTypes.DOUBLE, "double_value": edge})
                limits.append(unreal.PCGAttributeFilterThresholdSettings(use_constant_threshold=True, attribute_types=value))
            inside = self.node("AttributeFilteringRange", target_attribute=target, min_threshold=limits[0], max_threshold=limits[1])
            self.link(near, inside, out=out)
            near, out = inside, 0
        kept = self.node("Merge", pick)
        self.link(near, kept)
        return kept

    def spawn(self, points, meshes, look=None, solid=False, seen=0, shadow=True):
        """solid면 사람이 부딪힌다. 풀과 잔돌은 밟고 지나간다. seen(m)보다 멀면 그리지 않는다."""
        node = self.node("StaticMeshSpawner", points)
        made = node.get_settings()
        made.set_mesh_selector_type(unreal.PCGMeshSelectorWeighted)
        entries = []
        for path in meshes:
            mesh = unreal.load_asset(path)
            if mesh is None:
                raise RuntimeError(f"missing mesh {path}")
            kind = unreal.PCGSoftISMComponentDescriptor()
            kind.set_editor_property("static_mesh", mesh)
            kind.set_editor_properties({"instance_start_cull_distance": 80 * seen, "instance_end_cull_distance": 100 * seen, "cast_shadow": shadow})
            if solid:
                fob_level.hull(path)
                kind.set_editor_property("use_default_collision", True)
            if look:
                kind.set_editor_property("override_materials", [look])
            entry = unreal.PCGMeshSelectorWeightedEntry()
            entry.set_editor_properties({"descriptor": kind, "weight": 1})
            entries.append(entry)
        made.get_editor_property("mesh_selector_parameters").set_editor_property("mesh_entries", entries)
        return node

    def within(self, points, radius, out=0):
        """원점에서 radius m 안의 점만 남긴다. 솎기나 고르기보다 앞에 두면 안쪽에서 뽑히는 나무까지 달라지므로 심기 직전에 거른다."""
        sides, deep, half = 48, 600, 100 * (radius + 600) * math.tan(math.pi / 48) + 100
        ring = [(math.cos(a) * (radius + deep / 2 + 1), math.sin(a) * (radius + deep / 2 + 1), 0, 0, math.degrees(a), 1) for a in (2 * math.pi * k / sides for k in range(sides))]
        wall = self.node("BoundsModifier", self.fixed(ring), mode=unreal.PCGBoundsModifierMode.SET, affect_steepness=True, steepness=1,
                         bounds_min=unreal.Vector(-50 * deep, -half, -60000), bounds_max=unreal.Vector(50 * deep, half, 60000))
        kept = self.node("Difference", density_function=unreal.PCGDifferenceDensityFunction.BINARY, mode=unreal.PCGDifferenceMode.DISCRETE)
        self.link(points, kept, "Source", out)
        self.link(wall, kept, "Differences")
        return kept

    def plant(self, points, shares, seed, radius=None):
        """점을 비율대로 나눠 나무 종류마다 심는다. shares: {A~D: 비율}, 합은 1. radius(m)를 주면 그 밖에는 심지 않는다."""
        left, out = 1, 0
        for i, (letter, share) in enumerate(shares.items()):
            chosen = points
            if share < left - 1e-6:
                pick = self.node("RandomChoice", fixed_mode=False, ratio=share / left, seed=seed + i)
                self.link(points, pick, out=out)
                chosen, points, out, left = pick, pick, 1, left - share
                chosen_out = 0
            else:
                chosen_out = out
            # 스포너는 마지막에 더한 속성을 메시 경로로 읽는다
            value, target = unreal.PCGMetadataTypesConstantStruct(), unreal.PCGAttributePropertyOutputSelector()
            value.set_editor_properties({"type": unreal.PCGMetadataTypes.STRING, "string_value": f"{SPRUCE}{letter}.{(SPRUCE + letter).split('/')[-1]}"})
            target.import_text("PCGBegin(Mesh)PCGEnd")
            add = self.node("AddAttribute", attribute_types=value, output_target=target)
            if radius:
                chosen, chosen_out = self.within(chosen, radius, chosen_out), 0
            self.link(chosen, add, out=chosen_out)
            self.node("SkinnedMeshSpawner", add)

    def finish(self):
        self.graph.force_notification_for_editor()
        render.assets.save_loaded_asset(self.graph)
        return self.graph


def canopy(radius):
    g = Graph("PCG_FOB_Canopy")
    land, cleared = g.node("GetLandscape"), g.cleared()
    points = g.scatter(land, cleared, 11, .06, STEEPEST)
    g.plant(g.thin(g.spread(points, 12, (.5, 2), 200, sink=15, lean=4), 63), {"A": .12, "B": .26, "C": .34, "D": .28}, 13, radius)
    # 능선의 급경사: 각진 바위를 반쯤 묻어 절벽 사이를 잇는다
    cliffs = g.scatter(land, cleared, 41, .012, CLIFF, invert=True)
    g.spawn(g.within(g.spread(cliffs, 42, (1.5, 4), 60, upright=False, sink=70, lean=25), radius), scans(*CRAGS), solid=True)
    return g.finish()


def outskirts():
    g = Graph("PCG_FOB_Outskirts")
    g.plant(g.fixed(json.loads((fob_level.TERRAIN / "outskirts.json").read_text(encoding="utf-8")), 15), {"A": .2, "B": .4, "C": .4}, 73)
    return g.finish()


def undergrowth():
    g = Graph("PCG_FOB_Undergrowth")
    land, cleared = g.node("GetLandscape"), g.cleared()
    g.plant(g.thin(g.spread(g.scatter(land, cleared, 21, .02, STEEPEST), 22, (.2, 1), 250, sink=5, lean=6), 73), {"D": 1}, 23)
    rocks = g.scatter(land, cleared, 31, .006, STEEPEST)
    g.spawn(g.spread(rocks, 33, (.5, 2.6), 60, upright=False, sink=12, lean=15), ROCKS + scans(*STONES[:2]), solid=True)
    g.spawn(g.spread(g.scatter(land, cleared, 34, .06, STEEPEST), 35, (.6, 1.4), 60, sink=2, lean=8), scans("LadyFern", "BrackenFern", "WildGrass"), seen=SEEN["fern"])
    return g.finish()


def perimeter():
    g = Graph("PCG_FOB_Perimeter")
    points = g.sample(g.splines("FOB_Wall"), mode=unreal.PCGSplineSamplingMode.DISTANCE, distance_increment=PANEL)  # 스플라인 길이가 판 폭의 배수다
    one = unreal.Vector(1, 1, 1)
    # 스캔 벽을 세로로 세우면 끝의 굵은 기둥이 T-월의 발이 된다. 뒷면이 비어 있어 두 장을 맞댄다. 장마다 조금씩 기울고 어긋난다
    for turn, side in ((0, 1), (180, -1)):
        slab = g.node("TransformPoints", points, seed=50 + turn, absolute_scale=True, uniform_scale=False, scale_min=one, scale_max=one,
                      offset_min=unreal.Vector(side * 75.5 - 1, side * 17 - 3, 46), offset_max=unreal.Vector(side * 75.5 + 1, side * 17 + 3, 53),
                      rotation_min=unreal.Rotator(roll=0, pitch=89.5, yaw=turn - .8), rotation_max=unreal.Rotator(roll=0, pitch=90, yaw=turn + .8))
        g.spawn(slab, scans("FactoryWall"), look=fob_level.material("Wall"), solid=True)
    def along(tag, step, z, size, mesh, fit=False, **settings):
        spots = g.sample(g.splines(tag), mode=unreal.PCGSplineSamplingMode.DISTANCE, distance_increment=step, fit_to_curve=fit)
        size = unreal.Vector(*size)
        g.spawn(g.node("TransformPoints", spots, absolute_scale=True, uniform_scale=False, scale_min=size, scale_max=size,
                       offset_min=unreal.Vector(0, 0, z), offset_max=unreal.Vector(0, 0, z)), [mesh], **settings)

    wire = fob_layout.kit("SM_RazorWire")
    along("FOB_Wall", 300, 345, one.to_tuple(), wire, fit=True)
    # 철망: 콘크리트 턱 위에 세운다
    along("FOB_Fence", 306, 40, (1, 1, 1.25), fob_layout.kit("SM_FencePanel"), solid=True)
    along("FOB_Fence", 306, 15, (3.1, .35, .7), fob_layout.SHAPES + "Cube", look=fob_level.material("BrushedConcrete"))
    along("FOB_Fence", 306, 335, one.to_tuple(), wire)
    return g.finish()


def clutter():
    g = Graph("PCG_FOB_Clutter")
    for kind, spots in json.loads((fob_level.TERRAIN / "clutter.json").read_text(encoding="utf-8")).items():
        names, sink = CLUTTER[kind]
        g.spawn(g.fixed(spots, sink), scans(*names), solid=kind == "slab" or "Cliff" in kind or "Massif" in kind,
                seen=SEEN.get(kind, 0), shadow=kind not in ("gravel", "twig"))
    return g.finish()


def place(p):
    """그래프를 만들고 볼륨을 놓아 생성을 시작한다. 생성은 에디터가 도는 동안 이어진다. 반환: PCG 컴포넌트들."""
    fob_level.tidy("pcg")
    started = []
    for graph, size in ((canopy(p["keep_m"]), p["core_m"]), (outskirts(), p["size_m"]), (undergrowth(), p["site_m"]), (perimeter(), 2 * max(abs(v) for q in fob_layout.OUTLINE for v in q) + 40), (clutter(), p["core_m"])):
        volume = render.spawn(unreal.PCGVolume, graph.get_name().replace("PCG_FOB", "PCGVolume"), (0, 0, 7000))
        volume.set_actor_scale3d(unreal.Vector(size / 2, size / 2, 150))  # 기본 볼륨은 2m 상자
        fob_level.mark(volume, "pcg", "PCG")
        part = volume.get_component_by_class(unreal.PCGComponent)
        part.set_graph(graph)
        part.generate(True)
        started.append(part)
    return started


NEVER = 1e6  # 초
NEEDLE_SLOT = 1  # 가문비 메시의 재질 자리: 껍질, 잎, 솔방울


def still(parts):
    """가문비는 스켈레탈 메시라, 바람이 없어도 엔진이 매 프레임 자세를 새로 보내고 그림자를 다시 그린다(숲에서 24ms). 멈춘 나무로 표시한다.
    잎 재질도 여기서 끼운다. PCG 스포너의 재질 바꾸기 속성은 이 나무에 듣지 않았다(5.8.4).
    shortcut: 에디터에서 손으로 PCG를 다시 생성하면 풀린다. 바람을 넣을 때는 이 함수를 빼고 AnimationMinScreenSize로 거리를 제한한다."""
    dark = needles()
    for part in parts:
        for tree in part.get_owner().get_components_by_class(unreal.InstancedSkinnedMeshComponent):
            tree.set_material(NEEDLE_SLOT, dark)
            tree.set_component_tick_interval(NEVER)  # 틱을 끄면 게임이 시작될 때 다시 켜진다
            tree.set_animation_min_screen_size(1000)


def moving(owner):
    """still이 풀린 나무 컴포넌트 수"""
    return sum(c.get_material(NEEDLE_SLOT).get_name() != "MI_FOB_SpruceNeedles" or c.get_component_tick_interval() < NEVER or c.get_editor_property("animation_min_screen_size") < 1000
               for c in owner.get_components_by_class(unreal.InstancedSkinnedMeshComponent))


def instances(owner):
    """액터가 심은 메시별 (이름, 컴포넌트)."""
    return [(c.static_mesh.get_name(), c) for c in owner.get_components_by_class(unreal.InstancedStaticMeshComponent)] + \
           [(c.get_editor_property("skinned_asset").get_name(), c) for c in owner.get_components_by_class(unreal.InstancedSkinnedMeshComponent)]


def spots(owner):
    """심은 것마다 메시 이름과 월드 좌표 (이름, x, y), 단위는 m."""
    for name, part in instances(owner):
        if isinstance(part, unreal.InstancedSkinnedMeshComponent):
            place = part.get_world_transform()
            moves = (i.get_editor_property("transform").get_editor_property("translation") for i in part.get_editor_property("instance_data"))
            found = (place.transform_location(unreal.Vector(v.x, v.y, v.z)) for v in moves)
        else:
            found = (part.get_instance_transform(i, True).translation for i in range(part.get_instance_count()))
        for spot in found:
            yield name, spot.x / 100, spot.y / 100


def counts(parts):
    """볼륨마다 메시별 인스턴스 수."""
    found = {part.get_owner().get_actor_label(): {} for part in parts}
    for part in parts:
        mine = found[part.get_owner().get_actor_label()]
        for name, c in instances(part.get_owner()):  # 같은 메시를 두 번 심은 그래프가 있다
            mine[name] = mine.get(name, 0) + c.get_instance_count()
    return found
