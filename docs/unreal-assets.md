# Unreal 맵의 외부 에셋 준비

Git LFS로 `L_MountainFOB.umap`, 직접 제작한 FOB 모듈·FBX, 재질 그래프, PCG 그래프, 지형 마스크를 받는다. 뷰포트와 레이더를 같은 씬에서 재현하려면 사용 권한이 있는 로컬 에셋을 다음 패키지 경로에 준비한다.

| 프로젝트 내 경로 | 내용 |
| --- | --- |
| `DroneSim/Content/FOB/Fab/`, `DroneSim/Content/FOB/Props/` | 기지 지면·잔해·식생 스캔과 소품 |
| `DroneSim/Content/Megascans/`, `DroneSim/Content/Megaplant_Library/` | 언리얼에 가져온 Quixel 스캔과 가문비 Megaplant |
| `DroneSim/Content/FirstPerson/`, `DroneSim/Content/Characters/`, `DroneSim/Content/Input/` | 맵 에디터 플레이용 UE 5.8 First Person 템플릿 콘텐츠 |

기존 로컬 씬이 있으면 이 폴더만 섞지 말고 그대로 복사해 UE 패키지 경로를 유지한다. 새로 구성할 때는 [Fab 에셋 목록](../_orca_workspace/01_inventory/fab_shopping_list.md)과 [소품 임포트 스크립트](../DroneSim/Content/Python/fob_assets.py)의 경로표를 사용한다. Fab 및 Quixel 원본은 각 계정으로 확보한다. [Fab 라이선스](https://www.fab.com/eula)

하늘 HDRI인 Overcast Soil (Pure Sky)는 Poly Haven의 CC0 자료다. [HDRI 출처](https://polyhaven.com/a/overcast_soil_puresky)

## 맵 재생성

로컬 임포트 에셋을 준비한 뒤 `DroneSim/Tools/fob_terrain.py`로 지형 및 마스크를 생성하고, UE 에디터에서 Datasmith Importer 플러그인을 켠 후 Output Log에 `py fob_build.py`를 실행한다. 스크립트가 저장한 맵으로 검증한다. 임포트와 각 단계의 조건은 [fob_build.py](../DroneSim/Content/Python/fob_build.py)와 [벤치마크 안내](../_orca_workspace/04_sim_bridge/FOB_BENCHMARK.md)를 참고한다.
