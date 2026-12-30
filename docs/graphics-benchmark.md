# 그래픽 벤치마크

RTX 3060 Ti, 1920 × 1080, ScreenPercentage 100, Epic 품질, 쿠킹하지 않은 UE Development Standalone에서 측정했다. VRAM은 UE 프로세스의 `GPUMem/LocalUsedMB` 값이다.

| 단계 | 숲길 정지 / 보행 | 마당 정지 / 보행 | 숲길 정지 VRAM |
| --- | ---: | ---: | ---: |
| 초기 맵 | 26 / — fps | 59 / — fps | 3,887 MB |
| 애니메이션·VSM 최적화 | 79 / — fps | 99 / — fps | 3,276 MB |
| 웨더링 적용 스냅샷 | 92 / 85 fps | 97 / 92 fps | 3,270 MB |
| 최종 3 km 지형 | 89 / 83 fps | 94 / 91 fps | 3,272 MB |

초기 대비 최적화 수치는 최적화 전 3회, 후 4회의 중앙값이다. 웨더링 값은 `weathered` 캡처, 3 km 값은 `map3km_a`와 `map3km_b` 두 실행의 집계다. 이 수치는 환경 렌더링 프로파일이며 Python 융합 서버 부하를 포함하지 않는다.

측정 명령은 [fob_perf.py](../DroneSim/Content/Python/fob_perf.py) 상단에 있으며, [fob_perf_report.py](../DroneSim/Tools/fob_perf_report.py)가 `DroneSim/Saved/perf/`의 프레임·스레드·VRAM 통계를 집계한다.
