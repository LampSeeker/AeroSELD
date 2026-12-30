"""음향 센서 타워 세 개를 놓는다. 마스트 위에 PTZ 카메라 머리가 얹힌다. 모델은 Codex가 블렌더로 만든 FBX다.

자리는 fob_layout_spec.json의 towers를 그대로 쓴다. 방위구, 탐지 광선, 표적 드론은 화면을 어지럽혀 뺐다. 드론 좌표는 PTZ가 볼 방향으로만 쓴다.
"""
import math

import unreal

import fob_layout
import fob_level
import render

V = unreal.Vector


def model(name, key, at, yaw):
    """at는 cm. 마스트와 PTZ의 앞은 -y다."""
    actor = render.spawn(unreal.StaticMeshActor, name, at.to_tuple(), (0, yaw, 0))
    actor.static_mesh_component.set_static_mesh(unreal.load_asset(fob_layout.MESHES[key][0]))
    return fob_level.mark(actor, "acoustic", "Acoustic", name)


def place(_):
    fob_level.tidy("acoustic")
    spec = fob_layout.SPEC
    seen = sum((V(*d["at"]) for d in spec["drones"].values()), V(0, 0, 0)) / len(spec["drones"]) * 100
    for name, t in spec["towers"].items():
        head = V(*t["head"]) * 100
        model(name, "mast", V(*t["at"]) * 100 - V(0, 0, 3), t["yaw"] + 45)  # 당김줄이 벽에 걸리지 않게 45도 돌린다
        model(f"PTZ_{name.split('_')[1]}", "ptz", head, math.degrees(math.atan2(seen.y - head.y, seen.x - head.x)) + 90)


def check(report):
    """저장된 맵의 타워와 PTZ가 설계도 자리에 있는지 잰다."""
    named = {a.get_actor_label(): a for a in render.actors.get_all_level_actors()}
    off = lambda actor, spot: (named[actor].get_actor_location() / 100 - V(*spot)).length()
    errors = [e for name, t in fob_layout.SPEC["towers"].items() for e in (max(0, off(name, t["at"]) - .03), off(f"PTZ_{name.split('_')[1]}", t["head"]))]
    report["tower_error_m"] = round(max(errors), 4)
    return max(errors) < .02
