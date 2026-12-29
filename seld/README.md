# 소리로 드론을 찾아 카메라를 돌리는 SELD 실험

마이크 8개로 드론이 있는지와 어느 방향인지를 추정하고, 그 방향으로 PTZ 카메라를 돌린다. 드론 위치가 붙은 실제 녹음은 학습에 쓰지 않고 평가에만 썼다.

## 결과 (시험용 실제 녹음 30개, 2초 창 2,152개)

방위 오차 10° 이내 비율과 평균 정밀도(AP)는 녹음별 값의 평균이다. 최종 모델은 초기값이 다른 3개의 평균이다.

| 방법 | 10° 이내 | AP | 거짓 경보 1%일 때 드론 탐지 |
|---|---|---|---|
| 기준선 SRP-PHAT (1000~7000Hz) | 76.9% | 0.701 | 5% |
| CRNN, 단순 가상 소리 | 42.8% | 0.311 | |
| CRNN, 현실에 가까운 가상 소리 | 44.7% | 0.342 | |
| 마스크+SRP, 단순 가상 소리 | 80.7% | 0.757 | 37% |
| 마스크+SRP, 현실에 가까운 가상 소리 | **86.5%** | **0.829** | 3% |
| 마스크+SRP, + 실제 드론음 | 82.7% | 0.783 | 27% |
| **최종: 마스크+SRP, + 실제 드론음 + 실제 야외 소음** | 83.7% | 0.795 | **54%** |

- 기준선과의 차이: +6.8%p, 녹음을 다시 뽑아 구한 95% 구간은 +3.1~+11.1%p. 16개 녹음에서 이기고 1개에서 졌다.
- 방향만 보면 실제 소음을 넣지 않은 모델이 2.8%p 높다(95% 구간 +0.3~+5.9). 최종 모델은 시험용을 열기 전에 개발용 결과로 정했고, 바꾸지 않았다. 드론이 없을 때 조용해야 경보로 쓸 수 있기 때문이다.
- 추적을 붙이면 10° 이내 비율은 기준선 79.1%, 최종 모델 84.7%다(차이의 95% 구간 +0.7~+11.7%p).
- PTZ(화각 30°, 0.2초마다 명령, 초당 최대 60° 회전) 화면 안에 드론이 있던 비율: 기준선 82%, 모델(s0) 89%.

## 한계

- **시험용 녹음은 두 날, 한 배열, 한 데이터셋이다.** 30개 중 27개가 같은 날이다. 다른 날(29일) 녹음 3개만 보면 기준선 37%, 모델 46%로 둘 다 낮다.
- **거짓 경보는 다른 데이터로 쟀다.** DDL에는 드론이 없는 구간이 없어 RealMAN의 두 장소(Terrace1, Roadside1, 창 2,360개)를 썼다. 녹음 장비가 달라 모델이 장비의 차이를 일부 이용했을 수 있다. 문턱도 같은 소음에서 정했으므로 실제 현장의 경보율은 다시 재야 한다.
- 거짓 경보 1%에서 110m보다 먼 드론은 5%만 잡는다.
- 확률 0.5는 문턱으로 쓸 수 없다(최종 모델의 거짓 경보 10~32%).
- 마이크 위치는 공개되지 않아 개발용 녹음 2개에서 역산한 값이다. 기준선과 모델이 같은 값을 쓴다.
- 개발용 녹음이 5개뿐이라 작은 차이는 구분하지 못한다. 종류 구분(드론/차량)은 가상 소리로만 평가했다.
- 시연 화면은 가상이고 실제 PTZ 장비는 연결하지 않았다. 드론 자세는 이동 방향으로 가정했다.

## 데이터에서 찾은 문제 (DDL)

- `290321-T004`의 뒤쪽 2,009조각과 `290321-T005`의 620조각은 앞부분과 바이트까지 같은 복사본인데 정답 위치가 다르다. 뒤쪽 사본을 뺐다(`ddl.py`).
- 크기가 다른 빈 파일과 뭉친 파일은 쓰지 않았다. 남은 0.1초 조각은 55,508개다.
- `310321-T006`과 `T011`은 추정 방위가 정답에서 일정하게 10~11° 벗어난다. 시각이 약 5초 어긋난 것으로 추정하지만 확인할 방법이 없어 고치지 않고 그대로 채점했다.

## 구조

| 파일 | 하는 일 |
|---|---|
| `doa.py`, `ptz.py` | 마이크 4개 가상 실험: GCC-PHAT, SRP, PTZ 화면 계산 |
| `scenes.py`, `field.py` | 학습용 가상 소리. `field.py`는 로터, 땅 반사, 공기 흡음, 바람, 방해음, 센서 오차를 넣는다 |
| `voices.py`, `noise_bank.py` | 실제 드론음, 배경음, 다채널 야외 소음 준비 |
| `ddl.py`, `calibrate.py` | 실제 녹음 읽기, 공개되지 않은 마이크 위치 역산 |
| `seld.py` | CRNN(ACCDOA). 배열이 바뀌면 다시 학습해야 한다 |
| `masksrp.py` | 신경망은 믿을 시간·주파수만 고르고, 방향은 마이크 위치의 물리식으로 계산한다. 배열이 바뀌어도 그대로 쓴다 |
| `train_field.py`, `evaluate_ddl.py`, `false_alarm.py` | 학습, 실제 녹음 평가와 추적, 거짓 경보 측정 |
| `demo.py`, `../DroneSim/Content/Python/forest.py` | 통합 시연과 언리얼 촬영 |

## 실행

CUDA용 PyTorch가 필요하다(RTX 3060 Ti 8GB에서 확인, 모델 하나 학습에 약 15분). 데이터는 `D:/datasets` 아래에 둔다. 아래 명령은 `seld` 폴더에서 실행한다.

```powershell
..\.venv\Scripts\python.exe -m pip install torch --index-url https://download.pytorch.org/whl/cu132

# 데이터 준비
..\.venv\Scripts\python.exe ddl.py
..\.venv\Scripts\python.exe calibrate.py
..\.venv\Scripts\python.exe voices.py drones
..\.venv\Scripts\python.exe voices.py others
uv run --no-project --python 3.13 --with soundfile --with numpy python noise_bank.py
uv run --no-project --python 3.13 --with soundfile --with numpy python noise_bank.py --unseen

# 최종 모델 학습. 소음 폴더는 SSD에 복사해 두고 쓴다(HDD에서는 GPU가 대부분 논다)
..\.venv\Scripts\python.exe train_field.py mask_noise_s0 --real --noise D:\datasets\RealMAN --seed 0

# 평가
..\.venv\Scripts\python.exe evaluate_ddl.py --split test --models mask_noise_s0
..\.venv\Scripts\python.exe false_alarm.py mask_noise_s0 --split test --noise D:\datasets\RealMAN\unseen

# 시연: 계획 -> 언리얼에서 forest.py 실행 -> 영상
..\.venv\Scripts\python.exe demo.py mask_noise_s0
..\.venv\Scripts\python.exe demo.py --film

# 테스트
..\.venv\Scripts\python.exe -X utf8 -m unittest
```

개발용 녹음 5개는 `evaluate_ddl.py`의 `DEV`에 있다. 모델과 추적 설정은 이 5개로만 골랐다. 시험용은 기준선을 만드는 동안 주파수 대역을 정하기 전에 한 번 본 적이 있고, 학습한 모델로는 최종 방식을 정한 뒤에 열었다.

## 데이터 출처

- [DDL](https://zenodo.org/records/6459183): 실제 야외 드론 녹음, CC BY 4.0
- DroneNoise Database (University of Salford): 드론음, CC BY 4.0
- SONYC-Backgrounds: 도시 배경음, CC BY 4.0
- [RealMAN](https://huggingface.co/datasets/AISHELL/RealMAN): 다채널 야외 소음, CC BY 4.0
- Poly Haven `fir_sapling_medium`, `forest_floor`: 언리얼 장면, CC0

참고한 방법: 마스크로 고른 SRP-PHAT([2302.10147](https://arxiv.org/abs/2302.10147)), 가상 데이터의 현실감([2211.16958](https://arxiv.org/abs/2211.16958)), RealMAN([2406.19959](https://arxiv.org/abs/2406.19959)), 드론 없는 구간 학습([2508.00307](https://arxiv.org/abs/2508.00307)).
