"""L_MountainFOB을 처음부터 끝까지 만들고, 검사하고, 다섯 장을 찍는다.

1. python DroneSim/Tools/fob_reference.py (레퍼런스 조감도에서 배치 설계도 fob_layout_spec.json을 만든다)
   python DroneSim/Tools/fob_terrain.py (설계도에 맞춘 지형)
2. UnrealEditor.exe DroneSim.uproject -EnablePlugins=DatasmithImporter -ExecCmds="py fob_build.py" -RenderOffscreen -unattended

단계만 골라 다시 하려면 뒤에 이름을 붙인다: py fob_build.py light shots (ground guides blockout walk light acoustic pcg check shots)
Datasmith는 지형을 만드는 ground 단계에만 필요하다.
결과 요약은 DroneSim/Saved/fob/report.json, 사진은 같은 폴더에 둔다. 끝나면 에디터가 닫힌다.
"""
import json
import math
import sys
import time
import traceback

import unreal

import fob_acoustic
import fob_layout
import fob_level
import fob_megascans
import fob_pcg
import fob_textures
import render

STAGES = ["ground", "guides", "blockout", "walk", "light", "acoustic", "pcg", "check", "shots"]
OUT = fob_textures.WORK.parents[1] / "DroneSim" / "Saved" / "fob"
# 레퍼런스와 비슷한 자리. 위치(m), 방향(pitch, yaw), 화각
SEEN = fob_layout.SPEC["camera"]
VIEWS = {"aerial_weathered": (SEEN["at"], (SEEN["pitch"], SEEN["yaw"]), SEEN["fov"]),  # 레퍼런스 조감도에서 역산한 카메라
         "gate_weathered": ((-49, 42, 2.6), (4, -46), 70), "aerial_3km": ((-1150, 1900, 1250), (-39, -59), 75), "rim": ((-560, 330, 180), (-3, 150), 75), "ridge": ((190, 150, 95), (-20, -142), 55), "yard": ((-22, 10, 1.8), (6, -32), 80), "sensor": ((-20, 26, 6), (6, -140), 70)}
WAIT = 900  # PCG 생성을 기다리는 최대 시간(초)


def world():
    return unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()


def check(p, report):
    """땅 높이가 계획, 내보낸 격자와 맞는지, 비운 곳에 나무가 없는지, 바깥에는 가문비만 드문드문한지, 나무가 멈춰 있는지 잰다."""
    errors = []
    everything = render.actors.get_all_level_actors()
    others = fob_level.not_land()
    for x, y, z in p["checks"]:
        errors.append(abs(fob_level.ground_at(x, y, others) - z))
    report["height_error_m"] = max(errors)
    grid = json.loads((fob_textures.WORK.parent / "01_inventory" / "terrain_heightmap_3km.json").read_text(encoding="utf-8"))
    spots = [(row, column) for row in range(0, grid["rows"], 12) for column in range(0, grid["columns"], 12)]
    report["grid_error_m"] = max(abs(fob_level.ground_at(grid["x_min"] + column * grid["step_m"], grid["y_min"] + row * grid["step_m"], others)
                                     - grid["ground_z"][row][column]) for row, column in spots)
    cleared, inside, trees = fob_layout.grow(fob_layout.OUTLINE, fob_level.CLEARING - 4), 0, 0
    hx, hy, hr = p["helipad"]
    roads = [q for road in [*p["roads"].values(), *p["far_roads"].values()] for q in road["points"]]
    cells = {(int(q[0] // 20), int(q[1] // 20)): [] for q in roads}
    for q in roads:
        cells[int(q[0] // 20), int(q[1] // 20)].append(q)
    report["moving_trees"] = sum(fob_pcg.moving(v) for v in everything if isinstance(v, unreal.PCGVolume))
    inner = outer = strange = 0
    for volume in everything:
        if not isinstance(volume, unreal.PCGVolume):
            continue
        inside_base = volume.get_actor_label().endswith(("Perimeter", "Clutter"))  # 기지 안에도 일부러 놓는다
        for name, x, y in fob_pcg.spots(volume):
            far, spruce = math.hypot(x, y) > p["keep_m"] + 6, "Spruce" in name  # 원을 48각형으로 거르므로 모서리에서 몇 m 넘친다
            inner, outer, strange = inner + (spruce and not far), outer + (spruce and far), strange + (far and not spruce)
            if inside_base:
                continue
            near = (q for a in (-1, 0, 1) for b in (-1, 0, 1) for q in cells.get((int(x // 20) + a, int(y // 20) + b), ()))
            trees += 1
            inside += fob_layout.within(x, y, cleared) or (x - hx) ** 2 + (y - hy) ** 2 < hr ** 2 or \
                any((x - q[0]) ** 2 + (y - q[1]) ** 2 < 16 for q in near)
    core = math.pi * p["keep_m"] ** 2
    report.update(outer_spruce=outer, outer_share=round(outer / (p["size_m"] ** 2 - core) / (inner / core), 3), outer_not_spruce=strange, scattered=trees, scattered_in_cleared_area=inside, acoustic_ok=fob_acoustic.check(report))


def shots():
    """여러 번 찍어 구름, 안개, Nanite가 자리 잡은 마지막 장을 남긴다."""
    target = unreal.RenderingLibrary.create_render_target2d(world(), 1600, 900, unreal.TextureRenderTargetFormat.RTF_RGBA8_SRGB)
    camera = render.spawn(unreal.SceneCapture2D, "FOB_ShotCamera")
    cap = camera.capture_component2d
    cap.set_editor_properties({"texture_target": target, "capture_source": unreal.SceneCaptureSource.SCS_FINAL_COLOR_LDR,
                               "capture_every_frame": False, "capture_on_movement": False, "always_persist_rendering_state": True,
                               # 멀리 있는 나무(Nanite 복셀)는 점으로 흩뿌려 그려서, 여러 프레임을 겹쳐야 매끈해진다
                               "show_flag_settings": [unreal.EngineShowFlagsSetting("TemporalAA", True), unreal.EngineShowFlagsSetting("AntiAliasing", True)]})
    try:
        for name, (where, (pitch, yaw), fov) in VIEWS.items():
            camera.set_actor_location_and_rotation(unreal.Vector(*(100 * v for v in where)), unreal.Rotator(pitch=pitch, yaw=yaw, roll=0), False, True)
            cap.set_editor_property("fov_angle", fov)
            cap.capture_scene()
            unreal.AutomationLibrary.finish_loading_before_screenshot()  # 셰이더가 덜 끝나면 나무가 빨갛게, 풀이 하얗게 찍힌다
            for _ in range(90):
                cap.capture_scene()
                yield
            unreal.RenderingLibrary.export_render_target(world(), target, str(OUT), f"{name}.png")
    finally:
        render.actors.destroy_actor(camera)


def build(stages, report):
    p = fob_level.plan()
    fob_textures.main()
    fob_megascans.main()
    fob_textures.worn()
    fob_megascans.codex()
    if render.assets.does_asset_exist(fob_level.MAP):
        render.levels.load_level(fob_level.MAP)
    elif not render.levels.new_level(fob_level.MAP):
        raise RuntimeError(f"could not create {fob_level.MAP}")
    yield
    for stage in STAGES:
        if stage not in stages:
            continue
        began = time.time()
        if stage == "pcg":
            parts = fob_pcg.place(p)
            yield
            waiting = parts
            while waiting:
                busy = [c for c in waiting if c.get_editor_property("generation_in_progress") or not c.get_editor_property("generated")]
                if len(busy) < len(waiting):
                    unreal.log(f"FOB_PCG {time.time() - began:.0f}s, still generating: {[c.get_owner().get_actor_label() for c in busy]}")
                waiting = busy
                if time.time() - began > WAIT:
                    raise RuntimeError("PCG generation did not finish")
                yield
            fob_pcg.still(parts)
            report["pcg"] = fob_pcg.counts(parts)
        elif stage == "check":
            check(p, report)
        elif stage == "shots":
            yield from shots()
        elif stage == "acoustic":
            fob_acoustic.place(p)
        else:
            getattr(fob_level, stage)(p)
        yield
        fob_pcg.still([v.get_component_by_class(unreal.PCGComponent) for v in render.actors.get_all_level_actors() if isinstance(v, unreal.PCGVolume)])  # 어느 단계를 다시 해도 최적화가 풀린 채 저장되지 않게
        if stage not in ("check", "shots") and not render.levels.save_current_level():
            raise RuntimeError(f"could not save after {stage}")
        if stage == "ground":  # 방금 만든 지형에서는 PCG 생성이 끝나지 않는다. 저장한 맵을 다시 열면 된다
            render.levels.load_level(fob_level.MAP)
            yield
        report["seconds"][stage] = round(time.time() - began, 1)
        unreal.log(f"FOB_STAGE {stage} done")


def main(stages):
    unknown = set(stages) - set(STAGES)
    if unknown:
        raise SystemExit(f"unknown stage {unknown}, use {STAGES}")
    OUT.mkdir(parents=True, exist_ok=True)
    report = {"ok": False, "seconds": {}}
    work = build(stages or STAGES, report)

    def tick(_):
        if work.gi_running:  # 저장이나 가져오기의 진행 창이 화면을 갱신하며 다시 부른다
            return
        try:
            next(work)
            return
        except StopIteration:
            report["ok"] = max(report.get("height_error_m", 0), report.get("grid_error_m", 0)) < .2 and report.get("outer_share", 0) <= .25 and not report.get("outer_not_spruce") and not report.get("scattered_in_cleared_area") and not report.get("moving_trees") and report.get("acoustic_ok", True)
        except Exception:
            report["error"] = traceback.format_exc()
            unreal.log_error(report["error"])
        unreal.unregister_slate_post_tick_callback(handle)
        (OUT / "report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
        unreal.log(f"FOB_BUILD {'ok' if report['ok'] else 'FAILED'}")
        unreal.SystemLibrary.quit_editor()

    handle = unreal.register_slate_post_tick_callback(tick)


if __name__ == "__main__":
    main(sys.argv[1:])
