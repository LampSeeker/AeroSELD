# DroneSim ↔ SELD 브릿지 규격 v1

DroneSim은 센서 네 곳과 드론 두 대의 좌표를 5 Hz로 보낸다. 외부 Python 브릿지는 센서마다 마이크 네 개의 오디오를 합성한다. 기본 모드에서는 기존 `seld/doa.py`의 SRP-PHAT으로 각 센서의 방위각과 고도각을 추정해 반환한다. UE는 드론별로 센서 광선을 모아 위치를 추정하고 Beam을 갱신한다.

## 실행

리포지토리 루트에서 실행한다. 브릿지의 기본 추정 경로에는 NumPy와 Pillow가 필요하다.

```powershell
python _orca_workspace/04_sim_bridge/ue5_acoustic_bridge.py
python _orca_workspace/04_sim_bridge/ue5_acoustic_bridge.py --mode audio --audio-dir chunks
```

기본 모드 `doa`는 방향 결과를 UDP로 반환한다. 이 모드에 `--audio-dir chunks`를 추가하면 오디오도 기록한다. `audio` 모드는 `--audio-dir`에 청크를 기록하고 UDP 응답을 생략한다. 기본 수신 주소는 `127.0.0.1:50050`이며 Python의 `--host`, `--port`와 UE의 목적지를 맞춘다.

## UDP 메시지

한 IPv4 UDP 데이터그램에 UTF-8 JSON 객체 하나를 담는다. 메시지 크기 상한은 1,200바이트다. UE는 로컬 임시 포트에 소켓 하나를 바인드하고 그 소켓으로 송신과 수신을 수행한다. Python은 요청의 출발지 IP와 포트로 같은 브릿지 소켓에서 응답한다.

### UE → Python | `scene`

```json
{
  "v": 1,
  "type": "scene",
  "session": "79d21be8-510b-4cb8-92d4-147e46bf6c02",
  "seq": 0,
  "sensors_cm": {
    "SensorNode_01": [-3500, -3500, 200],
    "SensorNode_02": [3500, -3500, 200],
    "SensorNode_03": [-3500, 3500, 200],
    "SensorNode_04": [3500, 3500, 200]
  },
  "targets_cm": {
    "TargetDrone_01": [400, -800, 3300],
    "TargetDrone_02": [-1700, 700, 4600]
  }
}
```

- `session`은 세션 시작 시 생성하는 소문자 UUID v4 문자열이다. 하이픈을 포함한다.
- `seq`는 0부터 시작하는 음이 아닌 int32다. 청크가 나타내는 시뮬레이션 시간은 `[seq × 0.2, (seq + 1) × 0.2)`초다. 좌표는 해당 구간의 끝에서 얻은 스냅숏이다. 프레임 지연으로 슬롯을 놓쳤으면 실제 슬롯 번호를 보내고 지난 위치를 재전송하지 않는다.
- 센서와 드론은 예시의 ID를 모두 보내고 좌표는 UE 월드 기준 유한한 `[X, Y, Z]` 센티미터 값으로 보낸다. 각 축 범위는 ±10⁹ cm다. 센서 네 곳의 기본 수평 배치는 ±35 m 정사각형이며 높이와 실제 위치는 전송한 값이 기준이다. 지원 음향 경로는 1,000 m 이내다.
- UDP에는 재전송이나 순서 보장이 없다. 브릿지는 중복·역순 패킷을 버리고, 시퀀스 공백이 있으면 다음 청크의 음원 이력을 초기화한다. 브릿지는 한 번에 UE 피어와 세션 한 쌍을 처리하며, 1초 유휴 후 다른 피어 또는 세션을 받을 수 있다.

### Python → UE | `doa`

```json
{
  "v": 1,
  "type": "doa",
  "session": "79d21be8-510b-4cb8-92d4-147e46bf6c02",
  "seq": 4,
  "origins_cm": [[-3500,-3500,200],[3500,-3500,200],[-3500,3500,200],[3500,3500,200]],
  "bearings_deg": {
    "TargetDrone_01": [[325,33],[221,37],[48,28],[126,30]],
    "TargetDrone_02": [[293,44],[219,33],[57,53],[152,37]]
  }
}
```

위 각도는 형식 예시다. `session`과 `seq`는 대응하는 입력을 그대로 돌려준다. `origins_cm`과 각 드론의 방향 배열은 모두 센서 01, 02, 03, 04 순서다. 방향 원소는 `[AZ, EL]` 또는 유효 추정이 없는 경우의 JSON `null`이다. AZ의 범위는 `[0, 360)`이고 EL은 `[-90, 90]`이다. 기본 추정기의 탐색 범위는 지평선 이상 `[0, 90]`이다. UE는 해당 프레임의 `origins_cm`를 광선의 원점으로 사용한다.

`seld/doa.py`는 +X를 정면, +Y를 왼쪽, +Z를 위로 사용한다. `DroneSim/Content/Python/render.py`와 같은 변환을 적용하면 다음과 같다.

| 변환 | 결과 |
| --- | --- |
| UE 월드 cm → SELD 월드 m | `(X / 100, -Y / 100, Z / 100)` |
| SELD AZ/EL → UE 월드 단위 방향 | `(cos(e) cos(a), -cos(e) sin(a), sin(e))` |
| SELD AZ/EL → UE Rotator | `Pitch=EL, Yaw=-AZ, Roll=0` |

삼각함수 인수 `a`와 `e`는 라디안이다. 예를 들어 `AZ=90°, EL=0°`이면 Unreal에서 `-Y`로 향한다. 센서 액터의 회전은 적용하지 않는다. v1의 가상 배열 축과 방향 각도는 월드에 고정되어 있다.

## 오디오와 SELD 입력

센서 한 곳은 `seld/doa.MICS`의 정사면체 배열 한 개에 해당한다. 마이크 순서는 `(1,1,1), (1,-1,-1), (-1,1,-1), (-1,-1,1)`에 각각 0.05 m를 곱한 순서다. 70 m 간격의 센서 중심 네 곳은 한 배열의 마이크 채널로 취급할 수 없다.

음원별로 각 수음점까지의 거리 `r`을 구하고 전파 시간 `r / 343`초와 진폭 이득 `1 / max(1, r)`을 적용한다. 이 이득은 1 m 기준이며 `r`의 단위는 m다. 소수 샘플 지연은 음원 버퍼의 선형 보간으로 계산한다. 각 청크에서 이전·현재 스냅숏의 경로 거리를 선형 보간하고, 그 거리로 샘플별 지연과 이득을 구한다. 첫 청크와 입력 공백 직후에는 음원 과거 이력이 무음으로 시작한다. 모델은 직달음과 근사 이동 경로를 사용하며 반사, 바람, 공기 흡음은 모델링 범위 밖이다.

기록 파일명은 `<session>_<seq:010d>.npz`다. 파일은 쓰기가 끝난 뒤 최종 이름으로 교체된다. 샘플률은 16,000 Hz, 청크당 3,200샘플이다. 진폭은 임의 단위의 float32이며 데이터 순서는 다음과 같다.

| 키 | 값 |
| --- | --- |
| `audio` | 합산 신호 `[센서 4, 마이크 4, 샘플 3200]` |
| `stems` | 드론별 분리 신호 `[드론 2, 센서 4, 마이크 4, 샘플 3200]` |
| `origins_cm` | 센서 중심 `[센서 4, 좌표 3]` |
| `node_delay_s`, `node_tdoa_s` | 청크 끝의 중심 도달 시간과 센서 01 기준 부호 있는 도달 시간 차 `[드론 2, 센서 4]` |
| `mic_delay_s` | 청크 끝의 마이크 도달 시간 `[드론 2, 센서 4, 마이크 4]` |
| `sample_rate_hz`, `seq`, `session`, `discontinuous`, `sensor_ids`, `target_ids` | 샘플률, 프레임 식별자, 이력 초기화 여부, 각 축의 ID 순서 |

기본 DOA 경로에는 드론마다 분리된 합성 신호 `stems`를 넣는다. 센서의 네 마이크 각각에 마지막 1,024샘플 내 신호가 들어와야 해당 방향을 추정한다. 초기 무음이 끝나는 시점은 거리에 따라 다르다. UDP의 드론 ID는 합성 시 부여한 이름이다. 혼합 신호에서 드론 두 대를 찾고 센서 사이에서 동일 드론을 매칭하려면 별도의 다중 음원 추정과 연관 처리 단계가 필요하다. 오프라인 시연 스크립트와 실제 8마이크 체크포인트에는 해당 배열의 마이크 좌표와 입력 포맷을 갖춘 어댑터가 필요하다.

Python에서 직접 연결할 때는 `parse_scene`으로 데이터그램을 읽고, `AcousticStream.render(scene, discontinuous=...)`로 청크를 만든다. `doa_packet(chunk, estimate=...)`의 추정 함수에는 한 드론·한 센서의 `[4, 3200]` 배열이 들어온다. 함수는 SELD 좌표계의 `(az_deg, el_deg)` 또는 `None`을 반환한다.

## 네 광선으로 위치 추정

같은 `seq`의 방향만 드론 ID별로 모은다. 각 유효 방향을 UE 단위 벡터 `dᵢ`로 변환하고 센서 원점 `oᵢ`와 짝지어 `oᵢ + tᵢ dᵢ, tᵢ ≥ 0`인 광선을 만든다. 두 개 이상의 방향이 있어야 위치를 푼다.

센서 원점 평균 `c`를 빼고 직선까지의 제곱 거리를 최소화한다. 단위벡터의 바깥곱을 사용해 `Pᵢ = I − dᵢdᵢᵀ`, `M = ΣPᵢ`, `b = ΣPᵢ(oᵢ − c)`를 만든 뒤 `Mq = b`를 풀어 `x = c + q`를 얻는다.

Blueprint에서는 `M`의 세 행을 Vector `r0, r1, r2`로 두고 다음과 같이 구현할 수 있다.

```text
c0 = Cross(r1, r2)
c1 = Cross(r2, r0)
c2 = Cross(r0, r1)
det = Dot(r0, c0)
q = (b.X * c0 + b.Y * c1 + b.Z * c2) / det
x = c + q
```

유효 광선 수를 `n`이라 할 때 먼저 `det / n³ > 0.0001`인지 확인한다. 이후 각 광선의 `tᵢ = Dot(x − oᵢ, dᵢ)`를 계산한다. `tᵢ`가 하나라도 음수이면 위치를 기각한다. 모든 `tᵢ ≥ 0`이면 `x`가 반직선 문제의 해와도 일치한다. 마지막으로 `RMS = sqrt(mean(|x − oᵢ − tᵢdᵢ|²))`가 허용 오차 안에 있는지 확인한다. 초기 근거리 시연의 `MaxRayResidualCm`은 500 cm로 두고 장면 규모와 추정 오차에 맞게 조정한다.

위치가 채택되면 드론별 마커를 `x`에 표시한다. 각 Beam은 센서에서 `oᵢ + tᵢdᵢ`까지 그려 추정 방향을 보존한다. 위치가 기각되면 마커를 숨기고 유효 방향만 지정 길이(예시 15,000 cm)로 그린다.

## Unreal Editor Python

`DroneSim.uproject`에는 Python Editor Script Plugin이 활성화되어 있다. Editor Utility Widget이나 Output Log에서 아래 흐름으로 레벨 편집 중에 통신을 확인할 수 있다. 기존 렌더링 스크립트의 일괄 촬영과 독립적으로 실행한다. [Epic의 UE 5.8 에디터 Python 문서](https://dev.epicgames.com/documentation/en-us/unreal-engine/scripting-the-unreal-editor-using-python?application_version=5.8)

1. `unreal.EditorActorSubsystem.get_all_level_actors()`로 레벨 액터를 조회하고 `get_actor_label()`을 사용해 예시 ID 여섯 개를 각기 하나씩 연결한다. `get_actor_location()`의 x, y, z를 사용한다.
2. `socket.socket(socket.AF_INET, socket.SOCK_DGRAM)`을 `("127.0.0.1", 0)`에 바인드한다. `setblocking(False)`로 설정하고, `uuid.uuid4()`와 `time.monotonic()`으로 편집기 세션을 시작한다.
3. `unreal.register_slate_post_tick_callback` 콜백에서 `int((now - start) / 0.2) - 1`이 마지막 송신 번호보다 클 때 최신 위치를 한 번 송신한다. `json.dumps(scene, separators=(",", ":"), allow_nan=False).encode("utf-8")`로 인코딩 후 `sendto()`를 호출한다.
4. 콜백마다 제한된 수의 `recvfrom(65535)`를 호출한다. `BlockingIOError`에서는 다음 콜백까지 대기한다. 응답의 출발지, 버전, 세션, 시퀀스와 배열 형식을 검사한 뒤 최신 응답 하나로 위 위치 추정과 Beam 갱신을 실행한다. 에디터에서는 `unreal.SystemLibrary.draw_debug_line`으로 시작점과 끝점을 먼저 확인하거나, 배치된 Niagara 컴포넌트에 `set_variable_position()`으로 두 지점을 넣는다. [UE 5.8 NiagaraComponent Python API](https://dev.epicgames.com/documentation/en-us/unreal-engine/python-api/class/NiagaraComponent)
5. 도구 정지나 레벨 전환 전에 `unreal.unregister_slate_post_tick_callback(handle)`을 호출하고 소켓을 닫는다. 재시작할 때는 새 세션 ID를 생성한다.

## PIE, Standalone, 패키징 | C++ 소켓과 Blueprint

PIE와 패키징에서는 런타임 C++ 컴포넌트가 외부 Python 프로세스와 통신한다. UE 에디터의 Python 노드는 에디터 도구에 사용한다. 현재 프로젝트에 함께 구현할 런타임 인터페이스는 아래와 같다. [Epic의 UE 5.8 에디터 Python 문서](https://dev.epicgames.com/documentation/en-us/unreal-engine/scripting-the-unreal-editor-using-python?application_version=5.8)

| `UAcousticUdpComponent` API 예시 | Blueprint 계약 |
| --- | --- |
| `StartBridge(Host, Port)` | UDP를 열고 세션을 초기화한다. 실패 여부를 반환한다. |
| `SendScene(Seq, SensorPositionsCm, TargetPositionsCm)` | 센서 01–04와 드론 01–02 순의 Vector 배열을 JSON ID에 대응한다. |
| `OnDoaFrame(Seq, Rays)` | 한 프레임을 게임 스레드에서 전달한다. 각 레코드는 `TargetId`, `SensorId`, `OriginCm`, `bValid`, `AzDeg`, `ElDeg`를 가진다. |
| `StopBridge()` | 폴링을 중단하고 소켓과 수신 상태를 정리한다. |

- 런타임 모듈에 `Sockets`, `Networking`, `Json` 의존성을 추가한다. `FUdpSocketBuilder`의 non-blocking 소켓을 임시 포트에 바인드하고 `FSocket::SendTo`와 `RecvFrom`을 사용한다. UTF-8 변환은 실제 바이트 길이를 전달하고 `FJsonSerializer`로 응답을 파싱한다. 예를 들어 50 Hz 게임 스레드 타이머에서 호출당 최대 32건을 읽고 그중 최신 유효 결과를 적용한다. `BytesRead`, 발신 IP·포트, 1,200바이트 상한, 숫자 범위, 버전과 메시지 형태를 검사한다. `EndPlay`에서 타이머를 정지한 뒤 `Close`하고 `ISocketSubsystem::DestroySocket`으로 해제한다. [FUdpSocketBuilder](https://dev.epicgames.com/documentation/en-us/unreal-engine/API/Runtime/Networking/FUdpSocketBuilder), [FSocket::RecvFrom](https://dev.epicgames.com/documentation/en-us/unreal-engine/API/Runtime/Sockets/FSocket/RecvFrom)
- Blueprint `BeginPlay`에서 센서와 드론의 액터 참조를 연결하고 `StartBridge`를 호출한다. 런타임 참조는 인스턴스 변수나 고유 Actor Tag를 사용한다. 위치 샘플링 타이머를 0.2초로 설정하고, 같은 시뮬레이션 시계에서 지난 슬롯 번호를 계산해 한 슬롯에 한 번만 보낸다. 각 스냅숏은 여섯 액터의 `Get Actor Location`을 한 번씩 읽는다. 멀티 PIE에서는 담당 월드 한 곳에서만 브릿지를 연다.
- 응답은 현재 세션이고 `LastAppliedSeq < Seq ≤ LastSentSeq`일 때만 적용한다. `LastSentSeq − Seq > 5`인 응답은 폐기한다. 브릿지 응답을 1초 이상 받지 못하면 화면의 Beam과 마커를 모두 숨긴다. 새 유효 응답이 오면 다시 갱신한다.
- `OnDoaFrame` 이벤트에서 `TargetId`로 레코드를 묶는다. `bValid=false`인 레코드의 Beam을 숨긴다. 나머지는 `Make Rotator(Pitch=EL, Yaw=-AZ, Roll=0) → Get Forward Vector`로 방향을 만들고, 위 수식을 `TryLocate` 함수로 구현한다.
- 드론 두 대 × 센서 네 곳에 대응하는 Beam 컴포넌트 여덟 개를 만들고 재사용한다. Niagara 시스템에 월드 좌표의 Position 타입 `User.BeamStart`, `User.BeamEnd`를 두고 Beam 모듈이 업데이트마다 읽도록 연결한다. `Set Niagara Variable (Position)`으로 두 좌표를 설정하고 유효 방향에서 컴포넌트를 표시한다. Emitter의 Local Space를 끄고 센서와 Beam 끝이 모두 컬링 경계에 포함되는지 확인한다.

## 확인 절차

1. 센서를 입력 예시의 네 위치에 고정한다. 드론은 `[400,-800,3300]`과 `[-1700,700,4600]`에 두고 `doa` 모드로 실행한다. 초기 전파 지연이 지난 뒤 드론마다 센서 네 곳의 방향이 돌아오며, 응답 `seq`와 원점은 송신 스냅숏과 일치해야 한다.
2. 추정기와 별개로 삼각측량을 점검하려면 같은 원점에서 각 드론까지의 실제 벡터 `(dx, dy, dz)`로 `AZ = atan2(-dy, dx)`와 `EL = atan2(dz, hypot(dx, dy))`를 구한다. 도 단위로 변환하고 AZ를 `[0,360)`에 맞춘 뒤 넣는다. 마커 두 개가 각 드론 좌표와 수치 오차 범위 안에서 일치해야 한다.
3. 한 방향을 `null`로 바꿔 해당 Beam만 숨기는지 확인한다. 방향을 전부 평행하게 넣으면 위치 마커가 사라져야 한다. 역순 응답을 넣거나 브릿지를 정지해 이전 응답으로 화면이 되돌아가지 않고 지정 시간 뒤 표시가 사라지는지 확인한다.
4. `--mode audio --audio-dir chunks`에서 NPZ를 읽고 두 배열의 형상과 16 kHz를 확인한다. 센서 가까이에 드론을 옮기면 그 센서의 `node_delay_s`가 줄어들고 해당 드론 stem의 진폭이 커져야 한다.

UE를 열기 전에 기본 포트의 브릿지를 실행하고 아래 Python 예제로 UDP 왕복과 각도 부호를 확인할 수 있다. 브릿지를 사용 중인 UE 피어가 있으면 종료한 뒤 1초가 지난 후 실행한다.

```python
import json
import math
import socket
import time
import uuid

origins = [[-3500, -3500, 200], [3500, -3500, 200],
           [-3500, 3500, 200], [3500, 3500, 200]]
targets = {"TargetDrone_01": [400, -800, 3300],
           "TargetDrone_02": [-1700, 700, 4600]}
scene = {
    "v": 1, "type": "scene", "session": str(uuid.uuid4()), "seq": 0,
    "sensors_cm": {f"SensorNode_{i:02d}": p for i, p in enumerate(origins, 1)},
    "targets_cm": targets,
}
with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
    client.settimeout(2)
    client.connect(("127.0.0.1", 50050))
    start = time.monotonic()
    for seq in range(5):
        time.sleep(max(0, start + seq * 0.2 - time.monotonic()))
        scene["seq"] = seq
        client.send(json.dumps(scene).encode("utf-8"))
        reply = json.loads(client.recv(1200))
        assert (reply["type"], reply["session"], reply["seq"]) == ("doa", scene["session"], seq)
        assert reply["origins_cm"] == origins

for target_id, target in targets.items():
    bearings = reply["bearings_deg"][target_id]
    assert len(bearings) == 4
    for sensor, bearing in zip(origins, bearings):
        assert bearing is not None
        dx, dy, dz = (a - b for a, b in zip(target, sensor))
        expected_az = math.degrees(math.atan2(-dy, dx)) % 360
        expected_el = math.degrees(math.atan2(dz, math.hypot(dx, dy)))
        az, el = bearing
        assert abs((az - expected_az + 180) % 360 - 180) < 5
        assert abs(el - expected_el) < 5
print("UDP scene → SELD → doa OK")
```
