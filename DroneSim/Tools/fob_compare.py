"""레퍼런스 조감도와 aerial_weathered.png를 나란히 놓고, 설계도의 자리마다 같은 번호를 찍는다: python DroneSim/Tools/fob_compare.py 조감도.jpg

왼쪽 번호는 조감도에서 잰 픽셀, 오른쪽 번호는 배치된 m 좌표를 역산한 카메라로 다시 그린 픽셀이다. 두 사진의 같은 물건에 같은 번호가 놓여야 한다.
결과: DroneSim/Saved/fob/aerial_compare.png
"""
import json
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from fob_reference import SIZE, SPEC, project

OUT = SPEC.parents[2] / "DroneSim" / "Saved" / "fob"


def main():
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    marks = [("서쪽 센서 타워", "SensorTower_West"), ("북쪽 센서 타워", "SensorTower_North"), ("동쪽 센서 타워", "SensorTower_East"), ("서쪽 망루", "Watchtower_W"),
             ("서쪽 대형 막사", "Tent_W"), ("북서쪽 벙커", "Bunker_NW"), ("지하 벙커 입구", "Portal_Lintel"), ("언덕 위 장비", "Shelter_N"), ("북동쪽 막사 A", "Tent_NE_A"),
             ("북동쪽 막사 B", "Tent_NE_B"), ("동쪽 망루", "Watchtower_E"), ("레이더 단상", "RadarPlatform"), ("위장막 차고", "Net_Garage"), ("중앙 전술 차량", "Truck_Center"),
             ("정문 차단기", "Boom_0")]
    found = {**{t["name"]: t for t in spec["objects"]}, **spec["towers"]}
    images = [Image.open(p).convert("RGB").resize(SIZE, Image.LANCZOS) for p in (sys.argv[1], OUT / "aerial_weathered.png")]
    font = ImageFont.truetype("malgun.ttf", 17)
    for i, (label, name) in enumerate(marks, 1):
        there, here = np.array(found[name]["px"]), project(*found[name]["at"])
        print(f"{i:2} {label}: {np.hypot(*(here - there)):.0f} px{'  ' + found[name]['why'] if 'why' in found[name] else ''}")
        for image, (x, y) in zip(images, (there, here)):
            draw = ImageDraw.Draw(image)
            draw.ellipse((x - 12, y - 12, x + 12, y + 12), fill=(20, 20, 20), outline=(255, 220, 0), width=2)
            draw.text((x, y), str(i), font=font, fill=(255, 220, 0), anchor="mm")
    sheet = Image.new("RGB", (2 * SIZE[0] + 8, SIZE[1]))
    sheet.paste(images[0], (0, 0))
    sheet.paste(images[1], (SIZE[0] + 8, 0))
    sheet.save(OUT / "aerial_compare.png")


if __name__ == "__main__":
    main()
