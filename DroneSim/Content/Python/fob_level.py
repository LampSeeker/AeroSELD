"""L_MountainFOB의 지형, 기지 블록아웃, 조명을 만든다. 기지 배치는 fob_layout_spec.json, 지형과 도로는 Tools/fob_terrain.py가 만든 plan.json을 따른다.

단계마다 자기가 만든 액터에 꼬리표를 달고, 다시 실행하면 그 액터만 새로 만든다. 손으로 놓은 액터는 건드리지 않는다.
"""
import json
import math
import shutil
from pathlib import Path
from xml.sax.saxutils import quoteattr

import unreal

import fob_layout
import fob_textures
import render

MAP = "/Game/FOB/Maps/L_MountainFOB"
TERRAIN = fob_textures.WORK / "terrain"
SKY = "/Game/FOB/Sky/overcast_soil_puresky_4k"
SKY_NITS, SKY_FILL = 2100, 5400  # 사진 값 1을 몇 nit로 볼지: 보이는 하늘, 그늘을 채우는 빛
CAMERA = {"camera_iso": 100, "camera_shutter_speed": 60, "depth_of_field_fstop": 8}  # 해 질 녘 숲의 실제 카메라 값. EV100 11.9


def plan():
    return json.loads((TERRAIN / "plan.json").read_text(encoding="utf-8"))


def tidy(stage):
    """이 단계가 전에 만든 액터를 지운다."""
    for actor in render.actors.get_all_level_actors():
        if actor.actor_has_tag(f"fob_{stage}"):
            render.actors.destroy_actor(actor)


def mark(actor, stage, folder, *tags):
    actor.set_editor_property("tags", [*actor.get_editor_property("tags"), f"fob_{stage}", *tags])
    actor.set_folder_path(f"FOB/{folder}")
    return actor


def material(name):
    return unreal.load_asset(f"{fob_textures.ROOT}/Materials/MI_FOB_{name}")


def ground(p):
    """지형. 파이썬에는 Landscape를 만드는 함수가 없어 Datasmith의 높이맵 가져오기를 빌려 쓴다."""
    tidy("ground")
    path = f"{fob_textures.ROOT}/Materials/MI_FOB_Landscape"
    clamp, maps = {"address_x": unreal.TextureAddress.TA_CLAMP, "address_y": unreal.TextureAddress.TA_CLAMP}, fob_textures.MAPS
    site, base, bumps = (fob_textures.bring(TERRAIN / f"T_FOB_{name}.png", f"{fob_textures.ROOT}/Landscape", **maps[kind], **clamp)
                         for name, kind in (("SiteMask", "ORM"), ("BaseMask", "ORM"), ("BaseMask_N", "N")))
    made, new = fob_textures.instance("MI_FOB_Landscape", fob_textures.landscape(site, p["mask_m"], base, bumps, p["detail_m"]))  # 마스크의 폭이 재질에 새겨져 있어 매번 다시 짠다
    if new:
        render.assets.save_loaded_asset(made)
        fob_textures.main()  # 방금 만든 지형 재질에도 받은 텍스처를 끼운다

    scene = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_saved_dir()) + "MountainFOB.udatasmith"
    with open(scene, "w", encoding="utf-8") as file:
        file.write(f"""<DatasmithUnrealScene>
<Version>0.24</Version><Host>AeroSELD</Host>
<Landscape name="MountainFOB" label="Landscape_MountainFOB" layer="FOB">
<Transform tx="0" ty="0" tz="{p['z_middle'] * 100}" sx="100" sy="100" sz="{p['z_scale']}" qx="0" qy="0" qz="0" qw="1"/>
<Heightmap value={quoteattr(str(TERRAIN / 'HM_MountainFOB.png'))}/>
</Landscape>
</DatasmithUnrealScene>""")
    source = unreal.DatasmithSceneElement.construct_datasmith_scene_from_file(scene)
    options = source.get_options(unreal.DatasmithImportOptions)
    base = options.get_editor_property("base_options")
    base.set_editor_property("scene_handling", unreal.DatasmithImportScene.CURRENT_LEVEL)
    options.set_editor_property("base_options", base)
    folder = f"{fob_textures.ROOT}/DatasmithTemp"
    if not source.import_scene(folder).import_succeed:
        raise RuntimeError("Datasmith could not import the height map")
    land = next(a for a in render.actors.get_all_level_actors() if isinstance(a, unreal.Landscape))
    rule = unreal.DetachmentRule.KEEP_WORLD
    land.detach_from_actor(rule, rule, rule)
    land.set_actor_scale3d(unreal.Vector(100, 100, p["z_scale"]))
    land.set_actor_label("Landscape_MountainFOB")
    land.root_component.set_editor_property("asset_user_data", [])  # Datasmith 없이도 맵이 열리도록
    land.root_component.set_editor_property("asset_user_data_editor_only", [])
    land.set_editor_property("landscape_material", unreal.load_asset(path))
    mark(land, "ground", "Terrain")
    # 지형 끝과 같은 높이로 이어지는 들판. 능선 너머를 내려다봐도 허공이 보이지 않는다
    plain = mark(render.spawn(unreal.StaticMeshActor, "SM_OuterPlain", (0, 0, 100 * p["floor_m"] - 20)), "ground", "Terrain")
    part = plain.static_mesh_component
    part.set_static_mesh(unreal.load_asset("/Engine/BasicShapes/Plane"))
    part.set_material(0, made)
    part.set_editor_property("cast_shadow", False)
    plain.set_actor_scale3d(unreal.Vector(10000, 10000, 1))
    for actor in render.actors.get_all_level_actors():
        if isinstance(actor, unreal.DatasmithSceneActor):
            render.actors.destroy_actor(actor)
    render.assets.delete_directory(folder)


def spline(name, points, tag, closed=False, sharp=False):
    """points는 m. PCG 그래프가 tag로 찾는다."""
    actor = render.spawn(unreal.Actor, name)
    data = unreal.get_engine_subsystem(unreal.SubobjectDataSubsystem)
    root = data.k2_gather_subobject_data_for_instance(actor)[0]
    data.add_new_subobject(unreal.AddNewSubobjectParams(parent_handle=root, new_class=unreal.SplineComponent))
    line = actor.get_component_by_class(unreal.SplineComponent)
    world = unreal.SplineCoordinateSpace.WORLD
    line.set_spline_points([unreal.Vector(100 * x, 100 * y, 100 * z) for x, y, z in points], world, True)
    if sharp:
        for i in range(len(points)):
            line.set_spline_point_type(i, unreal.SplinePointType.LINEAR, True)
    line.set_closed_loop(closed, True)
    return mark(actor, "guides", "Guides", tag)


def guides(p):
    """숲 제외 구역, 방벽, 1km 부지 경계."""
    tidy("guides")
    half = p["site_m"] / 2
    spline("Guide_Site_1km", [(-half, -half, 0), (half, -half, 0), (half, half, 0), (-half, half, 0)], "FOB_Site", True, True)
    spline("Guide_Clear_Base", [(*q, 0) for q in fob_layout.grow(fob_layout.OUTLINE, CLEARING)], "FOB_Clear", True, True)
    x, y, r = p["helipad"]
    spline("Guide_Clear_Helipad", [(x + dx * (r + 8), y + dy * (r + 8), 0) for dx, dy in ((1, 0), (.7, .7), (0, 1), (-.7, .7), (-1, 0), (-.7, -.7), (0, -1), (.7, -.7))], "FOB_Clear", True)
    for i, (x, y, r) in enumerate(fob_layout.SPEC["clearings"]):
        spline(f"Guide_Clearing_{i}", [(x + r * math.cos(a * math.pi / 4), y + r * math.sin(a * math.pi / 4), 0) for a in range(8)], "FOB_Clear", True)
    for name, road in p["roads"].items():
        spline(f"Guide_Road_{name}", road["points"], "FOB_Road")
    for i, side in enumerate(fob_layout.SPEC["fence"]):
        tag, panel = FENCES[side["kind"]]
        for j, (a, b) in enumerate(zip(side["points"], side["points"][1:])):  # 첫 장과 끝 장의 가운데를 잇는다. 길이를 판 폭의 배수로 맞춰야 틈이 없다
            long = math.dist(a, b)
            t = .5 - ((math.ceil(long / panel - .1) - 1) * panel + .01) / 2 / long
            spline(f"Guide_Fence_{i}_{j}", [(a[0] + k * (b[0] - a[0]), a[1] + k * (b[1] - a[1]), 0) for k in (t, 1 - t)], tag, False, True)


CLEARING = 12  # 방벽 밖으로 나무를 비우는 거리(m)
FENCES = {"concrete": ("FOB_Wall", 1.51), "mesh": ("FOB_Fence", 3.06)}  # 외곽 종류: PCG가 찾는 꼬리표, 한 장의 폭(m)
SKINS = {"Concrete": "BrushedConcrete", "Canvas": "OliveCanvas", "CamoNet": "CamoNet", "Burlap": "OliveCanvas",
         "Olive": "OlivePaintedSteel", "Steel": "GalvanizedSteel", "Wood": "WeatheredWood", "Rubber": "BlackRubber"}  # 부품의 재질 자리: 이 맵의 재질


def blockout(p):
    """fob_layout.py의 배치표대로 기지를 채운다."""
    tidy("blockout")
    skins = {slot: material(name) for slot, name in SKINS.items()}
    for zone, name, key, (x, y, z), yaw, size, look in fob_layout.props(p):
        path = fob_layout.MESHES[key][0]
        mesh = unreal.load_asset(path)
        if mesh is None:
            raise RuntimeError(f"missing mesh {path}")
        size = size if isinstance(size, tuple) else (size, size, size)
        lift = size[2] / 2 if path.startswith(fob_layout.SHAPES) else 0  # 엔진 도형은 기준점이 한가운데다
        actor = render.spawn(unreal.StaticMeshActor, f"SM_{zone}_{name}", (100 * x, 100 * y, 100 * (z + lift)), (0, yaw, 0))
        part = actor.static_mesh_component
        part.set_static_mesh(mesh)
        for slot, entry in enumerate(mesh.static_materials):
            if look:
                part.set_material(slot, material(look))
            elif key in fob_textures.WORN:
                part.set_material(slot, material(fob_textures.WORN[key][0]))
            elif "/Kit/" in path and str(entry.material_slot_name) in skins:
                part.set_material(slot, skins[str(entry.material_slot_name)])
        actor.set_actor_scale3d(unreal.Vector(*size))
        mark(actor, "blockout", f"Base/{zone}", f"zone_{zone}")


def solid(path):
    """보이는 모양 그대로 부딪히게 한다. 볼록한 덩어리 하나로는 막사나 벙커 안에 들어갈 수 없다."""
    mesh = unreal.load_asset(path)
    body = mesh.get_editor_property("body_setup")
    if body.get_editor_property("collision_trace_flag") != unreal.CollisionTraceFlag.CTF_USE_COMPLEX_AS_SIMPLE:
        body.set_editor_property("collision_trace_flag", unreal.CollisionTraceFlag.CTF_USE_COMPLEX_AS_SIMPLE)
        render.assets.save_loaded_asset(mesh)


def hull(path):
    """안이 찬 바위와 벽은 면마다 재지 않고 볼록한 덩어리 하나로 부딪힌다."""
    mesh = unreal.load_asset(path)
    body = mesh.get_editor_property("body_setup")
    if body.get_editor_property("collision_trace_flag") == unreal.CollisionTraceFlag.CTF_USE_SIMPLE_AS_COMPLEX:
        return
    tool = unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem)
    tool.remove_collisions(mesh)
    if tool.add_simple_collisions(mesh, unreal.ScriptCollisionShapeType.NDOP26) < 0:
        raise RuntimeError(f"no collision hull for {path}")
    mesh.get_editor_property("body_setup").set_editor_property("collision_trace_flag", unreal.CollisionTraceFlag.CTF_USE_SIMPLE_AS_COMPLEX)
    render.assets.save_loaded_asset(mesh)


def walk(p):
    """플레이를 누르면 정문 앞 길에서 1인칭으로 걷는다. 캐릭터는 엔진의 1인칭 템플릿이고, 이 맵에만 쓴다."""
    tidy("walk")
    templates = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.engine_dir())).parent / "Templates"
    content = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_content_dir()))
    for source, name in (("TP_FirstPersonBP/Content/FirstPerson", "FirstPerson"), ("TemplateResources/High/Characters/Content", "Characters"),
                         ("TemplateResources/High/Input/Content", "Input")):
        if not (content / name).exists():
            shutil.copytree(templates / source, content / name, ignore=shutil.ignore_patterns("Lvl_*"))
    unreal.AssetRegistryHelpers.get_asset_registry().scan_paths_synchronous(["/Game/FirstPerson", "/Game/Characters", "/Game/Input"], True)
    mode = unreal.load_class(None, "/Game/FirstPerson/Blueprints/BP_FirstPersonGameMode.BP_FirstPersonGameMode_C")
    unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world().get_world_settings().set_editor_property("default_game_mode", mode)
    for key in ("bunker", "radar_base", "tent", "tower", "container", "generator", "mast"):
        solid(fob_layout.MESHES[key][0])
    for actor in render.actors.get_all_level_actors():  # 위장막 밑과 차단기 옆으로 지나갈 수 있게 한다
        if isinstance(actor, unreal.StaticMeshActor) and actor.static_mesh_component.static_mesh.get_name() in ("SM_CamoNet_L", "SM_CamoNet_S", "SM_BoomGate"):
            actor.static_mesh_component.set_collision_profile_name("NoCollision")
    gate = fob_layout.SPEC["gates"]["southwest"]
    x, y = (a + 13 * b for a, b in zip(gate["at"], gate["out"]))
    yaw = math.degrees(math.atan2(-gate["out"][1], -gate["out"][0]))
    mark(render.spawn(unreal.PlayerStart, "PlayerStart_Gate", (100 * x, 100 * y, 100 * ground_at(x, y) + 120), (0, yaw, 0)), "walk", "Guides")


def not_land():
    return [a for a in render.actors.get_all_level_actors() if not isinstance(a, unreal.Landscape)]


def ground_at(x, y, others=None):
    """지형의 높이(m). 여러 번 잴 때는 not_land()를 한 번만 불러 others로 넘긴다."""
    others = others or not_land()
    hit = unreal.SystemLibrary.line_trace_single(unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world(), unreal.Vector(100 * x, 100 * y, 60000),
                                                 unreal.Vector(100 * x, 100 * y, -10000), unreal.TraceTypeQuery.ECC_VISIBILITY, False, others, unreal.DrawDebugTrace.NONE, True)
    return hit.to_tuple()[4].z / 100 if hit else -999


def light(p):
    """비 갠 뒤의 골든아워. 낮고 따뜻한 해가 비껴 들고, 먼 골짜기에만 안개가 낀다."""
    tidy("light")
    movable = unreal.ComponentMobility.MOVABLE

    def add(kind, name, location=(0, 0, 0), rotation=(0, 0, 0)):
        return mark(render.spawn(kind, name, location, rotation), "light", "Lighting")

    sun = add(unreal.DirectionalLight, "Sun", (0, 0, 30000), (-15, -56, 0)).light_component
    sun.set_mobility(movable)
    sun.set_editor_properties({
        "intensity": 40000, "atmosphere_sun_light": False, "light_source_angle": .7, "use_temperature": True, "temperature": 4200,
        "volumetric_scattering_intensity": .5, "dynamic_shadow_distance_movable_light": 60000,
        "contact_shadow_length": .04, "contact_shadow_length_in_ws": False})
    # 흐린 하늘 사진 한 장을 돔과 SkyLight에 함께 쓴다. 볼류메트릭 구름은 저해상도로 합성돼 나무 둘레에 흰 테두리를 남겼다
    dome = add(unreal.StaticMeshActor, "OvercastSky")
    part = dome.static_mesh_component
    part.set_mobility(movable)
    part.set_static_mesh(unreal.load_asset("/Engine/BasicShapes/Sphere"))
    part.set_material(0, fob_textures.sky(unreal.load_asset(SKY), SKY_NITS))
    part.set_editor_property("cast_shadow", False)
    part.set_collision_profile_name("NoCollision")  # set_collision_enabled는 맵을 다시 열면 되돌아온다
    dome.set_actor_scale3d(unreal.Vector(24000, 24000, 24000))  # 반지름 12km. 안개가 끝나는 거리보다 멀어야 하늘에 안개가 덧칠되지 않는다
    sky = add(unreal.SkyLight, "SkyLight", (0, 0, 30000)).light_component
    sky.set_mobility(movable)
    # 실시간 하늘 캡처는 SceneCapture2D(PTZ 촬영) 화면에서 갱신되지 않아 그늘이 검게 나온다. 그래서 큐브맵을 지정한다
    sky.set_editor_properties({
        "source_type": unreal.SkyLightSourceType.SLS_SPECIFIED_CUBEMAP, "cubemap": unreal.load_asset(SKY), "cubemap_resolution": 256,
        "intensity": SKY_FILL, "light_color": unreal.Color(r=226, g=233, b=255), "volumetric_scattering_intensity": .4})
    fog = add(unreal.ExponentialHeightFog, "ValleyFog", (0, 0, 1000)).component
    fog.set_editor_properties({
        "fog_density": .006, "fog_height_falloff": .05, "second_fog_data": unreal.ExponentialHeightFogData(fog_density=.008, fog_height_falloff=.006),
        "fog_inscattering_luminance": unreal.LinearColor(1250, 1020, 880, 1), "fog_max_opacity": .85, "start_distance": 22000,
        "fog_cutoff_distance": 950000,  # 하늘 돔은 사진 그대로 두고, 지형 밖의 들판은 끝까지 안개에 잠기게 한다
        # StartDistance는 볼류메트릭 안개에 듣지 않아 시작 거리를 따로 준다
        "enable_volumetric_fog": True, "volumetric_fog_start_distance": 18000, "volumetric_fog_distance": 60000,
        "volumetric_fog_scattering_distribution": .3, "volumetric_fog_extinction_scale": .5})
    view = add(unreal.PostProcessVolume, "PPV_Global")
    view.set_editor_property("unbound", True)
    settings = view.get_editor_property("settings")
    for key, value in {"auto_exposure_method": unreal.AutoExposureMethod.AEM_MANUAL, "auto_exposure_apply_physical_camera_exposure": True, **CAMERA,
                       "auto_exposure_bias": 0, "white_temp": 6300,
                       # 물웅덩이에 하늘만 비치면 흰 구멍처럼 보인다. 둘레의 나무와 벽도 비치게 한다
                       "reflection_method": unreal.ReflectionMethod.SCREEN_SPACE, "screen_space_reflection_intensity": 100,
                       "screen_space_reflection_quality": 80, "screen_space_reflection_max_roughness": .5, "vignette_intensity": .25, "bloom_intensity": .25,
                       "ambient_occlusion_intensity": .95, "ambient_occlusion_radius": 160, "ambient_occlusion_radius_in_ws": True,
                       "ambient_occlusion_power": 2.2, "ambient_occlusion_quality": 100, "ambient_occlusion_fade_distance": 40000,
                       # UE의 기본 필름 곡선이 ACES다. 기울기만 조금 세운다
                       "film_slope": .9, "film_toe": .55, "film_shoulder": .26,
                       "color_saturation": unreal.Vector4(.92, .92, .92, 1), "color_contrast": unreal.Vector4(1.1, 1.1, 1.1, 1),
                       "color_gain": unreal.Vector4(1.01, 1, .99, 1)}.items():
        settings.set_editor_property("override_" + key, True)
        settings.set_editor_property(key, value)
    view.set_editor_property("settings", settings)
