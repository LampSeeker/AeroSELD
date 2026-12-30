"""Fab에서 받은 Quixel Megascans 목록과 가져오기. 결과: /Game/Megascans/<분류>/<이름>/

1. python DroneSim/Tools/pack_megascans.py <받은 zip이 있는 폴더>
2. 에디터 콘솔에서 py fob_megascans.py   (이미 있는 메시는 건너뛴다)

ASSETS와 LISTINGS는 언리얼 없이도 읽힌다. Tools/pack_megascans.py가 같은 표를 쓴다.
"""
from pathlib import Path

ROOT = "/Game/Megascans"
SOURCE = Path(__file__).resolve().parents[3] / "_orca_workspace" / "02_custom_assets" / "megascans"
QUARRY = "south_african_slate_quarry"
# 이름: 분류, zip 앞 이름, 팩 안의 폴더(개별 상품이면 빈칸)
ASSETS = {
    "GraniteCliff": ("Cliff", "granite_cliff_rivav", ""), "SharpCliff": ("Cliff", "sharp_cliff_rcygn", ""),
    "NordicCliff": ("Cliff", "huge_nordic_coastal_cliff_venrdcgga", ""), "NordicMassif": ("Cliff", "massive_nordic_coastal_cliff_veqnci0db", ""),
    "WildGrass": ("Plant", "wild_grass_vlkhcbxia", ""), "TundraGrass": ("Plant", "tundra_grass_wk2oaeyqx", ""),
    "ThatchingGrass": ("Plant", "thatching_grass_uddmcgbia", ""), "GrassClumps": ("Plant", "grass_clumps_rbdoo", ""),
    "LadyFern": ("Plant", "lady_fern_wdvlditia", ""), "BrackenFern": ("Plant", "bracken_fern_seeow", ""),
    "TreeDebris": ("Debris", "tree_debris_pack_vdqjfjhiw", ""), "Twigs": ("Debris", "tree_debris_pack_vdsvfcliw", ""),
    "PineCones": ("Debris", "small_pine_cones_phxua", ""),
    "FactoryWall": ("Concrete", "industrial_abandonedfactory_wall_set_concrete_modular_02_xmioabiiy", ""),
    "BrokenBarrier": ("Concrete", "broken_concrete_barrier_tmgobaefa", ""), "ConcreteBarrier": ("Concrete", "concrete_barrier_tlirffpfa", ""),
    "BrokenSlab": ("Concrete", "broken_concrete_slab_tmjgderjw", ""), "ConcreteRubble": ("Concrete", "concrete_rubble_pack_tmkhdecva", ""),
    "BrokenWall": ("Concrete", "broken_wall_taqgh", ""),
    **{f"Quarry_{i}": ("Rock", QUARRY, i) for i in (
        "xb5gbjo", "xbkgdbu", "xbsgdgh", "xbshdih", "xbshfee", "xbtgah3", "xcghcfe", "xbteejw", "xbtefbk", "xbnhajp", "xb5hdjg", "xckjajs", "xbkndhe",
        "xbrgfar", "xcdeajb", "xckjagi")},
}


SMALL = {"Plant", "Debris"}  # 화면에 작게 나오는 분류. 텍스처를 1024로 줄인다
PACKS = {"TreeDebris", "Twigs", "PineCones", "ConcreteRubble"}  # 조각들이 원점에 겹쳐 있어, 합치지 않고 조각마다 메시로 만든다


# 재질 인스턴스의 값. 식물 사진은 투과광을 뺀 어두운 값이라 밝히고, 붉은 채석장 돌은 회색으로 빼서 화강암과 맞춘다
LOOKS = {"WildGrass": {"Tint": (2, 1.75, 1.6)}, "TundraGrass": {"Tint": (1.6, 1.4, 1.3)}, "ThatchingGrass": {"Tint": (1.3, 1.2, 1.2)},
         "GrassClumps": {"Tint": (2.6, 2.3, 2)}, "LadyFern": {"Tint": (2.1, 1.7, 2)}, "BrackenFern": {"Tint": (2.3, 1.9, 1.8)},
         "GraniteCliff": {"Tint": (.6, .62, .64), "Gray": .55}, "SharpCliff": {"Tint": (.7, .72, .74), "Gray": .6},
         "NordicCliff": {"Tint": (.6, .62, .64), "Gray": .6}, "NordicMassif": {"Tint": (.6, .62, .64), "Gray": .6},
         "FactoryWall": {"Tint": (.62, .62, .62), "Gray": .4}, "ConcreteBarrier": {"Tint": (.55, .55, .55)}, "BrokenBarrier": {"Tint": (.7, .7, .7), "Gray": .3},
         "BrokenWall": {"Tint": (.5, .5, .5)}, "ConcreteRubble": {"Tint": (.5, .5, .5)}, "BrokenSlab": {"Tint": (.5, .5, .5)},
         "PineCones": {"Tint": (.5, .42, .36)}, "Quarry": {"Tint": (1.05, 1.03, 1), "Gray": .7},
         # 바위 스캔은 반사율이 .05 안팎이라 검게 보인다. 비에 젖은 화강암의 .1쯤으로 올린다
         **{"Quarry_" + i: {"Tint": (.82 * k, .82 * k, .8 * k), "Gray": .6} for i, k in {
             "xb5gbjo": 2.7, "xbkgdbu": 2.1, "xbsgdgh": 2.5, "xbshdih": 2, "xbshfee": 2.6, "xcdeajb": 1.7, "xcghcfe": 2.1, "xckjagi": 2.5}.items()}}


def meshes(name):
    """가져온 스태틱 메시의 경로들. 식물은 모양마다, 묶음은 조각마다 하나다."""
    import render
    folder = f"{ROOT}/{ASSETS[name][0]}/{name}"
    return sorted(p.split(".")[0] for p in render.assets.list_assets(folder) if p.split("/")[-1].startswith("SM_"))


def masters():
    """스캔용(불투명)과 식물용(잎 모양으로 오려 내고 빛이 비치는) 재질."""
    import unreal
    import fob_textures as t
    folder = f"{ROOT}/Materials"
    made = {}
    for kind in ("Scan", "Plant"):
        path = f"{folder}/M_MS_{kind}"
        if t.render.assets.does_asset_exist(path):
            made[kind] = unreal.load_asset(path)
            continue
        g = t.Graph(f"M_MS_{kind}", folder)
        g.mat.set_editor_property("used_with_instanced_static_meshes", True)
        g.mat.set_editor_property("used_with_nanite", True)
        photo = {k: g.node("TextureSampleParameter2D", parameter_name=k, texture=texture, sampler_type=sampler) for k, (texture, sampler) in t.blanks().items()}
        # 인스턴스마다 밝기를 조금씩 달리해, 같은 메시가 되풀이돼 보이지 않게 한다
        vary = g.mix(g.node("Constant", r=.78), g.node("Constant", r=1.15), g.node("PerInstanceRandom"))
        color = g.node("Desaturation", {"": (photo["BC"], "RGB"), "Fraction": g.number("Gray", 0)})
        color = g.times(g.times(color, g.color("Tint", (1, 1, 1))), vary)
        rough = g.node("Saturate", {"": g.times((photo["ORM"], "G"), g.number("Roughness", 2.8 if kind == "Plant" else 1))})
        shade = g.mix(g.node("Constant", r=1), (photo["ORM"], "R"), g.number("Occlusion", .4 if kind == "Plant" else 1))
        more = {}
        if kind == "Plant":
            g.mat.set_editor_properties({"blend_mode": unreal.BlendMode.BLEND_MASKED, "two_sided": True,
                                         "shading_model": unreal.MaterialShadingModel.MSM_TWO_SIDED_FOLIAGE, "opacity_mask_clip_value": .35})
            more = {"opacity_mask": (photo["BC"], "A"), "subsurface_color": g.times(color, g.color("Translucency", (.5, .55, .3)))}
        normal = g.bump((photo["N"], "RGB"), g.number("NormalStrength", 1))
        if kind == "Plant":  # 잎 한 장씩 음영이 갈리면 검은 얼룩이 된다. 법선을 하늘 쪽으로 눕혀 땅과 함께 밝아지게 한다
            g.mat.set_editor_property("tangent_space_normal", False)
            normal = g.node("Transform", {"": normal}, transform_source_type=unreal.MaterialVectorCoordTransformSource.TRANSFORMSOURCE_TANGENT,
                            transform_type=unreal.MaterialVectorCoordTransform.TRANSFORM_WORLD)
            normal = g.mix(normal, g.node("Constant3Vector", constant=unreal.LinearColor(0, 0, 1, 1)), g.number("Upward", .6))
        made[kind] = g.finish(base_color=color, normal=normal, roughness=rough,
                              ambient_occlusion=shade, specular=g.number("Specular", .2 if kind == "Plant" else .35), **more)
    return made


def tune(look, name):
    """LOOKS의 값을 재질 인스턴스에 적는다."""
    import unreal
    import fob_textures as t
    for key, value in LOOKS.get(name, LOOKS.get(name.split("_")[0], {})).items():
        if key == "Tint":
            t.lib.set_material_instance_vector_parameter_value(look, key, unreal.LinearColor(*value, 1))
        else:
            t.lib.set_material_instance_scalar_parameter_value(look, key, value)
    t.lib.update_material_instance(look)
    t.render.assets.save_loaded_asset(look)


def bring(file, folder, whole=True):
    """FBX를 Nanite 스태틱 메시로 가져온다. whole이면 조각을 하나로 합친다."""
    import unreal
    options = unreal.FbxImportUI()
    options.set_editor_properties({"import_mesh": True, "import_as_skeletal": False, "import_materials": False, "import_textures": False,
                                   "import_animations": False, "automated_import_should_detect_type": False,
                                   "mesh_type_to_import": unreal.FBXImportType.FBXIT_STATIC_MESH})
    options.static_mesh_import_data.set_editor_properties({"combine_meshes": whole, "auto_generate_collision": False, "build_nanite": True,
                                                           "generate_lightmap_u_vs": False})
    task = unreal.AssetImportTask()
    task.set_editor_properties({"filename": str(file), "destination_path": folder, "destination_name": file.stem, "automated": True,
                                "replace_existing": True, "save": True, "options": options})
    unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])


# Codex FBX의 재질 자리(FOB_를 뺀 이름): 이 맵의 재질, 또는 단색 (색, 거칠기)
PAINT = {"darkgreen": "OlivePaintedSteel", "green": "OlivePaintedSteel", "steel": "GalvanizedSteel", "zinc": "GalvanizedSteel", "sand": "SandPaint", "cream": "SandPaint",
         "rubber": "BlackRubber", "black": ((.025, .025, .028), .5), "amber": ((.45, .16, .01), .4), "glass": ((.01, .014, .018), .06), "thermal": ((.05, .008, .03), .1),
         "mint": ((.08, .35, .25), .4), "red": ((.4, .01, .01), .35)}


def codex():
    """Codex가 블렌더로 만든 FBX 다섯 개를 /Game/FOB/Codex로 가져온다."""
    import unreal
    import fob_level
    import fob_textures as t
    for file in sorted((t.WORK / "meshes").glob("SM_FOB_*.fbx")):
        path = f"{t.ROOT}/Codex/{file.stem}"
        if t.render.assets.does_asset_exist(path):
            continue
        bring(file, f"{t.ROOT}/Codex")
        mesh = unreal.load_asset(path)
        if mesh is None:
            raise RuntimeError(f"could not import {file}")
        for slot, entry in enumerate(mesh.static_materials):
            look = PAINT[str(entry.material_slot_name).removeprefix("FOB_")]
            mesh.set_material(slot, fob_level.material(look) if isinstance(look, str) else t.render.material(f"M_FOB_{str(entry.material_slot_name)[4:].title()}", *look))
        t.render.assets.save_loaded_asset(mesh)


def main():
    import unreal
    import fob_textures as t
    parents = masters()
    for name, (group, *_) in ASSETS.items():
        folder = f"{ROOT}/{group}/{name}"
        if meshes(name):
            if group in SMALL:
                for kind in t.MAPS:
                    t.cap(unreal.load_asset(f"{folder}/T_{name}_{kind}"), 1024)
            tune(unreal.load_asset(f"{folder}/MI_{name}"), name)
            continue
        look = t.create(f"MI_{name}", unreal.MaterialInstanceConstant, unreal.MaterialInstanceConstantFactoryNew(), folder)
        t.lib.set_material_instance_parent(look, parents["Plant" if group == "Plant" else "Scan"])
        for kind, settings in t.MAPS.items():
            if group == "Plant" and kind == "BC":  # 멀어질수록 가는 풀이 사라지지 않게 밉맵의 투명도를 보정한다
                settings = {**settings, "do_scale_mips_for_alpha_coverage": True, "alpha_coverage_thresholds": unreal.Vector4(0, 0, 0, .35)}
            texture = t.bring(SOURCE / name / f"T_{name}_{kind}.png", folder, max_texture_size=1024 if group in SMALL else 0, **settings)
            t.lib.set_material_instance_texture_parameter_value(look, kind, texture)
        tune(look, name)
        for file in sorted((SOURCE / name).glob("SM_*.fbx")):
            bring(file, folder, name not in PACKS)
        if name in PACKS:
            pieces = [p.split(".")[0] for p in t.render.assets.list_assets(folder) if isinstance(unreal.load_asset(p), unreal.StaticMesh)]
            for i, path in enumerate(sorted(pieces)):
                t.render.assets.rename_asset(path, f"{folder}/SM_{name}_{i:02d}")
        if not meshes(name):
            raise RuntimeError(f"could not import {name}")
        for path in meshes(name):
            mesh = unreal.load_asset(path)
            for slot in range(len(mesh.static_materials)):
                mesh.set_material(slot, look)
            nanite = mesh.get_editor_property("nanite_settings")
            nanite.set_editor_property("enabled", True)
            if group == "Plant":
                nanite.set_editor_property("shape_preservation", unreal.NaniteShapePreservation.PRESERVE_AREA)  # 멀리서 풀이 성기어지지 않게
            unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem).set_nanite_settings(mesh, nanite, True)
            t.render.assets.save_loaded_asset(mesh)
        unreal.log(f"FOB_MEGASCANS {name}: {len(meshes(name))}")


if __name__ == "__main__":
    main()
