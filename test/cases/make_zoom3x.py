#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.7.2 T4：稠密图 3× 放大图生成（放行登记的目检证据）。

对指定金标准渲染 PNG：裁墨迹 bbox + 0.5 格白边，最近邻放大 3×，
落 test/out/zoom3x/<id>_zoom3x.png。用法：
    python test/cases/make_zoom3x.py G7 G15 G18 G19 G20 G26 F3 G17
"""
import os
import sys

from PIL import Image

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, os.pardir, os.pardir))
SRC_DIR = os.path.join(ROOT, "test", "out", "schematic", "v2-progress")
OUT_DIR = os.path.join(ROOT, "test", "out", "zoom3x")


def ink_bbox(img):
    arr = np.asarray(img.convert("L"))
    ys, xs = np.where(arr < 235)
    if not len(xs):
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())


def zoom3x(case_id):
    png = os.path.join(SRC_DIR, case_id + ".png")
    img = Image.open(png).convert("RGB")
    box = ink_bbox(img)
    if box is None:
        print("%s: 无墨迹" % case_id)
        return None
    x0, y0, x1, y1 = box
    w, h = img.size
    m = int((x1 - x0) * 0.03) + 8
    x0, y0 = max(0, x0 - m), max(0, y0 - m)
    x1, y1 = min(w - 1, x1 + m), min(h - 1, y1 + m)
    crop = img.crop((x0, y0, x1, y1))
    scale = 3
    big = crop.resize((crop.width * scale, crop.height * scale),
                      Image.NEAREST)
    os.makedirs(OUT_DIR, exist_ok=True)
    out = os.path.join(OUT_DIR, case_id + "_zoom3x.png")
    big.save(out, "PNG")
    print("%s: 裁 (%d,%d)-(%d,%d) -> %dx%d -> %s"
          % (case_id, x0, y0, x1, y1, big.width, big.height, out))
    return out


def main():
    ids = sys.argv[1:] or ["G7", "G15", "G17", "G18", "G19", "G20", "G26", "F3"]
    for cid in ids:
        zoom3x(cid)


if __name__ == "__main__":
    main()
