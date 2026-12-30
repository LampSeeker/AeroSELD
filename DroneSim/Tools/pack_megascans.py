"""Fab에서 받은 Megascans zip에서 메시와 색, 노멀, 거칠기, 그늘, 투명도만 꺼내 2K 석 장(BC, N, ORM)으로 묶는다.

python DroneSim/Tools/pack_megascans.py <zip 폴더>
결과: _orca_workspace/02_custom_assets/megascans/<이름>/ (git에는 올리지 않는다)
"""
import io
import re
import sys
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Content" / "Python"))
from fob_megascans import ASSETS, SOURCE

SIZE = 2048  # 8GB GPU 기준


def bleed(color, clip):
    """잎 밖의 검은 배경을 가까운 잎 색으로 채운다. 그대로 두면 가는 풀의 가장자리가 검게 나온다."""
    rgb, a = np.asarray(color, np.float32), np.asarray(clip, np.float32)[..., None] / 255
    a = a * (a > .5)
    filled, known = rgb * a, a
    for size in (1024, 512, 256, 128, 64, 32, 16, 4):
        small = [np.asarray(Image.fromarray(np.uint8(np.clip(v, 0, 255))).resize((size, size), Image.BOX).resize((SIZE, SIZE), Image.BILINEAR), np.float32)
                 for v in (rgb * a, np.repeat(a, 3, 2) * 255)]
        weight = small[1][..., :1] / 255
        filled, known = filled + (1 - known) * small[0], known + (1 - known) * weight
    return Image.fromarray(np.uint8(np.clip(filled / np.maximum(known, .02), 0, 255)))


def pack(downloads, name):
    group, archive, inside = ASSETS[name]
    out = SOURCE / name
    out.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(downloads / f"{archive}_high.zip") as z:
        files = [n for n in z.namelist() if n.startswith(inside)]

        def photo(*words, mode="L"):
            for word in words:
                for n in files:
                    if re.search(rf"4K_{word}\.jpg$", n, re.I) and "billboard" not in n.lower():
                        return Image.open(io.BytesIO(z.read(n))).convert(mode).resize((SIZE, SIZE), Image.LANCZOS)
            return None

        color = photo("BaseColor", "Albedo", mode="RGB")
        if group == "Plant":
            red, green, blue = photo("Opacity", mode="RGB").split()  # 빨강 채널에만 든 파일이 있어 흑백으로 바꾸면 안 된다
            clip = ImageChops.lighter(red, ImageChops.lighter(green, blue))
            if clip.getextrema()[1] < 200:
                raise SystemExit(f"{name}: opacity map is empty")
            color = bleed(color, clip)
            color.putalpha(clip)
        color.save(out / f"T_{name}_BC.png", compress_level=1)
        photo("Normal", mode="RGB").save(out / f"T_{name}_N.png", compress_level=1)
        flat = lambda v: Image.new("L", (SIZE, SIZE), v)
        gloss = photo("Gloss")
        rough = photo("Roughness") or (gloss.point(lambda v: 255 - v) if gloss else flat(220))
        Image.merge("RGB", (photo("AO") or flat(255), rough, flat(0))).save(out / f"T_{name}_ORM.png", compress_level=1)
        shapes = [n for n in files if n.lower().endswith(".fbx")]
        if group == "Plant":
            shapes = [n for n in shapes if n.endswith("LOD0.fbx")]
        for n in shapes:
            kind = re.search(r"_(Var[A-Z])", n)
            (out / f"SM_{name}{'_' + kind[1] if kind else ''}.fbx").write_bytes(z.read(n))  # zip 안의 경로는 쓰지 않는다
    if not shapes:
        raise SystemExit(f"{name}: no mesh")
    return f"{name}: {len(shapes)} mesh"


if __name__ == "__main__":
    downloads = Path(sys.argv[1])
    with ThreadPoolExecutor(6) as pool:
        for line in pool.map(lambda n: pack(downloads, n), ASSETS):
            print(line)
