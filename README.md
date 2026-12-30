<div align="center">

# AeroSELD

**음향 내용(Acoustic Content) 기반 다층(분산) 센서 네트워크와 최신 AI SELD 모델(Conformer + Multi-ACCDOA)을 결합한 비행체 대상 식별 및 3D 위치 파악 시뮬레이터**

UE 5.8 3 km 산악 전진기지 · 7노드 8채널 분산 어레이 · Depthwise Separable Conformer + Multi-ACCDOA · 클러터 오경보 차단 · RANSAC/WLS 3D 융합

[배경 및 목적](#프로젝트-배경-및-목적) · [시스템 아키텍처](#시스템-아키텍처) · [실측 벤치마크](#실측-벤치마크) · [빠른 시작](#빠른-시작)

<img src="docs/media/live-demo.webp" alt="3D 조감도와 한국어 음향 관제 HUD가 나란히 표시된 AeroSELD 시뮬레이션" width="960" />

<sub>한국어 HUD로 녹화한 조감도 시연입니다. 왼쪽 72%에는 3D 화면, 오른쪽 28%에는 7개 센서 레이더와 소리 파형, 24밴드 스펙트럼, AI 분류 점수가 표시됩니다. 쿼드콥터 → 고정익 무인기 → 자연 소음 → 대형 헬기 순으로 전환합니다. 2.5배속 재생.</sub>

</div>

---

## 프로젝트 배경 및 목적

산악 지형의 전진기지(FOB)에서 저고도로 침투하는 소형 무인기와 회전익기를 음향으로 조기 탐지할 때, 기존의 **위상차 전용 방향 추정(SRP-PHAT·단순 TDOA)** 과 **단일 거점 배열**은 두 가지 구조적 한계를 가집니다.

1. **비표적 자연음에 의한 오경보(False Alarm)**: 능선 돌풍이나 수목 위 새소리처럼 공간상 특정 방향에서 도달하는 비표적 음원도 마이크 간 위상 일관성을 가지므로, 소리의 내용(스펙트럼·시간 변조)을 구분하지 못하면 허위 3D 표적 궤적이 생성됩니다.
2. **장거리 기하학적 정밀도 저하(GDOP) 및 지면 반사 간섭**: 기지 내부의 좁은 기선(3노드)만으로는 800 m 밖 음원의 광선 교차각이 급격히 좁아지고, 지면·사면 1차 반사파가 고각 추정을 왜곡합니다.

**AeroSELD**는 이를 해결하기 위해 **① 음향 내용과 공간 위상을 동시 학습한 최신 경량 AI SELD 모델(`Conformer + Multi-ACCDOA`)** 과 **② 3 km 산악 지형 시야·GDOP 기반으로 최적 배치된 `7노드 다층(분산) 센서 네트워크`** 를 실시간 UDP 루프로 통합한 엔드투엔드 시뮬레이터입니다.

- **음향 내용 + 공간 위상 통합 입력**: 8채널 정육면체 어레이(`±0.10 m`)에서 **Log-Mel 스펙트로그램·하모닉 대비(음향 내용)** 와 **SALSA-Lite 3축 정규화 위상속도·7쌍 서브샘플 광대역 GCC-PHAT(공간 방향)** 총 18채널 특징을 추출합니다.
- **Depthwise Separable Conformer + Multi-ACCDOA**: 채널(SE)·주파수(Axial MHSA)·시간(Macaron Conformer) 어텐션을 결합한 **55.5만 파라미터** 경량 네트워크가 클래스별 3D 직교 벡터를 단일 텐서로 출력하며, 벡터의 **L2 Norm($\|\mathbf{v}\|_2$)** 으로 클래스 활성 신뢰도를, 정규화 벡터($\mathbf{v}/\|\mathbf{v}\|_2$)로 3D 방위각·고각(DOA)을 동시에 추정합니다.
- **다층(7노드) 오경보 차단 및 강건 삼각측량**: 중앙과 반경 400–650 m 능선에 분산된 7개 노드의 추론 결과를 중앙 융합 서버로 수집해, 다수 노드가 `Ambient_Clutter`로 식별하면 즉시 삼각측량을 차단(`CLUTTER REJECTED`)하고, 비행체로 식별된 유효 노드 광선만 모아 **RANSAC 이상치 제거 + 거리·신뢰도 가중 최소제곱(WLS)** 으로 3D 좌표를 복원합니다.

<table>
  <tr>
    <td><img src="docs/media/aerial_weathered.png" alt="3 km 산악 지형과 전진기지 조감도" width="480" /></td>
    <td><img src="docs/media/gate_weathered.png" alt="웨더링을 적용한 산악 전진기지의 정문" width="480" /></td>
  </tr>
  <tr>
    <td colspan="2" align="center"><img src="docs/media/yard.png" alt="기지 마당에서 본 산악 능선과 센서 마스트" width="960" /></td>
  </tr>
</table>

---

## 시스템 아키텍처

```mermaid
flowchart TD
    T["3 km 산악 지형<br/>높이 격자"] --> P["7노드 최적 배치<br/>(GDOP · 시야)"]
    P --> U["UE 5.8 시뮬레이션<br/>비행 궤적 · F1~F4 전환"]
    U -->|"장면·기종 UDP (5 Hz)"| A["4종 음향 합성<br/>(도플러 · 1차 반사)"]
    A --> F1["18ch 특징 추출<br/>(Log-Mel · SALSA · GCC)"]
    F1 --> C["DS-Conformer<br/>(채널·주파수·시간)"]
    C --> M["Multi-ACCDOA<br/>(클래스 ∥v∥₂ + 3D DOA)"]
    M --> G{"중앙 클러터 게이트<br/>(7노드 합의)"}
    G -->|"비표적 판별"| R["오경보 차단<br/>(CLUTTER REJECTED)"]
    G -->|"유효 비행체 노드"| L["RANSAC + WLS<br/>3D 삼각측량"]
    R -->|"식별·신뢰도·5Hz XAI UDP"| H["UE 5.8 HUD<br/>72% 3D 뷰 · 28% 사이드바"]
    L -->|"3D 좌표·식별·5Hz XAI UDP"| H
    H --> S["SPLIT · RADAR · SIGNAL"]
```

### 관제 사이드바 (`72%` 가림 없는 3D 뷰포트 + `28%` 도킹 계기판)

| 탭 (`Tab` / 클릭) | 오른쪽 28% 다크 전술 패널 구성 |
| --- | --- |
| `[1: SPLIT]` | 상단에 **7노드 다중 반구 레이더**, 하단에 대표 노드의 **실시간 오실로스코프(72 ms)** · **24밴드 로그 스펙트럼(`30Hz~5kHz`)** · **Multi-ACCDOA $\|\mathbf{v}\|_2$ 게이지 & 7노드 합의 배지**를 동시 표시합니다. |
| `[2: RADAR]` | 7노드 다중 반구 레이더를 크게 확대하고 수평 거리·고도·RANSAC 3D 추정 좌표 및 7노드 합의 투표를 표시합니다. |
| `[3: SIGNAL]` | 7개 센서 노드(`C, N1~N6`) 각각의 실시간 32포인트 파형과 개별 클래스 분류·채택 상태(`INLIER / CLUTTER / OUTLIER`)를 나란히 비교합니다. |

### 4종 음향 시그니처 물리 모델 (`F1 ~ F4` 실시간 전환)

| 런타임 키 | 클래스 ID | HUD 라벨 | 음향 물리 및 스펙트럼 특성 |
| :---: | --- | :---: | --- |
| `F1` | `Quadcopter_Small` | `QUAD-UAV` | `180~380 Hz` 4로터 비동기 기본 블레이드 통과 주파수(BPF) + 고주파 하모닉 빗살·와류음 |
| `F2` | `FixedWing_UAV` | `FIXED-UAV` | `90~160 Hz` 연속 피스톤·프로펠러 엔진 저주파 배음 + 접근 상대속도 도플러 편이 |
| `F3` | `Helicopter_Heavy` | `HEAVY-HELI` | `20~35 Hz` 강한 저주파 메인로터 블레이드 슬랩(BVI) 진폭 변조 + 테일로터 배음 |
| `F4` | `Ambient_Clutter` | `CLUTTER` | 산악 돌풍(저주파 난류·수관 마찰 광대역 잡음) + 새소리(`2.3~7.0 kHz` FM 처프) 비표적 간섭음 |

### 주요 모듈 구성

| 구성 요소 | 경로 | 역할 |
| --- | --- | --- |
| 4종 음향 시그니처 합성기 | [`seld/acoustic_signatures.py`](seld/acoustic_signatures.py) | GPU 배치 학습용 및 5 Hz 실시간 위상 연속 스트리밍 음원 합성 |
| Conformer + Multi-ACCDOA 모델 | [`seld/aeroseld_conformer.py`](seld/aeroseld_conformer.py) | 18채널 Log-Mel/SALSA-Lite/GCC-PHAT 특징 추출, DS-Conformer, ADPIT 학습·추론 |
| 사전 학습 가중치 (`555K` params) | [`seld/weights/aeroseld_conformer.pt`](seld/weights/aeroseld_conformer.pt) | 거리·SNR·도플러·1차 반사·다중 중첩 조건으로 학습된 즉시 추론 체크포인트 |
| 7노드 AI 중앙 융합 & UDP 브릿지 | [`_orca_workspace/04_sim_bridge/`](_orca_workspace/04_sim_bridge/) | `ue5_acoustic_bridge.py`, `fob_doa.py`, `fob_fusion.py` 클러터 차단 및 RANSAC/WLS |
| UE 5.8 C++ 런타임 & 도킹 사이드바 | [`DroneSim/Plugins/AeroAcoustics/`](DroneSim/Plugins/AeroAcoustics/) | `F1~F4`·`F5`·`4` 전환, `72%/28%` 비가림 분할 뷰, 7노드 레이더와 XAI 오실로스코프·스펙트럼 HUD |

---

## 실측 벤치마크

기존 합성 조건의 AI 식별·SNR·위치 오차 측정은 `py -3.13 _orca_workspace/04_sim_bridge/benchmark_aeroseld.py`로 다시 실행할 수 있으며 상세 조건과 물리적 분석은 **[AI SELD 상세 벤치마크](docs/ai-seld-benchmark.md)** 에 문서화되어 있습니다.

### 합성 입력과 홀드아웃 WAV 비교

도메인 적응 후 동일 7노드 비행 경로에서 두 입력의 클래스 정확도는 모두 100%였습니다. 쿼드콥터의 유효 3D 위치 추정은 합성 59/81회(중앙 오차 54.93 m), WAV 81/81회(65.32 m)였습니다. 홀드아웃 새소리와 돌풍의 클러터 차단율은 각각 100%였습니다. 모노 녹음은 시뮬레이션에서 8채널로 공간화했습니다. [비교표와 재현 명령](docs/ai-seld-benchmark.md#입력-도메인-비교)

### 1. 1.4 km 산악 접근 비행 기종별 AI 식별 · 오경보 차단 · 3D 위치 추정

지면 1차 반사 계수 `0.45`, 북동쪽 `1,400 m` → 기지 상공 `25 m` 접근 비행(패스당 추론 81프레임) 기준 7노드 중앙 AI 융합과 기존 3노드 기준선의 비교 결과입니다.

| 시그니처 (`F1~F4`) | 7노드 식별 정확도 | 평균 신뢰도 | 오경보 차단율 | 오탐 3D FIX | 7노드 유효 FIX (1.4–0.8 km / 0.8–0.3 km 중앙 오차) | 3노드 기준선 유효 FIX (동일 구간 중앙 오차) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `Quadcopter_Small` | **100.0%** | 100.0% | 0.0% | 0건 | **67회** (90.6 m / **27.7 m**) | 9회 (장·중거리 미검출) |
| `FixedWing_UAV` | **100.0%** | 100.0% | 0.0% | 0건 | **81회** (**39.9 m** / **18.5 m**) | 30회 (323.0 m / 77.3 m) |
| `Helicopter_Heavy` | **100.0%** | 100.0% | 0.0% | 0건 | **50회** (156.1 m / 97.3 m) | 4회 (341.8 m / 미검출) |
| `Ambient_Clutter` | **100.0%** | 97.1% | **100.0%** | **0건** | **0회 (`CLUTTER REJECTED`)** | **0회 (`CLUTTER REJECTED`)** |

- **장거리(`1,400–800 m`) 3D 위치 오차 87.6% 감소**: `FixedWing_UAV` 기준 기존 3노드 중앙 오차 `323.0 m`(8회)에서 7노드 분산 융합 **`39.9 m`(36회 전 프레임 유효)** 로 오차가 줄었으며, 중거리 계곡 구간(`800–300 m`)에서는 **`18.5 m`**(`Quadcopter_Small` **`27.7 m`**)를 기록했습니다(음속 전파 지연 동안 기체가 이동한 물리적 거리가 포함된 수치).
- **방향성 자연 간섭음 오경보 100% 차단**: 새소리와 돌풍이 비행 경로를 따라 이동하며 7개 노드에 일관된 도달 시간차를 형성하더라도 음향 내용 게이트가 81프레임 전량을 `CLUTTER REJECTED`로 차단했습니다.

### 2. 다중 SNR 잡음 내성 및 실시간 추론 속도

| 마이크 SNR | `+20 dB` | `+10 dB` | `0 dB` | `-5 dB` | `-10 dB` | 10어레이(80ch) 동시 추론 지연 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| **7노드 분류 정확도** | **100.0%** | **100.0%** | **100.0%** | **100.0%** | **100.0%** | **RTX 3060 Ti: `7.73 ms`** (`0.77 ms/노드`) |
| **클러터 차단율** | **100.0%** | **100.0%** | **100.0%** | **100.0%** | **100.0%** | **CPU (Py 3.13): `33.57 ms`** (`3.36 ms/노드`) |
| **단일 노드 DOA 중앙값** | **3.70°** | **3.70°** | **4.36°** | **5.62°** | **8.60°** | 5 Hz 주기 `200 ms` 대비 **6.0×~25.9× 실시간** |

<div align="center">
<img src="docs/media/doa_multi_hemisphere.png" alt="1인칭 시점과 7노드 다중 반구 레이더 화면" width="960" />

<sub>1인칭 지상 시점과 우측 하단 7노드 다중 반구 레이더(550 m 탐지 반구 중첩 단면 및 RANSAC 인라이어 광선 시각화). [기존 MaskSrp 기준선 보고서](_orca_workspace/04_sim_bridge/doa_network_report.md)</sub>
</div>

### 3. UE 5.8 그래픽 및 프레임 시간

RTX 3060 Ti, `1920 × 1080`, Epic 품질, UE Development Standalone 측정 결과입니다([그래픽 벤치마크 상세](docs/graphics-benchmark.md)).

| 측정 지점 | 초기 상태 | 최적화 및 웨더링 | 최종 3 km 산악 맵 |
| --- | ---: | ---: | ---: |
| 외곽 숲길 | 26 fps | 92 fps | **89 fps** |
| 기지 마당 | 59 fps | 97 fps | **94 fps** |
| 게임 VRAM | — | 약 3.2 GB | **약 3.2 GB** |

---

## 빠른 시작

**Windows 10/11**, **Unreal Engine 5.8**, **Visual Studio C++ 빌드 도구(Windows SDK)**, **Python 3.13**, **Git LFS**가 필요합니다. 처음 클론한 경우 `git lfs pull`로 에셋을 받고 [외부 에셋 안내](docs/unreal-assets.md)를 확인하세요.

저장소 루트에서 PowerShell 터미널 두 개를 열어 실행합니다.

```powershell
# 터미널 1 · 8채널 음향 합성 + Conformer Multi-ACCDOA 추론 + 7노드 중앙 융합 서버
py -3.13 -m pip install -r requirements.txt
py -3.13 .\_orca_workspace\04_sim_bridge\ue5_acoustic_bridge.py --fob --audio-source hybrid
```

```powershell
# 터미널 2 · AeroAcoustics C++ 플러그인 빌드 및 3 km 산악 맵 Standalone 실행
& .\_orca_workspace\04_sim_bridge\Start-FobBenchmark.ps1
```

로컬 16 kHz 모노 PCM16 루프를 `_orca_workspace/04_sim_bridge/assets/wav/quadcopter/`와 `clutter/`에 둡니다. `4` 키의 프리셋 파일명은 `drone_small_249g.wav`와 `drone_large_matrice300.wav`입니다. `hybrid`는 클래스·프리셋에 대응하는 WAV가 있으면 사용하고, 없으면 수식 합성으로 전환합니다. `synthetic`은 합성으로 시작하고 `wav`는 지정된 클래스·프리셋의 WAV를 요구합니다. WAV와 외부 음원 팩은 로컬에서 관리합니다.

브릿지는 5 Hz로 연속 청크를 만들고, 이동에 따른 전파 지연의 기울기로 도플러를 적용합니다. 각 마이크에서 ±0.10 m 정육면체 배열의 서브샘플 시간차, 1차 지면 반사, 거리 감쇠, 배경 잡음을 계산합니다.

### 런타임 조작 키

| 키 | 동작 |
| :---: | --- |
| `F1` | **`Quadcopter_Small`** (`[QUAD-UAV]`, 180–380 Hz BPF + 고주파 배음) 시그니처로 즉시 전환 |
| `F2` | **`FixedWing_UAV`** (`[FIXED-UAV]`, 90–160 Hz 연속 엔진음 + 도플러) 시그니처로 즉시 전환 |
| `F3` | **`Helicopter_Heavy`** (`[HEAVY-HELI]`, 20–35 Hz 저주파 블레이드 슬랩) 시그니처로 즉시 전환 |
| `F4` | **`Ambient_Clutter`** (`[CLUTTER] REJECTED`, 산악 돌풍 + 새소리 오경보 차단 테스트)로 즉시 전환 |
| `1` / `2` | 기지 상공 저속 순환(`1`) / 북동쪽 1.4 km 고속 산악 접근 비행(`2`) 전환 |
| `3` | 기지 남쪽 상공 고정 조감도 ↔ 지상 1인칭 시점 전환 |
| `4` | 소형 ↔ 대형 쿼드콥터 메시와 대응 WAV 프리셋 전환 |
| `F5` | 합성 ↔ WAV 우선 전환. 좌측 상단 HUD에 브릿지가 확인한 `SRC: SYNTH` 또는 `SRC: REAL-WAV` 표시 |
| `Tab` / `R` | 우측 28% 관제 사이드바 탭 순환 (`SPLIT` → `RADAR` → `SIGNAL` → `SPLIT`) |
| 사이드바 탭 클릭 | 마우스 커서가 표시된 조감도(`3`)에서 상단 탭을 직접 클릭해 전환 |
| `L` | HUD 표시 언어를 영어 ↔ 한국어로 실시간 전환 |
| `V` | 3노드 기준선 디버그 시선 표시 |
| `WASD` / 마우스 / `Space` | 지상 1인칭 이동 / 시점 회전 / 점프 |

`Start-FobBenchmark.ps1 -CaptureDemoWebp`를 실행하면 브릿지와 연동된 조감도 비행을 외부 캡처해 `docs/media/live-demo.webp`(2.5배속)를 재생성합니다([상세 실행 가이드](_orca_workspace/04_sim_bridge/FOB_BENCHMARK.md)).
