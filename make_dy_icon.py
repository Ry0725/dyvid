# -*- coding: utf-8 -*-
"""把 dy-512-real.png 生成多尺寸 dy.ico（换图标时用）。"""
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
SRC = HERE / "dy-512-real.png"
OUT = HERE / "dy.ico"
SIZES = [256, 128, 64, 48, 32, 24, 16]

im = Image.open(SRC).convert("RGBA")
frames = [im.resize((n, n), Image.LANCZOS) for n in SIZES]
frames[0].save(OUT, format="ICO", sizes=[(n, n) for n in SIZES])
print("wrote", OUT)

sheet = Image.new("RGBA", (sum(SIZES) + 8 * len(SIZES), 256), (24, 26, 32, 255))
x = 0
for f in frames:
    sheet.paste(f, (x, 0), f)
    x += f.width + 8
sheet.save(HERE / "icon-sizes.png")
print("preview written")
