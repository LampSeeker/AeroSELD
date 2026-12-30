"""L_MountainFOB의 네 지점에서 프레임 시간을 잰다. 편집기가 아니라 단독 실행 게임에서 돌린다.

UnrealEditor.exe DroneSim.uproject /Game/FOB/Maps/L_MountainFOB -game -ResX=1920 -ResY=1080 -ForceRes -windowed -RenderOffscreen -ExecCmds="py fob_perf.py <이름> [콘솔 명령;...]"
지점마다 서서 한 번, 걸으며 한 번 잰다. CSV 여덟 개, 화면 네 장은 Saved/perf/<이름>/에, ProfileGPU는 로그에 남는다. Tools/fob_perf_report.py가 요약한다.
"""
import shutil
import sys
import time
import traceback
from pathlib import Path

import unreal

SPOTS = {"forest": ((-55, 85), -60), "gate": ((-48, 41), -46), "yard": ((-20, 11), -10), "outer": ((-560, 330), 150)}  # 위치(m), 보는 방향
SETTLE, LONG = 4, 3  # 자리 잡기, 한 번 재기(초)

name, tweaks = sys.argv[1], [c for c in " ".join(sys.argv[2:]).split(";") if c.strip()]
SAVED = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_saved_dir()))
OUT = SAVED / "perf" / name


def run():
    begin = time.time()
    while time.time() - begin < 90:
        yield
        world = next((w for w in unreal.ObjectIterator(unreal.World) if w.get_name() == "L_MountainFOB"), None)
        me = world and unreal.GameplayStatics.get_player_pawn(world, 0)
        if me:
            break
    player = unreal.GameplayStatics.get_player_controller(world, 0)

    def do(command):
        unreal.SystemLibrary.execute_console_command(world, command)

    def wait(seconds, walk=None):
        until = time.time() + seconds
        while time.time() < until:
            if walk:
                me.add_movement_input(walk, 1, True)
            yield

    def csv(label, walk=None):
        before = set((SAVED / "Profiling/CSV").glob("*.csv"))
        do("csvprofile start")
        yield from wait(LONG, walk)
        do("csvprofile stop")
        yield from wait(.7)
        made = set((SAVED / "Profiling/CSV").glob("*.csv")) - before
        if len(made) != 1:
            raise RuntimeError(f"{label}: expected one CSV, got {made}")
        shutil.move(str(made.pop()), OUT / f"{label}.csv")

    for command in ("r.VSync 0", "t.MaxFPS 0", "r.DynamicRes.OperationMode 0", "r.ScreenPercentage 100", "DisableAllScreenMessages", *tweaks):
        do(command)
    def stand(spot):
        (x, y), yaw = SPOTS[spot]
        turn = unreal.Rotator(yaw=yaw, pitch=0, roll=0)
        hit = unreal.SystemLibrary.line_trace_single(world, unreal.Vector(100 * x, 100 * y, 60000), unreal.Vector(100 * x, 100 * y, -5000),
                                                     unreal.TraceTypeQuery.ECC_VISIBILITY, False, [me], unreal.DrawDebugTrace.NONE, True)
        me.set_actor_location(hit.to_tuple()[4] + unreal.Vector(0, 0, 100), False, True)
        player.set_control_rotation(turn)
        yield from wait(SETTLE)
        return unreal.MathLibrary.get_forward_vector(turn)

    for spot in SPOTS:
        ahead = yield from stand(spot)
        yield from csv(f"{spot}_stand")
        yield from csv(f"{spot}_walk", ahead)
    # ProfileGPU와 스크린샷은 뒤의 측정을 바꿔 놓으므로(드로우콜 두 배, 렌더 스레드 0) 맨 끝에 한다
    for spot in SPOTS:
        yield from stand(spot)
        do(f"HighResShot 1920x1080 filename={(OUT / (spot + '.png')).as_posix()}")
        yield from wait(.7)
        unreal.log(f"FOBPERF {spot}")
        do("ProfileGPU")
        yield from wait(.7)


def main():
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    work = run()

    def tick(_):
        if work.gi_running:
            return
        try:
            next(work)
            return
        except StopIteration:
            unreal.log("FOBPERF done")
        except Exception:
            unreal.log_error("FOBPERF " + traceback.format_exc())
        unreal.unregister_slate_post_tick_callback(handle)
        unreal.SystemLibrary.execute_console_command(None, "quit")

    handle = unreal.register_slate_post_tick_callback(tick)


main()
