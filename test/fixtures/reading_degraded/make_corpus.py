# -*- coding: utf-8 -*-
"""v1.10.0 T7：退化读题语料生成器（4 族 × 9 张 = 36 张 + GT）。

流程：9 张金标准 spec（G1/G2/G3/G12/G17/G22/G25/L2/F3）→ mpl 通道渲染底图
→ 四族退化（D1 扫描 / D2 手机拍照 / D3 手写 / D4 批注）→ JPEG 落盘 +
`<id>.gt.json`（spec 原文 + 期望读出字段）。

用法（解释器需 numpy + Pillow）：
    python test/fixtures/reading_degraded/make_corpus.py

产物写在本目录（`*.jpg` / `*.gt.json`），**GT 必须先 commit，再跑读题**——
`test/cases/reading_degraded_cases.py` 会断言 GT 的提交时间早于读题产物。
"""

import io
import json
import math
import os
import random
import subprocess
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.join(ROOT, "test", "cases"))

BASES = ["G1", "G2", "G3", "G12", "G17", "G22", "G25", "L2", "F3"]
FAMILIES = ("D1", "D2", "D3", "D4")
BASE_DIR = os.path.join(HERE, "_base")


def render_base(cid):
    """mpl 通道渲染底图（离线、无 TeX 依赖）。返回 PIL RGB。"""
    import schematic_specs as specs
    os.makedirs(BASE_DIR, exist_ok=True)
    out = os.path.join(BASE_DIR, cid + ".png")
    spec = dict(specs.GOLDEN[cid])
    spec.update({"out": out, "backend": "mpl"})
    proc = subprocess.run(
        [sys.executable, os.path.join(SCRIPTS, "schematic.py"),
         "--spec-json", json.dumps(spec, ensure_ascii=False)],
        capture_output=True, cwd=ROOT,
        env=dict(os.environ, PYTHONPATH=os.path.join(ROOT, ".pylibs"),
                 PYTHONIOENCODING="utf-8"))
    lines = [ln for ln in (proc.stdout or b"").decode("utf-8", "replace")
             .strip().splitlines() if ln.strip()]
    if len(lines) != 1 or not json.loads(lines[0]).get("ok"):
        raise RuntimeError("底图 %s 渲染失败：%s"
                           % (cid, (proc.stderr or b"")[:200]))
    img = Image.open(out).convert("RGB")
    # 统一到宽 1400（保持比例），字号在退化后仍可辨认
    if img.width > 1400:
        img = img.resize((1400, int(round(img.height * 1400.0 / img.width))),
                         Image.LANCZOS)
    return img


def _jpeg_roundtrip(img, quality):
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    buf.seek(0)
    return Image.open(buf).convert("RGB")


def _nrng(rng):
    """由标准库 Random 派生一个 numpy 生成器（保持可复现）。"""
    return np.random.default_rng(rng.randint(0, 2 ** 31 - 1))


def _find_coeffs(pa, pb):
    """PIL PERSPECTIVE 系数：输出四边形 pa → 输入四边形 pb。"""
    rows = []
    for (x, y), (u, v) in zip(pa, pb):
        rows.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        rows.append([0, 0, 0, x, y, 1, -v * x, -v * y])
    a = np.array(rows, dtype=float)
    b = np.array([c for p in pb for c in p], dtype=float)
    return np.linalg.solve(a, b).tolist()


def _perspective(img, rng, amp=0.04):
    w, h = img.size
    dx, dy = amp * w, amp * h * 0.6
    src = [(0, 0), (w, 0), (w, h), (0, h)]
    dst = [(rng.uniform(0, dx), rng.uniform(0, dy)),
           (w - rng.uniform(0, dx), rng.uniform(0, dy)),
           (w - rng.uniform(0, dx), h - rng.uniform(0, dy)),
           (rng.uniform(0, dx), h - rng.uniform(0, dy))]
    coeffs = _find_coeffs(dst, src)
    return img.transform((w, h), Image.PERSPECTIVE, coeffs, Image.BICUBIC,
                         fillcolor=(250, 248, 240))


def _vignette_warm(img, rng):
    a = np.asarray(img).astype(np.float32)
    h, w = a.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w]
    cx, cy = w / 2.0, h / 2.0
    r = np.sqrt(((xx - cx) / cx) ** 2 + ((yy - cy) / cy) ** 2)
    mask = np.clip(1.15 - 0.35 * np.clip(r - 0.35, 0, None) ** 1.5, 0.55, 1.0)
    a = a * mask[..., None]
    a[..., 0] *= 1.05
    a[..., 2] *= 0.94
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))


def d1_scan(img, rng):
    """扫描件：灰度 + 二值化阈值抖动 + 复印噪点 + ±1.5° + JPEG q60。"""
    g = ImageOps.grayscale(img)
    a = np.asarray(g).astype(np.float32)
    thr = 170 + rng.uniform(0, 55)
    a = np.where(a > thr, 255.0, 0.0)
    noise = _nrng(rng).random(a.shape)
    a[noise < 0.0035] = 0.0
    a[noise > 0.9975] = 255.0
    im = Image.fromarray(a.astype(np.uint8)).convert("RGB")
    im = im.rotate(rng.uniform(-1.5, 1.5), resample=Image.BICUBIC,
                   expand=False, fillcolor=(255, 255, 255))
    return _jpeg_roundtrip(im, 60)


def d2_photo(img, rng):
    """手机拍照：透视 2–5% + ±3° + 高斯模糊 σ=0.8 + 渐晕色温 + JPEG q45。"""
    im = _perspective(img, rng, amp=rng.uniform(0.02, 0.05))
    im = im.rotate(rng.uniform(-3.0, 3.0), resample=Image.BICUBIC,
                   expand=False, fillcolor=(250, 248, 240))
    im = im.filter(ImageFilter.GaussianBlur(0.8))
    im = _vignette_warm(im, rng)
    return _jpeg_roundtrip(im, 45)


def _elastic(img, rng, amp=1.5, period=90.0):
    a = np.asarray(img).astype(np.float32)
    h, w = a.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w]
    dx = amp * np.sin(2 * math.pi * yy / period + rng.uniform(0, 6.283))
    dy = 0.5 * amp * np.sin(2 * math.pi * xx / period + rng.uniform(0, 6.283))
    mx = np.clip((xx + dx).astype(np.int32), 0, w - 1)
    my = np.clip((yy + dy).astype(np.int32), 0, h - 1)
    return Image.fromarray(a[my, mx].astype(np.uint8))


def d3_handwriting(img, rng):
    """手写风：弹性扭曲 1.5px + 线宽抖动 + 纸纹噪声 + 6% 遮挡。"""
    im = _elastic(img, rng, amp=1.5)
    if rng.random() < 0.7:
        im = im.filter(ImageFilter.MaxFilter(3))
    a = np.asarray(im).astype(np.float32)
    paper = _nrng(rng).normal(0.0, 4.0, a.shape[:2])[..., None]
    a = np.clip(a + paper, 0, 255)
    im = Image.fromarray(a.astype(np.uint8))
    # 局部遮挡（手指/橡皮）：约 6% 面积
    w, h = im.size
    ow, oh = int(w * 0.22), int(h * 0.28)
    ox = rng.randint(int(w * 0.05), max(int(w * 0.05) + 1, w - ow - 5))
    oy = rng.randint(int(h * 0.05), max(int(h * 0.05) + 1, h - oh - 5))
    draw = ImageDraw.Draw(im, "RGBA")
    draw.rounded_rectangle([ox, oy, ox + ow, oy + oh], radius=18,
                           fill=(196, 192, 184, 235))
    return _jpeg_roundtrip(im, 70)


def d4_annotated(img, rng):
    """叠加批注：D2 底图 + 2–4 条红/蓝手写笔迹 + 圈一个元件。"""
    im = d2_photo(img, rng)
    draw = ImageDraw.Draw(im)
    w, h = im.size
    colors = [(200, 30, 40), (30, 60, 190), (190, 40, 160)]
    for _ in range(rng.randint(2, 4)):
        col = rng.choice(colors)
        x0 = rng.uniform(0.08, 0.85) * w
        y0 = rng.uniform(0.10, 0.85) * h
        pts = [(x0, y0)]
        for _k in range(rng.randint(3, 6)):
            x0 += rng.uniform(-0.06, 0.08) * w
            y0 += rng.uniform(-0.05, 0.06) * h
            pts.append((x0, y0))
        draw.line(pts, fill=col, width=rng.randint(2, 3), joint="curve")
    cx = rng.uniform(0.25, 0.75) * w
    cy = rng.uniform(0.25, 0.75) * h
    rw = rng.uniform(0.05, 0.10) * w
    rh = rng.uniform(0.05, 0.10) * h
    draw.ellipse([cx - rw, cy - rh, cx + rw, cy + rh],
                 outline=rng.choice(colors), width=3)
    return _jpeg_roundtrip(im, 65)


def gt_of(spec, cid, family):
    items = [e for e in (spec.get("netlist") or [])
             if str(e.get("type", "")).upper() not in ("PORT", "GROUND")]
    nodes = set()
    values = []
    for e in (spec.get("netlist") or []):
        for n in (e.get("nodes") or []):
            nodes.add(str(n))
        for n in (e.get("pins") or {}).values():
            nodes.add(str(n))
    for e in items:
        if e.get("value") is not None:
            values.append({"name": str(e.get("name")), "type": str(e.get("type")),
                           "value": str(e.get("value"))})
    return {
        "id": "%s_%s" % (cid, family),
        "base": cid,
        "family": family,
        "image": "%s_%s.jpg" % (cid, family),
        "spec": spec,
        "expect": {
            "component_count": len(items),
            "types": sorted({str(e.get("type")) for e in items}),
            "values": values,
            "net_count": len(nodes),
            "has_annotation": family == "D4",
        },
    }


def main():
    import schematic_specs as specs
    os.makedirs(HERE, exist_ok=True)
    made = 0
    for bi, cid in enumerate(BASES):
        base = render_base(cid)
        for family in FAMILIES:
            rng = random.Random(1000 * (bi + 1) + int(family[1]))
            fn = {"D1": d1_scan, "D2": d2_photo,
                  "D3": d3_handwriting, "D4": d4_annotated}[family]
            img = fn(base, rng)
            name = "%s_%s" % (cid, family)
            img.save(os.path.join(HERE, name + ".jpg"), quality=85)
            with open(os.path.join(HERE, name + ".gt.json"), "w",
                      encoding="utf-8") as fh:
                json.dump(gt_of(dict(specs.GOLDEN[cid]), cid, family), fh,
                          ensure_ascii=False, indent=1)
            made += 1
    print("生成 %d 张（%s）→ %s" % (made, "/".join(FAMILIES), HERE))
    return 0


if __name__ == "__main__":
    sys.exit(main())
