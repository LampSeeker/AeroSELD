"""seld/output/ptz/plan.json대로 장면을 만들고 촬영한다. 맵이 이미 있으면 그대로 불러온다."""
import json
from pathlib import Path

import unreal

MAP = "/Game/Maps/L_Airfield"
OUT = Path(__file__).resolve().parents[3] / "seld" / "output" / "ptz"
CHECK_EVERY = 10

actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
levels = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
assets = unreal.get_editor_subsystem(unreal.EditorAssetSubsystem)


def material(name, color, roughness=0.9):
    path = f"/Game/Materials/{name}"
    if assets.does_asset_exist(path):
        return assets.load_asset(path)
    lib = unreal.MaterialEditingLibrary
    mat = unreal.AssetToolsHelpers.get_asset_tools().create_asset(
        name, "/Game/Materials", unreal.Material, unreal.MaterialFactoryNew())
    base = lib.create_material_expression(mat, unreal.MaterialExpressionConstant3Vector, -300, 0)
    base.set_editor_property("constant", unreal.LinearColor(*color, 1))
    lib.connect_material_property(base, "", unreal.MaterialProperty.MP_BASE_COLOR)
    rough = lib.create_material_expression(mat, unreal.MaterialExpressionConstant, -300, 200)
    rough.set_editor_property("r", roughness)
    lib.connect_material_property(rough, "", unreal.MaterialProperty.MP_ROUGHNESS)
    lib.recompile_material(mat)
    assets.save_loaded_asset(mat)
    return mat


def spawn(cls, label, location=(0, 0, 0), rotation=(0, 0, 0)):
    pitch, yaw, roll = rotation
    actor = actors.spawn_actor_from_class(
        cls, unreal.Vector(*location), unreal.Rotator(pitch=pitch, yaw=yaw, roll=roll))
    actor.set_actor_label(label)
    return actor


def shape(label, mesh, location, size, mat, yaw=0, movable=False):
    """size는 cm. 엔진 기본 도형은 한 변이 100cm."""
    actor = spawn(unreal.StaticMeshActor, label, location, (0, yaw, 0))
    comp = actor.static_mesh_component
    if movable:
        comp.set_mobility(unreal.ComponentMobility.MOVABLE)
    comp.set_static_mesh(unreal.load_asset(f"/Engine/BasicShapes/{mesh}"))
    comp.set_material(0, mat)
    actor.set_actor_scale3d(unreal.Vector(*(s / 100 for s in size)))
    return actor


def build(parts, path=MAP, floor=None):
    if not levels.new_level(path):
        raise RuntimeError(f"could not create {path}")
    sun = spawn(unreal.DirectionalLight, "Sun", (0, 0, 1000), (-40, 130, 0)).light_component
    sun.set_mobility(unreal.ComponentMobility.MOVABLE)
    sun.set_editor_property("atmosphere_sun_light", True)
    spawn(unreal.SkyAtmosphere, "SkyAtmosphere")
    spawn(unreal.ExponentialHeightFog, "Fog")
    sky = spawn(unreal.SkyLight, "SkyLight", (0, 0, 1000)).light_component
    sky.set_mobility(unreal.ComponentMobility.MOVABLE)
    sky.set_editor_property("real_time_capture", True)
    shape("Ground", "Plane", (0, 0, 0), (200000, 200000, 100), floor or material("M_Grass", (0.06, 0.10, 0.03)))
    if floor is None:
        shape("Runway", "Plane", (0, 0, 1), (100000, 3000, 100), material("M_Asphalt", (0.04, 0.04, 0.045)))
    dark = material("M_Drone", (0.03, 0.03, 0.035), 0.5)
    drone = None
    for i, part in enumerate(parts):
        x, y, z = (100 * v for v in part["center"])
        # Python은 y가 왼쪽, 언리얼은 y가 오른쪽이라 y와 yaw 부호를 뒤집는다
        actor = shape(f"Drone_{i}", part["shape"], (x, -y, z), [100 * s for s in part["size"]],
                      dark, -part["yaw"], movable=True)
        if drone is None:
            drone = spawn(unreal.TargetPoint, "Drone")
            drone.root_component.set_mobility(unreal.ComponentMobility.MOVABLE)
        rule = unreal.AttachmentRule.KEEP_WORLD
        actor.attach_to_actor(drone, "", rule, rule, rule)
    spawn(unreal.SceneCapture2D, "PTZ")
    levels.save_current_level()


def main(out=OUT, path=MAP, make=build):
    plan = json.loads((out / "plan.json").read_text())
    if assets.does_asset_exist(path):
        levels.load_level(path)
    else:
        make(plan["parts"])
    found = {a.get_actor_label(): a for a in actors.get_all_level_actors()}
    drone, camera = found["Drone"], found["PTZ"]
    parts = [a for name, a in found.items() if name.startswith("Drone_")]

    world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
    target = unreal.RenderingLibrary.create_render_target2d(
        world, plan["width"], plan["height"], unreal.TextureRenderTargetFormat.RTF_RGBA8_SRGB)
    cap = camera.capture_component2d
    cap.set_editor_property("texture_target", target)
    cap.set_editor_property("fov_angle", plan["fov"])
    cap.set_editor_property("capture_source", unreal.SceneCaptureSource.SCS_FINAL_COLOR_LDR)
    cap.set_editor_property("capture_every_frame", False)
    cap.set_editor_property("capture_on_movement", False)

    def shoot(folder, name):
        cap.capture_scene()
        unreal.RenderingLibrary.export_render_target(world, target, str(out / folder), name)

    height = plan["camera_height"]
    for i, frame in enumerate(plan["frames"]):
        x, y, z = frame["drone"]
        drone.set_actor_location_and_rotation(
            unreal.Vector(100 * x, -100 * y, 100 * (z + height)),
            unreal.Rotator(pitch=0, yaw=-frame["drone_yaw"], roll=0), False, True)
        camera.set_actor_location_and_rotation(
            unreal.Vector(0, 0, 100 * height),
            unreal.Rotator(pitch=frame["el"], yaw=-frame["az"], roll=0), False, True)
        shoot("images", frame["image"])
        if i % CHECK_EVERY == 0:
            for part in parts:
                part.static_mesh_component.set_visibility(False)
            shoot("background", frame["image"])
            for part in parts:
                part.static_mesh_component.set_visibility(True)
    unreal.log(f"RENDER_DONE {len(plan['frames'])}")


if __name__ == "__main__":
    main()
