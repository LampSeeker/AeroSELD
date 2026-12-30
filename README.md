<div align="center">

# AeroSELD

**드론 소리를 듣고, 7개 마이크 어레이의 방향 추정으로 3D 위치를 복원합니다.**

UE 5.8 산악 환경 · 8채널 MaskSrp · RANSAC / 가중 최소제곱 · 실시간 UDP 시각화

[프로젝트 개요](#프로젝트-개요) · [시스템 아키텍처](#시스템-아키텍처) · [벤치마크](#벤치마크) · [빠른 시작](#빠른-시작)

<img src="docs/media/live-demo.webp" alt="기지 남쪽 상공에서 내려다본 조감도. 드론이 북동쪽 1.4 km 밖에서 기지로 날아오고, 우측 하단 7노드 레이더가 방향 광선과 중첩 구역을 표시한다" width="960" />

<sub>기지 남쪽 상공에서 본 1.4 km 접근 비행 한 번, 2.5배속 실제 실행 화면입니다.<br />노란 점은 드론의 실제 위치, <b>흰 십자는 소리로 추정한 3D 위치</b>(이 비행에서 38번 중 12번 성공), C·N1–N6의 짧은 선은 PTZ 헤드가 보는 방향입니다.<br />레이더의 에메랄드 영역은 반구가 둘 이상 겹치는 구역이며, 추정 위치가 그 안에 들면 <b>NO 3D FIX</b>가 <b>3D FIX</b>로 바뀝니다.</sub>

</div>

## 프로젝트 개요

**AeroSELD**는 약 **3 km × 3 km**의 실사 산악 전진기지에서 드론 음원을 추적하는 시뮬레이터입니다. 중앙과 반경 400–650 m에 놓인 마이크 어레이 7개가 각각 8채널을 듣습니다. 중앙 융합기는 각 어레이의 방위각·고각으로 3D 위치를 추정하고, 같은 장면의 기존 3노드 기준선과 비교합니다.

비행 프로파일은 북동쪽 1,400 m·고도 220 m에서 출발해 800 m까지 접근하고, 300 m까지 계곡 지면 +45 m를 따라간 뒤 기지 상공 25 m까지 하강합니다. 약 49초의 비행 동안 UE에서 타워, 추정 광선, 550 m 탐지 반구와 중첩 단면을 볼 수 있습니다.

<table>
  <tr>
    <td><img src="docs/media/aerial_weathered.png" alt="산악 지형과 전진기지 조감도" width="480" /></td>
    <td><img src="docs/media/gate_weathered.png" alt="웨더링을 적용한 산악 전진기지의 정문" width="480" /></td>
  </tr>
  <tr>
    <td colspan="2" align="center"><img src="docs/media/yard.png" alt="기지 마당에서 본 산악 능선과 시설" width="960" /></td>
  </tr>
</table>

## 시스템 아키텍처

```mermaid
flowchart TD
    T["3 km 지형 높이 격자"] --> P["7노드 배치<br/>(GDOP, 지형 시야)"]
    P --> U["UE 5.8<br/>(드론, 센서, 지형)"]
    U -->|"장면 UDP (5 Hz)"| A["노드별 8채널 합성<br/>(TDOA, 1차 반사)"]
    A --> M["MaskSrp 방향 추정<br/>(seld)"]
    M --> F["중앙 융합<br/>(RANSAC, WLS)"]
    M --> B["기존 3노드 기준선"]
    F -->|"추정 위치와 채택 광선 (UDP)"| H["UE HUD<br/>(다중 반구, PTZ)"]
    F --> E["동일 프레임 3D 오차 비교"]
    B --> E
```

지형 격자는 노드 배치와 비행 고도를 결정합니다. 합성 신호는 거리별 감쇠와 마이크별 도달 시간 차를 적용하고, 중정 기준면의 1차 반사를 더합니다. UE에서 들리는 로터음에는 별도의 공기 흡수·차폐·리버브가 적용됩니다.

| 구성 | 위치 |
| --- | --- |
| 8채널 MaskSrp 모델과 추론 코드 | [`seld/`](seld/) |
| UDP 브릿지, RANSAC/WLS 융합과 7노드 계획 | [`_orca_workspace/04_sim_bridge/`](_orca_workspace/04_sim_bridge/) |
| Unreal 맵, 커스텀 에셋과 빌드 도구 | [`DroneSim/`](DroneSim/) |
| 실시간 DOA·레이더 HUD | [`DroneSim/Plugins/AeroAcoustics/`](DroneSim/Plugins/AeroAcoustics/) |

## 벤치마크

### 그래픽과 프레임 시간

RTX 3060 Ti, 1920 × 1080, Epic 품질, UE Development Standalone에서 정지 카메라로 측정했습니다.

| 지점 | 초기 상태 | 최적화 및 웨더링 | 최종 3 km 맵 |
| --- | ---: | ---: | ---: |
| 숲길 | **26 fps** | **92 fps** | **89 fps** |
| 마당 | 59 fps | **97 fps** | **94 fps** |
| 게임 VRAM | — | **약 3.2 GB** | **약 3.2 GB** |

PCG 가문비의 불필요한 애니메이션 업데이트를 줄여 게임 스레드와 Virtual Shadow Maps의 반복 작업을 낮췄습니다. 측정 단계, 이동 성능과 재현 방법은 [그래픽 벤치마크](docs/graphics-benchmark.md)에 정리했습니다.

### 거리별 3D 위치 오차

기본 1차 반사 설정으로 UE에서 고속 접근 **2회**를 실행했습니다. 위치 오차는 패킷의 장면 시점에서 실제 음원과 추정점 사이의 3D 거리입니다. 중앙 오차와 함께 유효 위치를 반환한 프레임 수를 표시합니다.

| 수평거리 | 기존 3노드 유효 / 중앙 오차 | 7노드 분산 융합 유효 / 중앙 오차 |
| --- | ---: | ---: |
| **1,400–800 m** | **2 / 137.5 m** | **11 / 29.2 m** |
| 800–300 m | 1 / 65.8 m | 5 / 12.7 m |
| 300–100 m | 0 / — | 1 / 47.5 m |
| 100–0 m | 1 / 21.0 m | 4 / 25.9 m |

장거리에서 두 방식이 **동시에 유효한 한 프레임**은 **209.8 m → 29.2 m**, **86.1% 감소**였습니다. 근거리의 동시 유효 한 프레임에서는 7노드 오차가 더 컸습니다. 이 결과는 합성 반사 시뮬레이션의 관측값입니다. [거리별 위치 추정 보고서](_orca_workspace/04_sim_bridge/doa_network_report.md)

<div align="center">
<img src="docs/media/doa_multi_hemisphere.png" alt="1인칭 화면과 7노드 레이더. 두 개 이상 반구가 겹치는 영역에서 4개 노드로 드론의 3D 위치를 추정한 장면" width="960" />

<sub>같은 접근 비행의 1인칭 화면. 레이더가 <b>3D FIX (4 NODES)</b>를 표시한 순간</sub>
</div>

## 빠른 시작

**Windows**, **UE 5.8**, **Visual Studio C++ 빌드 도구와 Windows SDK**, **Python 3.13**, **Git LFS**가 필요합니다. 처음 체크아웃했다면 `git lfs pull`로 맵과 에셋을 받고 [외부 에셋 준비](docs/unreal-assets.md)를 완료하세요.

저장소 루트에서 PowerShell 터미널 두 개를 열어 실행합니다.

```powershell
# 터미널 1 · 마이크 합성, 추론, 중앙 융합
py -3.13 -m pip install -r requirements.txt
py -3.13 .\_orca_workspace\04_sim_bridge\ue5_acoustic_bridge.py --fob
```

```powershell
# 터미널 2 · 현재 저장소의 DroneSim을 빌드하고 산악 맵을 실행
& .\_orca_workspace\04_sim_bridge\Start-FobBenchmark.ps1
```

| 키 | 동작 |
| --- | --- |
| `1` | 저속 웨이포인트 순환 |
| `2` | 1.4 km 접근 비행 반복 |
| `3` | 조감도와 1인칭 전환. 조감도에서는 레이더가 자동으로 확대됨 |
| `R` | 반구 레이더 크기 전환 |
| `V` | 메인 화면의 기존 3노드 시선 표시 전환 |
| `WASD` / 마우스 / `Space` | 이동 / 시점 / 점프 |

브릿지는 `127.0.0.1:50050`에서 UDP로 통신합니다. `-CaptureHemisphere`를 붙여 실행하면 중첩 구역의 첫 유효 3D FIX를 캡처합니다. `-CaptureDemoWebp`는 접근 비행 한 번을 녹화해 맨 위의 애니메이션을 다시 만듭니다. [상세 실행 안내](_orca_workspace/04_sim_bridge/FOB_BENCHMARK.md)
