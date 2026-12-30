from collections import Counter, defaultdict
from pathlib import Path
from tempfile import NamedTemporaryFile

import unreal


def main() -> None:
    output = Path(__file__).resolve().with_name("ue_asset_index.md")
    content = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_content_dir()))
    packages = sorted(
        (path.relative_to(content) for path in content.rglob("*")
         if path.suffix.lower() in {".uasset", ".umap"} and path.is_file()),
        key=lambda path: path.as_posix().casefold(),
    )

    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    registry.scan_paths_synchronous(["/Game"])
    assets_by_package = defaultdict(list)
    for asset in registry.get_assets_by_path("/Game", recursive=True, include_only_on_disk_assets=True) or []:
        package = str(asset.package_name)
        name = str(asset.asset_name)
        asset_class = asset.asset_class_path
        class_name = str(asset_class.asset_name)
        class_path = f"{asset_class.package_name}.{class_name}"
        assets_by_package[package.casefold()].append((name, f"{package}.{name}", class_name, class_path))

    rows = []
    class_counts = Counter()
    missing = []
    for path in packages:
        package = f"/Game/{path.with_suffix('').as_posix()}"
        assets = assets_by_package[package.casefold()]
        if not assets:
            missing.append(path.as_posix())
            rows.append(f"| `{path.as_posix()}` | 미확인 | 미확인 | 미확인 | 미확인 |")
        for name, object_path, class_name, class_path in sorted(assets):
            class_counts[class_name] += 1
            rows.append(f"| `{path.as_posix()}` | `{name}` | `{object_path}` | `{class_name}` | `{class_path}` |")

    lines = [
        "# DroneSim Unreal 에셋 인덱스", "",
        "Unreal Editor가 `/Game`의 디스크 패키지와 Asset Registry를 대조해 생성합니다.", "",
        f"디스크 패키지 {len(packages)}개, 확인된 패키지 {len(packages) - len(missing)}개, "
        f"미확인 패키지 {len(missing)}개, Registry 에셋 {sum(class_counts.values())}개.", "",
        "## 클래스별 에셋 수", "",
    ]
    lines.extend(f"- `{name}` · {count}개" for name, count in sorted(class_counts.items()))
    lines.extend([
        "", "## 패키지 및 오브젝트", "",
        "| `Content` 기준 파일 | 에셋 이름 | 오브젝트 경로 | 클래스 | 클래스 경로 |",
        "| --- | --- | --- | --- | --- |", *rows, "",
    ])
    with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=output.parent,
                            delete=False) as temporary:
        temporary_path = Path(temporary.name)
        try:
            temporary.write("\n".join(lines))
            temporary.close()
            temporary_path.replace(output)
        finally:
            temporary_path.unlink(missing_ok=True)

    unreal.log(f"AeroSELD asset index: {output} ({len(packages) - len(missing)}/{len(packages)} packages)")
    if missing:
        unreal.log_warning(f"AeroSELD packages absent from the Asset Registry: {', '.join(missing)}")


if __name__ == "__main__":
    main()
