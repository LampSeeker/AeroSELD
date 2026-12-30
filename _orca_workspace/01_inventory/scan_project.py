import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


REPO_ROOT = Path(__file__).resolve().parents[2]
GENERATED_DIRS = {".git", "__pycache__", "binaries", "deriveddatacache", "intermediate", "saved"}
PACKAGE_EXTENSIONS = {".uasset", ".umap"}
CONFIG_KEYS = {
    "DefaultEngine.ini": {
        "EditorStartupMap", "GameDefaultMap", "r.DefaultFeature.AutoExposure",
        "DefaultGraphicsRHI", "D3D12TargetedShaderFormats",
    },
    "DefaultInput.ini": {"DefaultPlayerInputClass", "DefaultInputComponentClass"},
}


def project_files(project: Path) -> list[Path]:
    def raise_scan_error(error: OSError) -> None:
        raise error

    files = []
    for folder, directories, names in os.walk(project, onerror=raise_scan_error):
        directories[:] = [name for name in directories if name.lower() not in GENERATED_DIRS]
        files.extend((Path(folder) / name).relative_to(project) for name in names)
    return sorted(files, key=lambda path: path.as_posix().casefold())


def render_report(root: Path) -> str:
    project = root / "DroneSim"
    descriptor_path = project / "DroneSim.uproject"
    descriptor = json.loads(descriptor_path.read_text(encoding="utf-8-sig"))
    files = project_files(project)
    content = [path for path in files if path.parts[0] == "Content"]
    packages = [path for path in content if path.suffix.lower() in PACKAGE_EXTENSIONS]
    maps = [path for path in packages if path.suffix.lower() == ".umap"]
    plugins = sorted(descriptor.get("Plugins", []), key=lambda plugin: plugin["Name"].casefold())
    root_entries = sorted(root.iterdir(), key=lambda path: path.name.casefold())

    lines = [
        "# AeroSELD 프로젝트 인벤토리", "",
        "`scan_project.py`가 작업 트리에서 생성합니다. 저장소 루트에서 "
        "`python _orca_workspace/01_inventory/scan_project.py`를 실행하면 갱신됩니다.", "",
        "에디터가 분류한 에셋은 [Unreal 에셋 인덱스](ue_asset_index.md)에 기록됩니다. "
        "`DroneSim`을 Unreal Editor에서 열면 시작 시 인덱스가 갱신됩니다.", "",
        "## 저장소 루트", "",
    ]
    lines.extend(f"- `{path.name}{'/' if path.is_dir() else ''}`" for path in root_entries
                 if path.name.lower() not in GENERATED_DIRS)
    lines.extend([
        "", "## Unreal 프로젝트 설정", "",
        "출처는 `DroneSim/DroneSim.uproject`입니다. `EngineAssociation`은 프로젝트에 "
        "지정된 엔진이며 설치된 빌드의 패치 버전은 에디터에서 확인해야 합니다.", "",
        f"- `EngineAssociation` = `{descriptor.get('EngineAssociation', '미지정')}`",
        f"- `.uproject` 형식 `FileVersion` = `{descriptor.get('FileVersion', '미지정')}`", "",
        "| `.uproject` 플러그인 | 선언 상태 |", "| --- | --- |",
    ])
    for plugin in plugins:
        enabled = plugin.get("Enabled")
        state = {True: "활성", False: "비활성"}.get(enabled, "미지정")
        lines.append(f"| `{plugin['Name']}` | {state} |")
    if not plugins:
        lines.append("| 없음 | 명시 선언 없음 |")
    lines.extend([
        "", "엔진 기본 활성화, 플러그인 의존성, 에디터에 로드된 플러그인은 이 표의 범위 밖입니다.", "",
        "### 주요 설정값", "",
    ])
    for filename, keys in CONFIG_KEYS.items():
        config_path = project / "Config" / filename
        if not config_path.is_file():
            lines.append(f"- `Config/{filename}` 파일 없음")
            continue
        for line in config_path.read_text(encoding="utf-8-sig").splitlines():
            key, _, value = line.strip().partition("=")
            if key.lstrip("+-!.").strip() in keys:
                lines.append(f"- `Config/{filename}` · `{key.strip()}` = `{value.strip()}`")

    lines.extend([
        "", "## `DroneSim/Content`", "",
        f"파일 {len(content)}개. Unreal 패키지 {len(packages)}개 중 `.uasset` "
        f"{len(packages) - len(maps)}개, `.umap` {len(maps)}개.", "",
        "`/Game` 경로는 디스크의 패키지 경로에 대응합니다. 개별 오브젝트 클래스, 참조, "
        "리다이렉터, 에디터 로드 여부는 Unreal Asset Registry에서 확인해야 합니다.", "",
        "| 패키지 경로 | 파일 유형 |", "| --- | --- |",
    ])
    lines.extend(f"| `/Game/{path.relative_to('Content').with_suffix('').as_posix()}` "
                 f"| `{path.suffix.lower()}` |" for path in packages)
    if not packages:
        lines.append("| 없음 | 패키지 파일 없음 |")
    other_content = [path for path in content if path.suffix.lower() not in PACKAGE_EXTENSIONS]
    lines.extend(["", "### Content 내 기타 파일", ""])
    lines.extend(f"- `{path.as_posix()}`" for path in other_content)
    if not other_content:
        lines.append("- 없음")

    other_files = [path for path in files if path.parts[0] != "Content"]
    lines.extend(["", "## `DroneSim/`의 Content 외 파일", ""])
    lines.extend(f"- `{path.as_posix()}`" for path in other_files)
    skipped = ", ".join(f"`{name}`" for name in sorted(GENERATED_DIRS))
    lines.extend(["", f"스캔 파일 합계는 {len(files)}개입니다. 스캔에서 제외한 디렉터리 이름은 {skipped}입니다."])
    return "\n".join(lines) + "\n"


def main() -> None:
    report = render_report(REPO_ROOT)
    output = Path(__file__).with_name("project_status.md")
    with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=output.parent,
                            delete=False) as temporary:
        temporary_path = Path(temporary.name)
        try:
            temporary.write(report)
            temporary.close()
            temporary_path.replace(output)
        finally:
            temporary_path.unlink(missing_ok=True)
    print(output.relative_to(REPO_ROOT))


if __name__ == "__main__":
    main()
