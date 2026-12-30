"""FOB 표면 재질을 만들고, 받은 텍스처를 한꺼번에 가져와 연결한다. 텍스처가 없어도 실행되고, 도착한 만큼만 바뀐다.

입력: _orca_workspace/02_custom_assets/textures_ready/T_FOB_<MaterialId>_{BC,N,ORM}.png (이어 붙임 보정까지 끝난 세트)
      _orca_workspace/02_custom_assets/textures_raw/T_FOB_<MaterialId>_BC_vNN.png (완성 세트가 없는 재질만, 번호가 가장 큰 후보)
결과: /Game/FOB/Textures/T_FOB_..., /Game/FOB/Materials/MI_FOB_<MaterialId>, 지형용 MI_FOB_Landscape, 스캔 소품용 MI_FOB_<WORN의 이름>

시설과 소품은 모두 Graph.weather를 거쳐 낡는다: 땅에서 1.2m까지 진흙, 빗물 자국, 젖은 얼룩, 이끼.

텍스처만 다시 가져올 때: 에디터 콘솔에서 py fob_textures.py
"""
import re
from pathlib import Path

import unreal

import fob_layout
import forest
import render

ROOT = "/Game/FOB"
WORK = Path(__file__).resolve().parents[3] / "_orca_workspace" / "02_custom_assets"
SOURCES = [WORK / "textures_raw", WORK / "textures_ready"]  # 뒤쪽이 우선한다
NAME = re.compile(r"T_FOB_([A-Za-z]+)_(BC|N|ORM)(_v\d\d)?\.png")
packing = unreal.TextureCompressionSettings
# 맵 종류: 가져오기 설정. 노멀은 DirectX 방향이라 뒤집지 않는다. 장면 촬영 카메라에는 저해상도만 불려 와서 스트리밍을 끈다
MAPS = {"BC": {"srgb": True, "compression_settings": packing.TC_DEFAULT, "never_stream": True},
        "N": {"srgb": False, "compression_settings": packing.TC_NORMALMAP, "flip_green_channel": False, "never_stream": True},
        "ORM": {"srgb": False, "compression_settings": packing.TC_MASKS, "never_stream": True}}
WHITE = "/Engine/EngineResources/WhiteSquareTexture"
# 재질: 타일 폭(m, 제작 계획의 값), 텍스처가 오기 전의 색, 거칠기, 금속성
SURFACES = {
    "MountainSoil": (2, (.044, .036, .028), .95, 0), "Granite": (6, (.085, .088, .09), .85, 0),
    "CompactedGravel": (1.3, (.068, .064, .057), .9, 0), "BrushedConcrete": (3, (.16, .16, .15), .85, 0),
    "OlivePaintedSteel": (1, (.055, .065, .035), .6, 0), "NeedleLitterDamp": (1.2, (.036, .033, .02), .9, 0),
    "MossSoil": (2, (.04, .05, .02), .95, 0), "FirBark": (1, (.07, .055, .042), .95, 0),
    "WornAsphalt": (3, (.045, .045, .047), .85, 0), "GalvanizedSteel": (1, (.35, .36, .37), .45, 1),
    "WeatheredWood": (1, (.13, .105, .08), .9, 0), "OliveCanvas": (.5, (.075, .08, .045), .95, 0),
    "BlackRubber": (1, (.02, .02, .02), .85, 0), "SandPaint": (1, (.17, .135, .08), .65, 0),
}
# 사진의 평균 밝기(선형). 큰 무늬를 겹칠 때 전체 밝기가 달라지지 않게 나눈다
AVERAGE = {"CompactedGravel": .11, "NeedleLitterDamp": .038, "MountainSoil": .034, "Granite": .178}
BUMPS = {"CompactedGravel": 1.8, "NeedleLitterDamp": 2, "MountainSoil": 1.5, "Granite": 1.8}  # 노멀을 세게 하는 배율, 없으면 1
# 아직 받지 못한 지면 재질을 대신하는 Fab 스캔: 앞 이름, 색에 곱할 값
BORROWED = {"MountainSoil": ("mud_covered_stones/Mud_Covered_Stones_peDhZ0", (.95, 1, 1.25)),
            "Granite": ("damaged_concrete_wall/Damaged_Concrete_Wall_vdcnfcd", (.5, .5, .5))}
TINT = {"BrushedConcrete": (.3, .31, .29), "OliveCanvas": (.36, .42, .34)}  # 시설에 입힐 때 비에 젖은 색으로 누르는 값
MOSS = {"BrushedConcrete": .9, "WeatheredWood": .7, "OliveCanvas": .3, "BlackRubber": 0, "GalvanizedSteel": .1}  # 이끼가 끼는 정도, 없으면 .2
# 스캔 소품. 배치표의 메시 이름: 재질 인스턴스, 사진에 곱할 색, 이끼. 모래주머니는 뽀얀 베이지라 비에 젖은 황토색으로 누른다
WORN = {"bags": ("Sandbag", (.34, .37, .3), .8), "barrier": ("Barrier", (.5, .51, .47), .9), "barrel": ("Barrel", (.85, .85, .8), .2),
        "crate": ("Crate", (.8, .8, .72), .4), "lid": ("Crate", (.8, .8, .72), .4), "trunk": ("Trunk", (.8, .8, .74), .2), "jerrycan": ("Jerrycan", (.8, .8, .74), .1),
        "wall": ("Wall", (.45, .46, .42), .9)}
GLTF = {"BC": "BaseColorTexture", "N": "NormalTexture", "ORM": "MetallicRoughnessTexture"}  # 스캔이 딸려 온 재질의 이름. ORM과 채널 순서가 같다
DAMP = {"Gravel": (.62, .56, .5), "Litter": (.95, 1, .9)}  # 비 온 뒤의 땅색으로 누르는 값
GROUND = {"Litter": "NeedleLitterDamp", "Soil": "MountainSoil", "Rock": "Granite", "Gravel": "CompactedGravel"}  # 지형 층: 재질
lib = unreal.MaterialEditingLibrary
kinds = unreal.MaterialSamplerType


def create(name, kind, factory, folder=f"{ROOT}/Materials"):
    return unreal.AssetToolsHelpers.get_asset_tools().create_asset(name, folder, kind, factory)


class Graph:
    """재질 하나를 노드로 짠다. 이미 있으면 비우고 그 자리에 다시 짜서, 물려받은 인스턴스가 끊기지 않는다."""

    def __init__(self, name, folder=f"{ROOT}/Materials"):
        self.mat = unreal.load_asset(f"{folder}/{name}") if render.assets.does_asset_exist(f"{folder}/{name}") else \
            create(name, unreal.Material, unreal.MaterialFactoryNew(), folder)
        while lib.get_num_material_expressions(self.mat):  # 한 번 부르면 절반만 지워진다(5.8.4)
            lib.delete_all_material_expressions(self.mat)

    def node(self, kind, inputs=None, **settings):
        made = lib.create_material_expression(self.mat, getattr(unreal, "MaterialExpression" + kind), -400, 0)
        for key, value in settings.items():
            made.set_editor_property(key, value)
        for pin, source in (inputs or {}).items():
            source, out = source if isinstance(source, tuple) else (source, "")
            if not lib.connect_material_expressions(source, out, made, pin):
                raise RuntimeError(f"{self.mat.get_name()}: no pin {kind}.{pin}, only {lib.get_material_expression_input_names(made)}")
        return made

    def number(self, name, value):
        return self.node("ScalarParameter", parameter_name=name, default_value=value)

    def color(self, name, value):
        return self.node("VectorParameter", parameter_name=name, default_value=unreal.LinearColor(*value, 1))

    def times(self, a, b):
        return self.node("Multiply", {"A": a, "B": b})

    def mix(self, a, b, alpha):
        return self.node("LinearInterpolate", {"A": a, "B": b, "Alpha": alpha})

    def bump(self, normal, strength):
        """노멀의 기울기만 키운다. 길이는 엔진이 다시 맞춘다."""
        tilt = self.node("AppendVector", {"A": self.node("AppendVector", {"A": strength, "B": strength}), "B": self.node("Constant", r=1)})
        return self.times(normal, tilt)

    def value(self, v):
        return self.node("Constant", r=v)

    def step(self, x, low, high):
        return self.node("SmoothStep", {"Min": self.value(low), "Max": self.value(high), "Value": x})

    def pick(self, source, channel):
        return self.node("ComponentMask", {"": source}, **{c: c == channel for c in "rgba"})

    def aligned(self, name, texture, sampler, size, kind="Texture"):
        """월드 좌표로 세 방향에서 입힌 사진. size는 한 장의 폭(cm)"""
        photo = self.node("TextureObjectParameter", parameter_name=name, texture=texture, sampler_type=sampler)
        size = self.node("AppendVector", {"A": self.node("AppendVector", {"A": size, "B": size}), "B": size})
        return self.node("MaterialFunctionCall", {"TextureObject": photo, "TextureSize": size}, material_function=unreal.load_asset(
            f"/Engine/Functions/Engine_MaterialFunctions01/Texturing/WorldAligned{kind}")), "XYZ Texture"

    def weather(self, color, rough):
        """야외에서 몇 달을 보낸 표면으로 바꾼다. 반환: 색, 거칠기, 금속성에 곱할 값(진흙과 이끼에 덮이면 0).
        진흙은 월드 Z 0~1.2m에서 옅어진다. shortcut: 언덕이나 단상 위의 물건 밑동에는 묻지 않는다. 필요하면 물체의 바닥 높이를 넘겨받는다."""
        dirt = self.aligned("Grunge", unreal.load_asset(f"{ROOT}/Textures/T_FOB_Grunge"), kinds.SAMPLERTYPE_MASKS, self.number("GrungeSize", 370))
        blot, streak, damp = (self.pick(dirt, c) for c in "rgb")
        up = self.pick(self.node("VertexNormalWS"), "b")
        side = self.node("OneMinus", {"": self.node("Abs", {"": up})})
        color = self.times(color, self.times(self.number("Albedo", .7), self.mix(self.value(.74), self.value(1.26), blot)))  # 평균 30% 어둡게
        color = self.mix(color, self.times(color, self.color("StreakTint", (.34, .3, .24))), self.times(self.times(streak, side), self.number("Streaks", .85)))
        moss = self.times(self.times(self.step(blot, .5, .78), self.node("Saturate", {"": self.node("Add", {"A": up}, const_b=.3)})), self.number("Moss", .2))
        color = self.mix(color, self.times(self.color("MossColor", (.034, .046, .014)), self.mix(self.value(.5), self.value(1.5), damp)), moss)
        high = self.node("Divide", {"A": self.pick(self.node("WorldPosition"), "b"), "B": self.number("MudHeightCm", 120)})
        ragged = self.node("Subtract", {"A": self.mix(blot, streak, self.value(.3))}, const_b=.4)
        mud = self.times(self.node("OneMinus", {"": self.step(self.node("Add", {"A": high, "B": self.times(ragged, self.value(.7))}), .25, 1)}), self.number("Mud", .94))
        color = self.mix(color, self.times(self.color("MudColor", (.045, .032, .02)), self.mix(self.value(.6), self.value(1.4), blot)), mud)
        wet = self.times(damp, self.number("Wet", .8))
        color = self.times(color, self.mix(self.value(1), self.value(.76), wet))
        rough = self.mix(self.mix(rough, self.value(.88), self.node("Max", {"A": mud, "B": moss})), self.number("WetRoughness", .3), wet)
        return color, rough, self.node("OneMinus", {"": self.node("Max", {"A": mud, "B": moss})})

    def finish(self, **targets):
        for name, source in targets.items():
            source, out = source if isinstance(source, tuple) else (source, "")
            if not lib.connect_material_property(source, out, getattr(unreal.MaterialProperty, "MP_" + name.upper())):
                raise RuntimeError(f"{self.mat.get_name()}: could not connect {name}")
        lib.layout_material_expressions(self.mat)
        lib.recompile_material(self.mat)
        if not lib.get_statistics(self.mat).num_pixel_shader_instructions:
            raise RuntimeError(f"{self.mat.get_name()} did not compile")
        render.assets.save_loaded_asset(self.mat)
        return self.mat


def blanks():
    """텍스처가 오기 전에 끼워 두는 그림. ORM은 흰색이라 거칠기와 금속성이 인스턴스의 숫자 그대로 나온다."""
    path = f"{ROOT}/Textures/T_FOB_Blank_ORM"
    if not render.assets.does_asset_exist(path):
        made = render.assets.duplicate_asset(WHITE, path)
        made.set_editor_properties({"srgb": False, "compression_settings": packing.TC_MASKS})
        render.assets.save_loaded_asset(made)
    return {"BC": (unreal.load_asset(WHITE), kinds.SAMPLERTYPE_COLOR), "ORM": (unreal.load_asset(path), kinds.SAMPLERTYPE_MASKS),
            "N": (unreal.load_asset("/Engine/EngineMaterials/DefaultNormal"), kinds.SAMPLERTYPE_NORMAL)}


def surface():
    """시설용. 월드 좌표로 세 방향에서 입혀, 늘린 상자에서도 무늬 크기가 같다. 움직이는 물체에는 쓰지 않는다."""
    g = Graph("M_FOB_Surface")
    g.mat.set_editor_property("used_with_instanced_static_meshes", True)
    g.mat.set_editor_property("two_sided", True)  # 천막과 트럭 덮개는 한 겹이다
    size = g.times(g.number("TileMeters", 2), g.value(100))
    seen = {kind: g.aligned(kind, *blank, size, "Normal" if kind == "N" else "Texture") for kind, blank in blanks().items()}
    color, rough, bare = g.weather(g.times(seen["BC"], g.color("Tint", (1, 1, 1))), g.times(g.pick(seen["ORM"], "g"), g.number("Roughness", .9)))
    return g.finish(base_color=color, normal=g.bump(seen["N"], g.number("NormalStrength", 1)), ambient_occlusion=g.pick(seen["ORM"], "r"),
                    roughness=rough, metallic=g.times(g.times(g.pick(seen["ORM"], "b"), g.number("Metallic", 0)), bare))


def prop():
    """스캔 소품용. 제 UV로 사진을 입힌 뒤 시설과 똑같이 낡게 한다."""
    g = Graph("M_FOB_Prop")
    g.mat.set_editor_properties({"used_with_instanced_static_meshes": True, "used_with_nanite": True})
    photo = {k: g.node("TextureSampleParameter2D", parameter_name=k, texture=texture, sampler_type=sampler) for k, (texture, sampler) in blanks().items()}
    color, rough, bare = g.weather(g.times((photo["BC"], "RGB"), g.color("Tint", (1, 1, 1))), (photo["ORM"], "G"))
    return g.finish(base_color=color, roughness=rough, normal=(photo["N"], "RGB"), metallic=g.times(g.times((photo["ORM"], "B"), g.number("Metallic", 0)), bare),
                    ambient_occlusion=g.mix(g.value(1), (photo["ORM"], "R"), g.number("Occlusion", 1)))


def worn():
    """스캔 소품마다 원래 사진을 끼운 낡은 재질을 만든다. 원본 재질은 건드리지 않는다."""
    path = f"{ROOT}/Materials/M_FOB_Prop"
    parent = unreal.load_asset(path) if render.assets.does_asset_exist(path) else prop()
    for key, (name, tint, moss) in WORN.items():
        made, new = instance(f"MI_FOB_{name}", parent)
        if not new:
            continue
        source = unreal.load_asset("/Game/Megascans/Concrete/FactoryWall/MI_FactoryWall") if key == "wall" else \
            unreal.load_asset(fob_layout.MESHES[key][0]).static_materials[0].material_interface
        for kind, theirs in GLTF.items():
            photo = lib.get_material_instance_texture_parameter_value(source, kind if key == "wall" else theirs)
            if photo is None:
                raise RuntimeError(f"{source.get_path_name()} has no {kind} photo")
            lib.set_material_instance_texture_parameter_value(made, kind, photo)
        lib.set_material_instance_vector_parameter_value(made, "Tint", unreal.LinearColor(*tint, 1))
        # 궤짝 사진에는 그늘 채널이 없다. 금속 채널은 궤짝과 트렁크만 쓴다
        for slot, v in (("Moss", moss), ("Occlusion", float(name != "Crate")), ("Metallic", float(name in ("Crate", "Trunk")))):
            lib.set_material_instance_scalar_parameter_value(made, slot, v)
        lib.update_material_instance(made)
        render.assets.save_loaded_asset(made)


def landscape(site_mask, size_m, base_mask, base_bumps, base_m):
    """지형용. 경사면은 암반, 부지 마스크의 R은 자갈, G는 도로 흙, 나머지는 침엽 낙엽이고 B만큼 이끼색을 입힌다.
    기지 둘레는 세밀한 마스크로 바퀴 자국(R), 젖음과 물웅덩이(G), 접지 음영(B)을 더한다."""
    g = Graph("M_FOB_Landscape")
    where = g.node("ComponentMask", {"": g.node("WorldPosition")}, r=True, g=True, b=False, a=False)
    empty = blanks()
    shared = unreal.SamplerSourceMode.SSM_WRAP_WORLD_GROUP_SETTINGS  # 층마다 넉 장이라, 샘플러 16개 제한에 걸리지 않게 하나를 나눠 쓴다
    blend = lambda a, b, alpha: g.node("Saturate", {"": g.mix(a, b, alpha)})
    value = g.value

    def photo(name, uv, texture, kind, **settings):
        return g.node("TextureSampleParameter2D", {"UVs": uv}, parameter_name=name, texture=texture, sampler_type=kind, **settings)

    def whole(width_m):
        """가운데가 원점이고 폭이 width_m인 그림의 UV"""
        return g.node("Divide", {"A": g.node("Add", {"A": where}, const_b=width_m * 50), "B": value(width_m * 100)})

    def layer(name):
        """색, 노멀, 거칠기, 그늘"""
        tile, tint, rough, _ = SURFACES[GROUND[name]]
        uv = g.node("Divide", {"A": where, "B": g.times(g.number(f"{name}TileMeters", tile), value(100))})
        bc, n, orm = ((photo(f"{name}{kind}", uv, *empty[kind], sampler_source=shared), "RGB") for kind in MAPS)
        # 같은 사진을 7배 크게 한 번 더 겹쳐, 멀리서도 얼룩이 남고 반복이 눈에 띄지 않게 한다
        broad = g.node("Desaturation", {"": (photo(f"{name}BC", g.times(uv, value(.143)), *empty["BC"], sampler_source=shared), "RGB"), "Fraction": value(1)})
        broad = g.node("ComponentMask", {"": broad}, r=True, g=False, b=False, a=False)
        vary = g.node("Clamp", {"": g.node("Divide", {"A": broad, "B": g.number(f"{name}Average", AVERAGE.get(GROUND[name], 1))})}, min_default=.45, max_default=1.8)
        color = g.times(g.times(bc, g.color(f"{name}Tint", tint)), vary)
        return color, g.bump(n, g.number(f"{name}NormalStrength", BUMPS[GROUND[name]])), \
            g.times((orm[0], "G"), g.number(f"{name}Roughness", rough)), (orm[0], "R")

    up = g.node("ComponentMask", {"": g.node("VertexNormalWS")}, r=False, g=False, b=True, a=False)
    steep = g.node("SmoothStep", {"Min": g.number("RockFull", .74), "Max": g.number("RockNone", .87), "Value": up})
    mask = photo("SiteMask", whole(size_m), site_mask, kinds.SAMPLERTYPE_MASKS)
    detail = photo("BaseMask", whole(base_m), base_mask, kinds.SAMPLERTYPE_MASKS)
    bumps = photo("BaseBumps", whole(base_m), base_bumps, kinds.SAMPLERTYPE_NORMAL)
    mud = g.node("Max", {"A": (mask, "G"), "B": g.times((detail, "R"), value(.8))})
    rock, litter, gravel, soil = (layer(name) for name in ("Rock", "Litter", "Gravel", "Soil"))
    color, normal, rough, shade = (g.mix(g.mix(g.mix(a, b, steep), c, (mask, "R")), d, mud) for a, b, c, d in zip(rock, litter, gravel, soil))
    color = g.mix(color, g.times(color, g.color("MossTint", (.62, .95, .3))), g.times((mask, "B"), up))
    wet = g.node("SmoothStep", {"Min": value(.05), "Max": value(.6), "Value": (detail, "G")})
    pool = g.node("SmoothStep", {"Min": value(.62), "Max": value(.97), "Value": (detail, "G")})
    dark = g.times(g.mix(value(1), g.number("WetDarkness", .34), wet), g.mix(value(1), g.number("ContactDarkness", .35), (detail, "B")))
    patches = g.node("Noise", {"World Position": g.node("WorldPosition")}, scale=.0009, levels=4, output_min=.65, output_max=1.2,
                     noise_function=unreal.NoiseFunction.NOISEFUNCTION_GRADIENT_ALU)
    flat = g.node("Constant3Vector", constant=unreal.LinearColor(0, 0, 1, 1))
    tilt = g.node("AppendVector", {"A": g.times(g.node("ComponentMask", {"": (bumps, "RGB")}, r=True, g=True, b=False, a=False), g.number("RutStrength", 1.8)), "B": value(0)})
    normal = g.mix(g.node("Add", {"A": normal, "B": tilt}), flat, g.times(pool, value(.96)))
    rough = blend(g.mix(rough, g.number("DampRoughness", .38), g.times(wet, value(.85))), g.number("PuddleRoughness", .07), pool)
    shade = blend(shade, value(.25), (detail, "B"))
    color = g.mix(g.times(g.times(color, patches), dark), g.color("PuddleColor", (.012, .01, .008)), g.times(pool, value(.8)))  # 고인 물은 탁한 흙빛
    return g.finish(base_color=color, normal=normal, roughness=rough, ambient_occlusion=shade,
                    specular=g.mix(g.number("Specular", .25), g.number("PuddleSpecular", .13), pool))


def sky(cube, nits):
    """하늘 돔. 큐브맵을 그대로 비추고 빛은 받지 않는다."""
    path = f"{ROOT}/Materials/M_FOB_Sky"
    if render.assets.does_asset_exist(path):
        return unreal.load_asset(path)
    g = Graph("M_FOB_Sky")
    g.mat.set_editor_properties({"shading_model": unreal.MaterialShadingModel.MSM_UNLIT, "two_sided": True, "is_sky": True})
    look = g.times(g.node("CameraVectorWS"), g.node("Constant", r=-1))
    photo = g.node("TextureSampleParameterCube", {"UVs": look}, parameter_name="Sky", texture=cube, sampler_type=kinds.SAMPLERTYPE_LINEAR_COLOR)
    # 흐린 하늘 사진을 해 질 녘 색으로: 지평선은 노을빛, 위로 갈수록 푸른 회색
    high = g.node("SmoothStep", {"Min": g.node("Constant", r=0), "Max": g.node("Constant", r=.45),
                                 "Value": g.node("ComponentMask", {"": look}, r=False, g=False, b=True, a=False)})
    glow = g.mix(g.color("Horizon", (1.25, .92, .66)), g.color("Zenith", (.72, .8, 1)), high)
    return g.finish(emissive_color=g.times(g.times((photo, "RGB"), glow), g.number("Nits", nits)))


def camo_net():
    """위장막. 월드 좌표 얼룩으로 잎 모양 구멍을 뚫는다. 멀리서도 천으로 읽히게 조금만 뚫는다."""
    g = Graph("MI_FOB_CamoNet")
    g.mat.set_editor_properties({"blend_mode": unreal.BlendMode.BLEND_MASKED, "two_sided": True})
    noise = lambda cm: g.node("Noise", {"World Position": g.node("WorldPosition")}, scale=1 / cm, levels=2, output_min=0, output_max=1,
                              noise_function=unreal.NoiseFunction.NOISEFUNCTION_GRADIENT_ALU)
    tone = lambda *c: g.node("Constant3Vector", constant=unreal.LinearColor(*c, 1))
    step = g.step
    blot, leaf = noise(60), noise(9)
    color = g.mix(g.mix(tone(.04, .052, .026), tone(.085, .1, .045), step(blot, .4, .44)), tone(.15, .135, .078), step(blot, .56, .6))
    color, rough, _ = g.weather(g.times(color, g.mix(g.value(.6), g.value(1.4), leaf)), g.value(.95))
    return g.finish(base_color=color, roughness=rough,
                    opacity_mask=step(leaf, .29, .31))


def bring(path, folder, **settings):
    """folder는 /Game부터 적은 경로."""
    forest.bring(path, folder)
    texture = unreal.load_asset(f"{folder}/{path.stem}")
    if texture is None:
        raise RuntimeError(f"could not import {path}")
    texture.set_editor_properties(settings)
    render.assets.save_loaded_asset(texture)
    return texture


def cap(texture, size):
    """스트리밍을 껐으므로 이 크기가 그대로 VRAM에 올라간다."""
    if texture.get_editor_property("max_texture_size") != size:
        texture.set_editor_property("max_texture_size", size)
        render.assets.save_loaded_asset(texture)


def received():
    """{재질: {맵 종류: 파일}}. 완성 세트가 후보보다, 큰 번호가 작은 번호보다 우선한다. 규격에 없는 이름은 알리고 건너뛴다."""
    best = {}
    for path in (p for folder in SOURCES for p in sorted(folder.glob("*.png"))):
        match = NAME.fullmatch(path.name)
        if path.name == "T_FOB_DomeGrid_Mask.png":  # 방위구를 뺀 뒤로 쓰지 않는다
            continue
        if match and match[1] in SURFACES:
            best.setdefault(match[1], {})[match[2]] = path
        else:
            unreal.log_warning(f"FOB_TEXTURE skipped, name is not in the file spec: {path.name}")
    return best


def instance(name, parent):
    """반환: 재질 인스턴스, 새로 만들었는지. 이미 있으면 사람이 고친 값을 그대로 둔다."""
    path = f"{ROOT}/Materials/{name}"
    if render.assets.does_asset_exist(path):
        return unreal.load_asset(path), False
    made = create(name, unreal.MaterialInstanceConstant, unreal.MaterialInstanceConstantFactoryNew())
    lib.set_material_instance_parent(made, parent)
    return made, True


def dress(made, slot, prefix, textures):
    """slot(BC, N, ORM의 앞 이름)에 텍스처를 끼우고, 그림이 대신하게 된 임시 숫자는 1로 되돌린다. 같은 텍스처면 손대지 않는다."""
    for kind, texture in textures.items():
        if lib.get_material_instance_texture_parameter_value(made, slot + kind) == texture:
            continue
        lib.set_material_instance_texture_parameter_value(made, slot + kind, texture)
        if kind == "BC":
            lib.set_material_instance_vector_parameter_value(made, f"{prefix}Tint", unreal.LinearColor(1, 1, 1, 1))
        elif kind == "ORM":
            for name in ("Roughness",) if prefix else ("Roughness", "Metallic"):
                lib.set_material_instance_scalar_parameter_value(made, prefix + name, 1)


def main():
    bring(WORK / "terrain" / "T_FOB_Grunge.png", f"{ROOT}/Textures", **MAPS["ORM"])  # weather를 쓰는 재질보다 먼저 있어야 한다
    path = f"{ROOT}/Materials/M_FOB_Surface"
    parent = unreal.load_asset(path) if render.assets.does_asset_exist(path) else surface()
    textures = {name: {kind: bring(file, f"{ROOT}/Textures", **MAPS[kind]) for kind, file in files.items()} for name, files in received().items()}
    for name, (tile, tint, roughness, metallic) in SURFACES.items():
        made, new = instance(f"MI_FOB_{name}", parent)
        if new:
            for key, value in (("TileMeters", tile), ("Roughness", roughness), ("Metallic", metallic), ("NormalStrength", BUMPS.get(name, 1)), ("Moss", MOSS.get(name, .2))):
                lib.set_material_instance_scalar_parameter_value(made, key, value)
            lib.set_material_instance_vector_parameter_value(made, "Tint", unreal.LinearColor(*tint, 1))
        dress(made, "", "", textures.get(name, {}))
        if new and name in textures and name in TINT:
            lib.set_material_instance_vector_parameter_value(made, "Tint", unreal.LinearColor(*TINT[name], 1))
        lib.update_material_instance(made)
        render.assets.save_loaded_asset(made)
    if not render.assets.does_asset_exist(f"{ROOT}/Materials/MI_FOB_CamoNet"):
        camo_net()
    ground = f"{ROOT}/Materials/MI_FOB_Landscape"
    if render.assets.does_asset_exist(ground):
        made = unreal.load_asset(ground)
        new = lib.get_material_instance_texture_parameter_value(made, "GravelBC") == unreal.load_asset(WHITE)  # 아직 아무것도 끼우지 않았다
        for slot, name in GROUND.items():
            if name in BORROWED and name not in textures:
                scan, tint = BORROWED[name]
                photos = {kind: unreal.load_asset(f"{ROOT}/Fab/{scan}_4K_{word}") for kind, word in (("BC", "BaseColor"), ("N", "Normal"))}
                for photo in photos.values():
                    cap(photo, 2048)
                dress(made, slot, slot, photos)
                lib.set_material_instance_vector_parameter_value(made, f"{slot}Tint", unreal.LinearColor(*tint, 1))
            dress(made, slot, slot, textures.get(name, {}))
            if new and slot in DAMP and name in textures:
                lib.set_material_instance_vector_parameter_value(made, f"{slot}Tint", unreal.LinearColor(*DAMP[slot], 1))
        lib.update_material_instance(made)
        render.assets.save_loaded_asset(made)
    unreal.log(f"FOB_TEXTURES {len(textures)}/{len(SURFACES)} imported: "
               f"{', '.join(f'{name}({chr(43).join(maps)})' for name, maps in sorted(textures.items())) or 'none yet'}")


if __name__ == "__main__":
    main()
