"""FOB 맵의 재료를 언리얼로 가져온다: 직접 만든 부품(Tools/fob_kit.py), Fab의 Quixel 스캔, Poly Haven의 CC0 자료.

Fab 자료는 D:/datasets/Fab/<이름>/ 에 하나씩 둔다. 사진은 zip을 푼 것, 모델은 glb다.

실행: UnrealEditor-Cmd DroneSim.uproject -ExecutePythonScript=.../fob_assets.py -RenderOffscreen (메시 설정 도구는 -run=pythonscript에는 없다)
다시 실행하면 부품과 재질은 새로 만들고, 이미 받은 사진과 모델은 그대로 둔다.
"""
from pathlib import Path

import unreal

import forest
import render

ROOT = "/Game/FOB"
KIT = Path(__file__).resolve().parents[2] / "Saved" / "fob_kit"
HAVEN, FAB = Path("D:/datasets/PolyHaven"), Path("D:/datasets/Fab")
SCANS = ["wet_soil_ground", "mud_covered_stones", "mud_tire_tracks", "pine_forest_floor", "forest_floor", "damaged_concrete_wall"]
SURFACES = SCANS + ["concrete_layers_02", "hessian_230"]
KINDS = {"diff": "BaseColor", "nor_dx": "Normal", "rough": "Roughness"}
MODELS = ["fern_02", "tree_stump_01", "rock_moss_set_02", "old_military_crate"]
# 재질: 사진, 사진 한 장의 배율(1m당 반복), 색, 채도, 빗물 자국
PHOTO = {"Concrete": ("damaged_concrete_wall", 1 / 2, (1.15, 1.13, 1.08), .5, .25), "Canvas": ("hessian_230", 5, (.42, .43, .25), .15, .3),
         "Burlap": ("hessian_230", 4, (.8, .72, .56), .6, .3), "Wood": ("concrete_layers_02", 1 / 2, (.32, .24, .16), .3, .5),
         "Dirt": ("mud_covered_stones", 1, (1.2, 1.2, 1.2), .8, 0)}
# 재질: 색, 거칠기, 금속성, 발광
PLAIN = {"Olive": ((.07, .08, .042), .62, 0, 0), "Steel": ((.2, .2, .2), .5, .8, 0), "Rubber": ((.018, .018, .018), .9, 0, 0),
         "Glass": ((.015, .02, .022), .08, 0, 0), "Lamp": ((.9, .75, .5), .4, 0, 6)}
# Fab 모델의 색에 곱해, 비 온 뒤 어두운 기지에 맞춘다
TINT = {"concrete_barrier": (.42, .42, .39), "metal_barrel": (.2, .25, .13), "sandbag_long": (.5, .56, .47), "gravel_patch": (.45, .44, .42),
        "pine_stump": (.38, .52, .5)}
lib = unreal.MaterialEditingLibrary
P = unreal.MaterialProperty


class Graph:
    """재질 하나를 노드로 짠다."""

    def __init__(self, name, **settings):
        path = f"{ROOT}/Materials/{name}"
        self.mat = render.assets.load_asset(path) if render.assets.does_asset_exist(path) else \
            unreal.AssetToolsHelpers.get_asset_tools().create_asset(name, f"{ROOT}/Materials", unreal.Material, unreal.MaterialFactoryNew())
        lib.delete_all_material_expressions(self.mat)
        for key, value in settings.items():
            self.mat.set_editor_property(key, value)

    def node(self, kind, **settings):
        made = lib.create_material_expression(self.mat, getattr(unreal, "MaterialExpression" + kind), -400, 0)
        for key, value in settings.items():
            made.set_editor_property(key, value)
        return made

    def number(self, name, value):
        return self.node("ScalarParameter", parameter_name=name, default_value=value)

    def color(self, name, value):
        return self.node("VectorParameter", parameter_name=name, default_value=unreal.LinearColor(*value, 1))

    def photo(self, name, texture, kind, uv):
        made = self.node("TextureSampleParameter2D", parameter_name=name, texture=texture, sampler_type=kind)
        lib.connect_material_expressions(uv, "", made, "UVs")
        return made

    def code(self, text, size, **inputs):
        made = self.node("Custom", code=text, output_type=getattr(unreal.CustomMaterialOutputType, f"CMOT_FLOAT{size}"))
        slots = []
        for name in inputs:
            slot = unreal.CustomInput()
            slot.set_editor_property("input_name", name)
            slots.append(slot)
        made.set_editor_property("inputs", slots)
        for name, source in inputs.items():
            if not lib.connect_material_expressions(source, "", made, name):
                raise RuntimeError(f"{self.mat.get_name()}: could not connect {name}")
        return made

    def noise(self, x, y, z, levels=3):
        """x, y, z cm마다 바뀌는 0~1 얼룩. 월드 좌표를 쓴다."""
        where = self.code(f"return p / float3({x}, {y}, {z});", 3, p=self.node("WorldPosition"))
        made = self.node("Noise", scale=1.0, levels=levels, output_min=0.0, output_max=1.0,
                         noise_function=unreal.NoiseFunction.NOISEFUNCTION_GRADIENT_ALU)
        lib.connect_material_expressions(where, "", made, "Position")
        return made

    def finish(self, **targets):
        for name, source in targets.items():
            if not lib.connect_material_property(source, "", getattr(P, "MP_" + name.upper())):
                raise RuntimeError(f"{self.mat.get_name()}: could not connect {name}")
        lib.recompile_material(self.mat)
        # 노드를 잇는 동안 뜨는 "missing input" 경고는 미완성 상태의 것이라, 다 만든 뒤에 확인한다
        if not lib.get_statistics(self.mat).num_pixel_shader_instructions:
            raise RuntimeError(f"{self.mat.get_name()} did not compile")
        render.assets.save_loaded_asset(self.mat)
        return self.mat


def source(name, kind):
    return next((FAB / name).glob(f"*_{KINDS[kind]}.jpg")) if name in SCANS else HAVEN / name / f"{name}_{kind}_2k.jpg"


def home(name):
    return f"{ROOT}/{'Fab' if name in SCANS else 'Textures'}/{name}"


def textures():
    for name in SURFACES:
        folder = home(name)
        there = render.assets.does_directory_exist(folder)
        for kind in KINDS:
            if not there:
                forest.bring(source(name, kind), folder)
            texture = photo(name, kind)
            texture.set_editor_property("srgb", kind == "diff")
            if kind == "nor_dx":
                texture.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_NORMALMAP)
                texture.set_editor_property("flip_green_channel", name in SCANS)  # Quixel 사진 세트는 OpenGL 방향이다
            render.assets.save_loaded_asset(texture)


def tune():
    """모든 사진을 처음부터 메모리에 둔다. 장면 촬영 카메라에는 저해상도만 불려 오기 때문이다. 모델 사진은 2K까지만 쓴다.
    축소본 없이 저장된 사진은 멀리서 물결무늬가 생겨 함께 고친다."""
    fixed = 0
    mips = unreal.TextureMipGenSettings
    for path in render.assets.list_assets(ROOT, recursive=True):
        texture = render.assets.load_asset(path)
        if not isinstance(texture, unreal.Texture2D):
            continue
        wanted = {"never_stream": True, "max_texture_size": 0 if any(path.startswith(home(n) + "/") for n in SURFACES) else 2048}
        if texture.get_editor_property("mip_gen_settings") == mips.TMGS_NO_MIPMAPS:
            wanted["mip_gen_settings"] = mips.TMGS_FROM_TEXTURE_GROUP
        wanted = {k: v for k, v in wanted.items() if texture.get_editor_property(k) != v}
        if wanted:
            texture.set_editor_properties(wanted)
            render.assets.save_loaded_asset(texture)
            fixed += 1
    unreal.log(f"TEXTURES_TUNED {fixed}")


def photo(name, kind):
    return render.assets.load_asset(f"{home(name)}/{source(name, kind).stem}")


def instance(name, parent, photos={}, numbers={}, colors={}):
    path = f"{ROOT}/Materials/{name}"
    made = render.assets.load_asset(path) if render.assets.does_asset_exist(path) else \
        unreal.AssetToolsHelpers.get_asset_tools().create_asset(name, f"{ROOT}/Materials", unreal.MaterialInstanceConstant,
                                                                unreal.MaterialInstanceConstantFactoryNew())
    lib.set_material_instance_parent(made, parent)
    for key, value in photos.items():
        lib.set_material_instance_texture_parameter_value(made, key, value)
    for key, value in numbers.items():
        lib.set_material_instance_scalar_parameter_value(made, key, value)
    for key, value in colors.items():
        lib.set_material_instance_vector_parameter_value(made, key, unreal.LinearColor(*value, 1))
    lib.update_material_instance(made)
    render.assets.save_loaded_asset(made)
    return made


def materials():
    kind = unreal.MaterialSamplerType
    g = Graph("M_Photo", two_sided=True)
    # 나란히 선 T-월의 얼룩이 똑같지 않게, 놓인 위치마다 사진을 옮긴다
    uv = g.code("return uv * s + frac(p.xy * float2(.00371, .00593) + p.yx * .00217);", 2, uv=g.node("TextureCoordinate"), s=g.number("Scale", 1),
                p=g.node("ObjectPositionWS"))
    stain = "float wet = w * (smoothstep(.45, .75, a) * .7 + smoothstep(.4, .7, b) * .3); "
    marks = {"a": g.noise(22, 22, 260), "b": g.noise(160, 160, 160), "w": g.number("Streaks", .5)}
    base = g.code(stain + "return lerp(dot(c, float3(.3, .59, .11)).xxx, c, sat) * tint * (1 - wet);", 3,
                  c=g.photo("Color", photo("concrete_layers_02", "diff"), kind.SAMPLERTYPE_COLOR, uv), sat=g.number("Saturation", .5),
                  tint=g.color("Tint", (1, 1, 1)), **marks)
    rough = g.code(stain + "return saturate(r * (1 - .25 * wet));", 1, r=g.photo("Rough", photo("concrete_layers_02", "rough"), kind.SAMPLERTYPE_LINEAR_COLOR, uv), **marks)
    master = g.finish(base_color=base, roughness=rough, normal=g.photo("Normal", photo("concrete_layers_02", "nor_dx"), kind.SAMPLERTYPE_NORMAL, uv))
    made = {}
    for name, (source, scale, tint, sat, wet) in PHOTO.items():
        made[name] = instance("MI_" + name, master, {"Color": photo(source, "diff"), "Rough": photo(source, "rough"), "Normal": photo(source, "nor_dx")},
                              {"Scale": scale, "Saturation": sat, "Streaks": wet}, {"Tint": tint})

    g = Graph("M_Painted", two_sided=True)
    stain = "float d = smoothstep(.45, .8, a) * .6 + smoothstep(.5, .8, b) * .4; "
    marks = {"a": g.noise(60, 60, 60, 4), "b": g.noise(9, 9, 70)}
    tint, shine = g.color("Tint", (.1, .1, .1)), g.number("Shine", 0)
    master = g.finish(base_color=g.code(stain + "return lerp(c, c * .6 + float3(.05, .042, .03), d * .6);", 3, c=tint, **marks),
                      roughness=g.code(stain + "return lerp(r, .9, d * .5);", 1, r=g.number("Roughness", .6), **marks), metallic=g.number("Metal", 0),
                      emissive_color=g.code("return c * e;", 3, c=tint, e=shine))
    for name, (tint, roughness, metal, shine) in PLAIN.items():
        made[name] = instance("MI_" + name, master, {}, {"Roughness": roughness, "Metal": metal, "Shine": shine}, {"Tint": tint})

    masked = {"blend_mode": unreal.BlendMode.BLEND_MASKED, "two_sided": True}
    g = Graph("M_CamoNet", **masked)
    blot, leaf = g.noise(55, 55, 55), g.noise(7, 7, 7, 2)
    made["CamoNet"] = g.finish(
        base_color=g.code("float3 c = lerp(float3(.05, .065, .025), float3(.12, .105, .055), smoothstep(.5, .54, a));"
                          "return lerp(c, float3(.02, .026, .013), smoothstep(.4, .36, a)) * (.55 + .9 * b);", 3, a=blot, b=leaf),
        roughness=g.node("Constant", r=.95), opacity_mask=g.code("return b > .43 ? 1 : 0;", 1, b=leaf))
    g = Graph("M_ChainLink", **masked)
    made["ChainLink"] = g.finish(base_color=g.node("Constant3Vector", constant=unreal.LinearColor(.24, .245, .25, 1)), metallic=g.node("Constant", r=.7),
                                 roughness=g.node("Constant", r=.5),
                                 opacity_mask=g.code("float2 q = abs(frac(float2(uv.x + uv.y, uv.x - uv.y) * 11) - .5); return max(q.x, q.y) > .455 ? 1 : 0;", 1,
                                                     uv=g.node("TextureCoordinate")))
    return made


def meshes(folder):
    found = [render.assets.load_asset(p) for p in render.assets.list_assets(folder, recursive=True)]
    return [m for m in found if isinstance(m, unreal.StaticMesh)]


def finish(mesh, detailed=True):
    """Nanite를 켠다. 한 장씩 찍어도 정밀한 모양이 나오게 처음부터 전부 메모리에 둔다."""
    detail = mesh.get_editor_property("nanite_settings")
    detail.set_editor_property("enabled", detailed)
    detail.set_editor_property("target_minimum_residency_in_kb", 1 << 20)
    unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem).set_nanite_settings(mesh, detail, True)
    render.assets.save_loaded_asset(mesh)
    size = mesh.get_bounding_box()
    unreal.log(f"ASSET {mesh.get_path_name().split('.')[0]} min {[round(v) for v in size.min.to_tuple()]} max {[round(v) for v in size.max.to_tuple()]} "
               f"tri {mesh.get_num_triangles(0)} {[str(s.material_slot_name) for s in mesh.static_materials]}")


def main():
    textures()
    made = materials()
    for file in sorted(KIT.glob("*.glb")):
        folder = f"{ROOT}/Kit/{file.stem}"
        forest.bring(file, folder)
        for mesh in meshes(folder):
            for slot, entry in enumerate(mesh.static_materials):
                mesh.set_material(slot, made[str(entry.material_slot_name)])
            finish(mesh)
    for source, folder in [(HAVEN / n / f"{n}_2k.gltf", f"{ROOT}/Props/{n}") for n in MODELS] + \
                          [(f, f"{ROOT}/Fab/{f.parent.name}") for f in sorted(FAB.glob("*/*.glb"))]:
        if not render.assets.does_directory_exist(folder):
            forest.bring(source, folder)
            for mesh in meshes(folder):
                finish(mesh)
    for name, tint in TINT.items():
        for mesh in meshes(f"{ROOT}/Fab/{name}"):
            skin = mesh.get_material(0)
            lib.set_material_instance_vector_parameter_value(skin, "BaseColorFactor", unreal.LinearColor(*tint, 1))
            render.assets.save_loaded_asset(skin)
    if not render.assets.does_directory_exist(f"{ROOT}/Sky"):
        forest.bring(HAVEN / "overcast_soil_puresky" / "overcast_soil_puresky_4k.hdr", f"{ROOT}/Sky")
    tune()
    unreal.log(f"FOB_ASSETS_DONE {len(render.assets.list_assets(ROOT, recursive=True))}")


if __name__ == "__main__":
    main()
