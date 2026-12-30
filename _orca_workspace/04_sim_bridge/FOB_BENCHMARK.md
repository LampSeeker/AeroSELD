# L_MountainFOB 실시간 DOA 벤치마크

## 실행

이 워크트리 루트에서 터미널 두 개를 연다. 첫 번째 터미널에서 Python 환경을 준비하고 브릿지를 실행한다.

```powershell
py -3.13 -m pip install -r requirements.txt
py -3.13 .\_orca_workspace\04_sim_bridge\ue5_acoustic_bridge.py --fob
```

두 번째 터미널에서 UE 5.8 에디터 타깃을 빌드하고 완성 맵을 Standalone으로 연다. `-Project`와 `-Engine`으로 경로를 지정할 수 있다. 첫 C++ 빌드에 MSVC와 Windows SDK가 필요하다.

```powershell
& .\_orca_workspace\04_sim_bridge\Start-FobBenchmark.ps1
```

마우스로 시점을 바꾸고 WASD로 걷는다. Space로 점프하고 V로 3D 화면의 시선을 켜고 끈다.

| 키 | 동작 |
| --- | --- |
| `1` | 기지 상공의 기존 저속 웨이포인트 순환 |
| `2` | 북동쪽 1,400 m·고도 220 m 출발. 800 m까지 28 m/s 접근, 300 m까지 지면 +45 m 추종, 기지 중심 상공 25 m까지 30 m/s 하강. 약 49초마다 반복 |
| `3` | 기지 남쪽 상공의 고정 조감도와 1인칭을 전환. 조감도에서는 레이더가 확대되고 이동·시점 입력이 멈춘다 |
| `4` | 소형(`drone_small_249g`) ↔ 대형(`drone_large_matrice300`) 쿼드콥터 메시 및 WAV 프리셋 전환 |
| `F1` | 현재 음원을 `Quadcopter_Small`(`180~380 Hz` BPF + 고주파 배음, HUD: `QUAD-UAV`)로 즉시 전환 |
| `F2` | 현재 음원을 `FixedWing_UAV`(`90~160 Hz` 연속 엔진음 + 도플러 편이, HUD: `FIXED-UAV`)로 즉시 전환 |
| `F3` | 현재 음원을 `Helicopter_Heavy`(`20~35 Hz` 저주파 블레이드 슬랩 변조, HUD: `HEAVY-HELI`)로 즉시 전환 |
| `F4` | 비표적 간섭음 `Ambient_Clutter`(산악 돌풍 + 고주파 새소리 처프, HUD: `[CLUTTER] REJECTED` 오경보 차단 테스트)로 즉시 전환 |
| `F5` | 합성(`SYNTH`) ↔ 실측 WAV 우선(`REAL-WAV`) 입력 전환 |
| `Tab` / `R` (또는 탭 클릭) | 우측 28% 관제 사이드바 뷰 전환: `[1:SPLIT]`(레이더 + 오실로스코프·스펙트럼·XAI) → `[2:RADAR]`(레이더 집중) → `[3:SIGNAL]`(7노드 개별 파형·투표 상세) |
| `L` | HUD 표시 언어를 영어 ↔ 한국어로 전환 |

레이더의 금색 SRC-01 블립과 3초 궤적은 시뮬레이션 좌표다. 1,400·1,000·600·300·100 m 링과 DIST는 기지 중심 수평거리다. 각 노드 반구의 반경은 550 m다. 에메랄드 영역은 현재 음원 고도에서 두 개 이상 반구가 겹치는 단면이다. `3D FIX (N NODES)`는 중첩에 들어온 유효한 융합 위치와 채택된 광선 수를 표시한다. 채택된 DOA는 실선, 기각된 방향은 점선이다.

기존 두 HUD PNG를 생성하려면 `-Capture`를 사용한다. 다중 반구 레이더 캡처를 생성하려면 아래처럼 실행한 뒤 `2`를 누른다. 중첩 구역에서 유효한 위치가 잡히면 `doa_multi_hemisphere.png`를 저장한다.

```powershell
& .\_orca_workspace\04_sim_bridge\Start-FobBenchmark.ps1 -CaptureHemisphere
```

README의 `docs/media/live-demo.webp`는 브릿지를 켠 상태에서 아래 명령으로 다시 만든다. 조감도로 시작해 첫 접근 비행을 게임 창 밖에서 1080p mp4로 녹화하고(`DroneSim/Saved/live-demo.mp4`), 2.5배속 1280×720·15 fps WebP로 바꾼다. 5 MB를 넘으면 화질을 낮춰 다시 인코딩한다. `imageio-ffmpeg` 패키지와 NVIDIA GPU가 필요하다.

```powershell
py -3.13 -m pip install imageio-ffmpeg
& .\_orca_workspace\04_sim_bridge\Start-FobBenchmark.ps1 -CaptureDemoWebp
```

조감도의 흰 십자는 해당 패스에서 융합기가 반환한 모든 위치다. 레이더의 `3D FIX`는 추정 위치가 반구 중첩 안에 있을 때만 표시되므로 십자보다 적게 나타난다.

런처는 현재 워크트리의 런타임 플러그인을 완성 맵 프로젝트에 설치한다. `BenchmarkMode`는 기존 West·North·East PTZ와 남동 레이더를 연결하고, 계획 파일의 7개 지점에 `SM_FOB_SensorMast`와 PTZ를 스폰한다. 지면 높이와 800~300 m 궤도의 표본 고도는 실제 Landscape 트레이스로 보정한다.

## 노드 배치

`plan_network.py`는 3km 높이 격자에서 중앙과 반경 400~650 m의 6개 방위 섹터를 사용한다. 경사 35% 이내 후보에서 방향 Fisher 정보의 평균·90백분위 GDOP, 지형에 가리는 광선 비율, 주변 35 m의 높이 차를 합친 목적함수를 좌표 탐색으로 줄인다. 대상 좌표는 접근 경로와 주변 8개 방위의 격자점이다. 100개 후보에서 목적함수는 4.4944에서 3.7782로 줄었고, 선택 조합의 지형 시야율은 60.18%였다. 급경사 항은 절벽 반사 위험의 지형 대용 지표다.

```powershell
py -3.13 .\_orca_workspace\04_sim_bridge\plan_network.py .\_orca_workspace\01_inventory\terrain_heightmap_3km.json .\_orca_workspace\04_sim_bridge\network_plan.json
```

배치 좌표는 [계획 파일](network_plan.json), 위치 오차는 [실행 보고서](doa_network_report.md)에 있다.

두 패스를 완료한 뒤 UE 로그에서 보고서를 다시 생성할 수 있다.

```powershell
py -3.13 .\_orca_workspace\04_sim_bridge\report_network.py .\DroneSim\Saved\Logs\DroneSim.log .\_orca_workspace\04_sim_bridge\doa_network_report.md --pass 1 --pass 2
```

## 음향과 좌표

- SRC-01에 모노 로터음을 부착한다. UE Sound Attenuation의 Visibility 차폐는 850 Hz 저역통과와 0.42 음량 배율을 적용한다. 청취자 주변 네 방향의 충돌 트레이스로 암벽과 건물의 근접도를 읽어 리버브 강도를 조절한다. 고속 모드에서는 청취자 방향의 상대속도로 도플러 피치를 계산하고, 소스와 청취자의 거리가 줄어들수록 로터 이득을 최대 1.85배까지 올린다.
- 추론용 합성 오디오는 16 kHz, 배열당 8채널이다. 가상 배열은 각 축 ±0.10 m 위치의 정육면체 꼭짓점을 사용한다. 각 마이크에 거리 감쇠와 소수 샘플 전파 지연을 적용한다. 중정 기준면 Z=0의 이미지 음원 하나를 사용하며 기본 반사 계수는 0.45다. 직달음 대조군은 브릿지를 `--fob --reflection-gain 0`으로 재실행한다.
- UE 청취용 리버브와 8채널 합성용 1차 반사 모델은 별도 계산이다. 합성 반사는 중정 수평면 근사이며 암벽별 임펄스 응답을 계산하지 않는다.
- UE 재생의 최대 거리는 1,500 m다. 거리별 사용자 정의 음량 곡선과 60~1,500 m에서 7.8 kHz→450 Hz로 변하는 공기 흡수 저역통과를 적용한다. 음량에는 보정되지 않은 상대 이득을 사용한다. SELD 합성의 최대 개별 전파 경로는 3,000 m다.
- 방위각은 SELD 규약을 따른다. UE +X가 0°, UE −Y가 90°이고 +Z가 양의 고각이다. 상단 AZ는 세계 기준 배열 추정값이다. SRC-01 레티클의 방위·고각·거리는 현재 1인칭 시점 기준 시뮬레이션 값이다.

## UDP v2와 실측 재생

`4`는 쿼드콥터 메시와 WAV 프리셋을 전환합니다. `F5`는 SELD 입력을 합성과 WAV 우선 모드 사이에서 전환하며, `Tab`(또는 `R`/탭 클릭)은 우측 28% 도킹 관제 사이드바의 `SPLIT / RADAR / SIGNAL` 뷰를 전환하고 `L`은 영어/한국어 HUD를 전환합니다. 로컬 WAV 경로를 바꿀 경우 브릿지의 `--wav-dir`과 UE 실행 스크립트의 `-WavDir`에 같은 경로를 지정합니다.

v2 요청에서 `audio_preset`은 클래스 폴더 내 WAV의 확장자 없는 이름이고, `audio_source`는 시작 모드를 따르는 빈 문자열 또는 런타임 오버라이드(`synthetic`, `hybrid`)입니다. 브릿지는 `audio_revision`을 응답에 돌려보내 UE가 전환 전 응답을 무시할 수 있게 합니다. 응답의 `audio_source`는 실제 입력(`SYNTH`, `REAL-WAV`, `RECORDED`)이며, `audio_clip`은 실제 사용한 WAV 이름입니다.

UE는 루프백 UDP 50050으로 5 Hz에 `v=2`, `type=scene`, `session`, `seq`, `flight_epoch`, `source_class`, `sensors_cm`, `source_cm`, `ground_z_cm`(`network_cm` 포함)를 송신한다. 브릿지는 `seld/aeroseld_conformer.py`(`seld/weights/aeroseld_conformer.pt`, Depthwise Separable Conformer + Multi-ACCDOA)로 10개 어레이(7노드 분산 + 3노드 기준선)를 **5 Hz 실시간 주기**(`1.28 s` 시간창)로 동시 추론해 `type=doa`를 반환한다. 응답에는 `predicted_class`, `class_confidence`, `is_clutter`와 함께 우측 XAI 관제 사이드바용 경량 텔레메트리(`waveform_64`, `spectrum_24`, `class_norms`, `rep_node`, 7노드 개별 파형·투표 상태 `node_votes`)가 포함되며, 다수 노드가 `Ambient_Clutter`로 판별하면 `is_clutter=true`로 삼각측량을 차단(`CLUTTER REJECTED`)하고 유효 비행체 노드만으로 RANSAC + WLS 3D 위치를 산출한다. 상세 AI 식별·SNR 벤치마크는 [AI SELD 벤치마크](../../docs/ai-seld-benchmark.md)에 정리되어 있다. `--fob`을 생략하면 기존 [v1 규격](bridge_protocol.md)을 사용한다.

장면에 `network_cm`이 있으면 7배열과 기존 기준선 3배열을 같은 신호로 최대 약 0.83 Hz에서 추론한다. 응답의 `network`에 양·음 고각의 `bearings`, `fix_cm`, `inliers`, `baseline_fix_cm`을 보낸다. 7배열은 RANSAC으로 이상치를 제외한 뒤 신뢰도와 거리를 가중해 위치를 푼다. 기존 3배열은 6 m RMS 잔차 기준을 사용한다. 7배열 화면의 응답 유효 시간은 2초다. 실측 NPZ 재생은 기존 3배열 경로를 사용한다.

비행 모드를 바꾸거나 고속 패스가 반복되면 UE가 장면 패킷의 `flight_epoch`를 올린다. 브릿지는 합성 전파 이력과 추론 창을 초기화한다. 새 궤적의 방향은 모델 창이 다시 찬 뒤 표시된다.

실측은 동기화된 3배열 녹음이나 단일 8채널 녹음을 NPZ에서 순차 재생한다. 각 배열의 채널 순서를 마이크 좌표 순서와 맞추고, 좌표를 배열 중심 기준 SELD 월드 축으로 회전한 뒤 미터로 저장한다.

| 키 | 형식 |
| --- | --- |
| `sample_rate_hz` | 스칼라 16000 |
| `audio` | West·North·East 순서의 `[3, 8, samples]` 또는 단일 배열 `[8, samples]` |
| `mics_m` | 각각 `[3, 8, 3]` 또는 `[8, 3]` |

```powershell
py -3.13 .\_orca_workspace\04_sim_bridge\ue5_acoustic_bridge.py --fob --recording C:\data\arrays.npz
py -3.13 .\_orca_workspace\04_sim_bridge\ue5_acoustic_bridge.py --fob --recording C:\data\west.npz --sensor West
```

단일 배열은 지정한 PTZ의 방향만 제공한다. 실측 재생 중 SRC-01 레티클은 SIM FLIGHT로 표시하며 가상 비행 좌표를 실측 정답으로 사용하지 않는다. 파일 끝에서는 실측 방향 표시를 지운다.

## 이전 1km 프로파일 측정

UE 5.8 Standalone에서 기본 1차 반사 계수 0.45로 27 m/s 접근 한 패스를 실행했다. UE 로그의 `AeroSELD inbound pass=1`에서 응답이 참조한 송신 시점의 기지 중심 수평거리로 구간을 나눴다. 각 센서에서 해당 시점의 실제 방향과 추정 방향 사이의 3D 각도를 합산 집계했다.

| 기지 중심 수평거리 | 센서 표본 수 | 중앙 오차 | 90백분위 오차 |
| --- | ---: | ---: | ---: |
| 1,000~600 m | 48 | 8.10° | 14.62° |
| 600~300 m | 57 | 3.50° | 14.60° |
| 300~100 m | 39 | 14.33° | 16.97° |
| 100~0 m | 15 | 14.76° | 17.87° |

전체 53개 응답의 첫 유효 추정은 915.6 m, 마지막은 25.8 m였다. 스코프 DIST는 현재 프레임의 기지 기준 수평거리이고 3D 레티클 DIST는 현재 플레이어 기준 직선거리다. 표의 시점 기준에는 전파 지연과 추론 창의 영향이 포함된다. 이번 패스에서는 600~300 m에서 오차가 가장 낮았고 근거리 두 구간에서 다시 증가했다.
