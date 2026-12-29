"""seld/output/demo/plan.json대로 숲 공터 맵 L_Clearing에서 촬영한다. 맵이 없으면 먼저 만든다.

나무와 바닥은 Poly Haven의 CC0 자료(fir_sapling_medium, forest_floor)다.

DroneSim의 다른 맵과 같은 도구를 쓰려고 render.py의 함수를 가져온다.
"""
import math
import random
from pathlib import Path

import unreal

import render

MAP = "/Game/Maps/L_Clearing"
SOURCE = Path("D:/datasets/PolyHaven")
CLEARING, EDGE, TREES = 22, 160, 900  # 공터 반지름(m), 숲 바깥 반지름(m), 나무 수


def bring(path, folder):
    """파일을 가져와 만들어진 애셋 경로를 돌려준다."""
    task = unreal.AssetImportTask()
    task.set_editor_property("filename", str(path))
    task.set_editor_property("destination_path", folder)
    task.set_editor_property("automated", True)
    task.set_editor_property("save", True)
    task.set_editor_property("replace_existing", True)
    unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
    return [str(p) for p in render.assets.list_assets(folder, recursive=True)]


def ground():
    """바닥 사진 세 장(색, 요철, 거칠기)으로 만든 재질. 한 장이 3m를 덮는다."""
    path = "/Game/Materials/M_ForestFloor"
    if render.assets.does_asset_exist(path):
        return render.assets.load_asset(path)
    for name in ("diff", "nor_dx", "rough"):
        bring(SOURCE / "forest_floor" / f"forest_floor_{name}_2k.jpg", "/Game/Forest/Floor")
    lib = unreal.MaterialEditingLibrary
    mat = unreal.AssetToolsHelpers.get_asset_tools().create_asset(
        "M_ForestFloor", "/Game/Materials", unreal.Material, unreal.MaterialFactoryNew())
    tile = lib.create_material_expression(mat, unreal.MaterialExpressionTextureCoordinate, -700, 0)
    tile.set_editor_property("u_tiling", 2000 / 3)
    tile.set_editor_property("v_tiling", 2000 / 3)
    kinds = {"diff": (unreal.MaterialSamplerType.SAMPLERTYPE_COLOR, "RGB", unreal.MaterialProperty.MP_BASE_COLOR),
             "nor_dx": (unreal.MaterialSamplerType.SAMPLERTYPE_NORMAL, "RGB", unreal.MaterialProperty.MP_NORMAL),
             "rough": (unreal.MaterialSamplerType.SAMPLERTYPE_LINEAR_COLOR, "R", unreal.MaterialProperty.MP_ROUGHNESS)}
    for row, (name, (sampler, pin, target)) in enumerate(kinds.items()):
        texture = render.assets.load_asset(f"/Game/Forest/Floor/forest_floor_{name}_2k")
        texture.set_editor_property("srgb", name == "diff")
        if name == "nor_dx":
            texture.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_NORMALMAP)
        render.assets.save_loaded_asset(texture)
        node = lib.create_material_expression(mat, unreal.MaterialExpressionTextureSample, -400, 300 * row)
        node.set_editor_property("texture", texture)
        node.set_editor_property("sampler_type", sampler)
        lib.connect_material_expressions(tile, "", node, "UVs")
        if name == "diff":  # 사진 그대로는 한낮 햇빛에서 너무 밝다
            dim = lib.create_material_expression(mat, unreal.MaterialExpressionMultiply, -150, 0)
            dim.set_editor_property("const_b", 0.35)
            lib.connect_material_expressions(node, pin, dim, "A")
            node, pin = dim, ""
        lib.connect_material_property(node, pin, target)
    lib.recompile_material(mat)
    render.assets.save_loaded_asset(mat)
    return mat


def needles():
    """원본의 반투명 재질은 장면 촬영에서 빠져서, 잎 모양대로 잘라내는 재질로 바꾼다."""
    path = "/Game/Materials/M_FirNeedles"
    if render.assets.does_asset_exist(path):
        return render.assets.load_asset(path)
    bring(SOURCE / "fir_sapling_medium" / "twigs_alpha_1k.png", "/Game/Forest/Needles")
    bring(SOURCE / "fir_sapling_medium" / "textures" / "fir_sapling_medium_twigs_diff_1k.jpg", "/Game/Forest/Needles")
    lib = unreal.MaterialEditingLibrary
    mat = unreal.AssetToolsHelpers.get_asset_tools().create_asset(
        "M_FirNeedles", "/Game/Materials", unreal.Material, unreal.MaterialFactoryNew())
    mat.set_editor_property("blend_mode", unreal.BlendMode.BLEND_MASKED)
    mat.set_editor_property("two_sided", True)
    alpha = render.assets.load_asset("/Game/Forest/Needles/twigs_alpha_1k")
    alpha.set_editor_property("srgb", False)
    render.assets.save_loaded_asset(alpha)
    for row, (texture, sampler, pin, target) in enumerate((
            (render.assets.load_asset("/Game/Forest/Needles/fir_sapling_medium_twigs_diff_1k"),
             unreal.MaterialSamplerType.SAMPLERTYPE_COLOR, "RGB", unreal.MaterialProperty.MP_BASE_COLOR),
            (alpha, unreal.MaterialSamplerType.SAMPLERTYPE_LINEAR_COLOR, "R", unreal.MaterialProperty.MP_OPACITY_MASK))):
        node = lib.create_material_expression(mat, unreal.MaterialExpressionTextureSample, -400, 300 * row)
        node.set_editor_property("texture", texture)
        node.set_editor_property("sampler_type", sampler)
        lib.connect_material_property(node, pin, target)
    rough = lib.create_material_expression(mat, unreal.MaterialExpressionConstant, -400, 600)
    rough.set_editor_property("r", 0.8)
    lib.connect_material_property(rough, "", unreal.MaterialProperty.MP_ROUGHNESS)
    lib.recompile_material(mat)
    render.assets.save_loaded_asset(mat)
    return mat


def fir_meshes():
    folder = "/Game/Forest/Fir"
    found = bring(SOURCE / "fir_sapling_medium" / "fir_sapling_medium_1k.gltf", folder) \
        if not render.assets.does_directory_exist(folder) else render.assets.list_assets(folder, recursive=True)
    meshes = [m for m in map(render.assets.load_asset, found) if isinstance(m, unreal.StaticMesh)]
    for mesh in meshes:
        for slot, entry in enumerate(mesh.static_materials):
            if "twigs" in str(entry.material_slot_name):
                mesh.set_material(slot, needles())
        # 한 장씩 찍으면 Nanite가 정밀한 모양을 불러올 시간이 없어, 처음부터 전부 메모리에 둔다
        detail = mesh.get_editor_property("nanite_settings")
        detail.set_editor_property("target_minimum_residency_in_kb", 1 << 20)
        unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem).set_nanite_settings(mesh, detail, True)
        render.assets.save_loaded_asset(mesh)
        box = mesh.get_bounding_box()
        unreal.log(f"FIR {mesh.get_name()} {box.min} {box.max} tri {mesh.get_num_triangles(0)}")
    return meshes


def build(parts):
    render.build(parts, MAP, ground())
    meshes = [m for m in fir_meshes() if m.get_bounding_box().max.z - m.get_bounding_box().min.z > 300]
    if not meshes:
        raise RuntimeError("no tree meshes were imported")
    rng = random.Random(7)
    for i in range(TREES):
        far = math.sqrt(rng.uniform(CLEARING ** 2, EDGE ** 2))
        angle = rng.uniform(0, 2 * math.pi)
        mesh = rng.choice(meshes)
        box = mesh.get_bounding_box()
        size = rng.uniform(0.8, 1.6)
        middle = (box.min + box.max) * 0.5 * size
        yaw = rng.uniform(0, 360)
        c, s = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
        # 한 파일에 여러 그루가 나란히 들어 있어, 각 나무의 중심을 심을 자리로 옮긴다
        x = 100 * far * math.cos(angle) - (c * middle.x - s * middle.y)
        y = 100 * far * math.sin(angle) - (s * middle.x + c * middle.y)
        tree = render.spawn(unreal.StaticMeshActor, f"Fir_{i}", (x, y, -box.min.z * size), (0, yaw, 0))
        tree.static_mesh_component.set_static_mesh(mesh)
        tree.set_actor_scale3d(unreal.Vector(size, size, size))
    render.levels.save_current_level()
    unreal.log(f"FOREST_DONE {len(meshes)} meshes")


if __name__ == "__main__":
    render.main(Path(__file__).resolve().parents[3] / "seld" / "output" / "demo", MAP, build)
