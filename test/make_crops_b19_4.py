# -*- coding: utf-8 -*-
"""B19-4 交付物：每图 2 张局部放大裁片（≥2×，缺陷修复区域）。"""
import sys

sys.path.insert(0, r"D:\DSHwork\zcode-v161\.pylibs")
import pymupdf  # noqa: E402

BASE = r"D:\DSHwork\zcode-v161\test\out\schematic-tikz"
# (图, 裁片名, 相对区域 x0,y0,x1,y1 占页面比例)
CROPS = [
    ("G1", "source_c1", (0.0, 0.42, 0.40, 0.72)),
    ("G1", "rc_c2", (0.42, 0.0, 0.95, 0.40)),
    ("G12", "diamond_arms", (0.15, 0.0, 0.75, 0.80)),
    ("G12", "vertex_c", (0.52, 0.20, 1.00, 0.85)),
    ("G17", "coupling_c2", (0.18, 0.0, 0.55, 0.40)),
    ("G17", "r21_47k", (0.28, 0.02, 0.62, 0.42)),
]

for item, name, (fx0, fy0, fx1, fy1) in CROPS:
    pdf = BASE + "\\" + item + "\\" + item + ".pdf"
    doc = pymupdf.open(pdf)
    page = doc[0]
    r = page.rect
    clip = pymupdf.Rect(r.width * fx0, r.height * fy0,
                        r.width * fx1, r.height * fy1)
    # 600dpi 全页的局部像素密度 ≈ 600；裁片用 1200dpi → 有效 ≥2×
    pix = page.get_pixmap(dpi=1200, clip=clip)
    out = BASE + "\\" + item + "\\" + item + "_crop_" + name + ".png"
    pix.save(out)
    print("%s %dx%d" % (out, pix.width, pix.height))
    doc.close()
