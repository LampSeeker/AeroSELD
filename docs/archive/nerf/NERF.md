# ONE COIN NeRF Lab

CPU에서도 실행 가능한 소형 신경 방사장 PoC. 방향 의존 색상을 생략한 Lambertian radiance field이며, 위치 인코딩과 MLP, 미분 가능한 volume rendering을 직접 구현한다. 실제 사진 대신 알려진 카메라 위치에서 합성한 두 구체의 RGB 관측값으로 학습한다. 학습에는 구체의 3D 정답을 직접 제공하지 않는다.

## Windows PowerShell

Python 3.11 권장. 아래 명령은 이 폴더(`docs/archive/nerf/`)에서 실행한다.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r ..\..\..\requirements.txt
.\.venv\Scripts\python.exe lab.py --steps 800 --out output
.\.venv\Scripts\python.exe -m unittest -v
```

CUDA 지원 PyTorch가 설치된 환경에서는 `--device cuda` 사용 가능(미검증).

## 비교 실험

```powershell
python lab.py --width 16 --steps 800 --out small
python lab.py --width 48 --steps 800 --out baseline
```

동일한 Python 환경에서 실행한다. metrics.json의 PSNR, 파라미터 수, 시간을 비교한다. 시간은 학습 시작부터 결과 저장까지이며 순수 렌더링 지연은 아니다.

## 결과

reference.png: 학습에 사용하지 않은 시점의 정답. novel_view.png: 모델의 렌더링. weights.pt: 학습된 가중치. metrics.json: 실행 조건과 결과.

## 검증 및 범위

동봉 demo는 Linux CPU, PyTorch 2.10.0+cpu에서 `python lab.py --steps 500 --size 32 --out demo`로 실제 생성. 12개 학습 시점과 1개 별도 평가 시점. 성공 기준: 유한한 출력, 학습 및 저장 성공, 평가 PSNR 20 dB 이상. 단위 테스트 3개 수행. 합성 장면 결과를 실제 항공 영상 성능으로 해석하지 않는다. Windows/CUDA/Pi 5, 실제 사진, 카메라 자세 추정, SLAM, 3DGS, 모델 증류 및 양자화는 미검증 또는 미구현. /no-comments 자체 검토: 불필요한 코드 주석 없음. pstack 패키지 지침과 원본 색인 확인; upstream 원문 및 Cursor 전용 에이전트 미실행.
