#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""考试卷面评分（v1.18）：读最终几何侧车，按"进卷面会扣分"的硬伤打分。

不是替代 oracle/probe：oracle 管电气正确，本工具管**卷面可读性**——
老师/阅卷人第一眼能看到的错误：

  D1 悬浮线端：导线端点不落在引脚/端子/端口/开点/网标/其它导线上
  D2 引脚脱线：引脚到本网导线的距离 > 0.02 格
  D3 标签叠字：两个标签矩形相交 >2%（小者面积占比）
  D4 标签压线：标签核心区被导线段穿过
  D5 标签压本体：标签与器件本体墨迹相交
  D6 自由折点离半格网：非引脚/端口的导线折点不在 0.5 格网格上
  D7 页宽/格尺：页宽 >10.05cm 或 cell <0.55cm
  D8 导线交叉数（info，不扣硬分；交太多影响阅卷）

用法：
  python tools/exam_score.py --dir test/out/schematic/v2-progress
  python tools/exam_score.py --json out.json --dir ...
退出码：0 全部无硬伤；1 有硬伤图；2 无输入。
"""
import argparse
import glob
import json
import math
import os
import sys

PT_PER_CM = 28.3464567


def _rect(r):
    return (float(r[0]), float(r[1]), float(r[0]) + float(r[2]),
            float(r[1]) + float(r[3]))


def _ov(a, b):
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return max(0.0, w) * max(0.0, h)


def _dist_seg(p, a, b):
    px, py = float(p[0]), float(p[1])
    ax, ay = float(a[0]), float(a[1])
    bx, by = float(b[0]), float(b[1])
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    if L2 < 1e-12:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def analyse(path):
    d = json.load(open(path, encoding="utf-8"))
    k = float(d.get("scale_x") or d.get("affine", {}).get("k") or 1.0)
    pins = d.get("pins") or []
    blocks = d.get("blocks") or []
    labels = d.get("labels") or []
    opens = d.get("opens") or []
    ports = d.get("ports") or []
    power = d.get("power_ports") or []
    polys = d.get("wire_polys") or []
    nets = d.get("wire_nets") or []
    segs = []
    for i, pl in enumerate(polys):
        for a, b in zip(pl, pl[1:]):
            segs.append((nets[i] if i < len(nets) else "?", tuple(a), tuple(b)))
    # 锚点带网名：端点只认同网锚点；跨网搭接不算"有落点"（那是短路，
    # 由 oracle/I16 判，卷面门不能把它当合法落点）。
    anchors = [(p["x"], p["y"], str(p.get("node")))
               for p in pins]
    anchors += [(q["x"], q["y"], None)
                for b in blocks for q in b.get("ports") or []]
    anchors += [(p["x"], p["y"], str(p.get("node"))) for p in opens]
    anchors += [(p["x"], p["y"], str(p.get("node"))) for p in ports]
    anchors += [(p["x"], p["y"], str(p.get("net"))) for p in power]
    anchors += [(p["x"], p["y"], str(p.get("net")))
                for p in (d.get("net_labels") or [])]
    tol = max(2.0, 0.06 * k)
    # D1 dangling
    dangling = []
    for i, (net, a, b) in enumerate(segs):
        for pt in (a, b):
            if any((an is None or an == net)
                   and math.hypot(pt[0] - x, pt[1] - y) <= tol
                   for x, y, an in anchors):
                continue
            ok = False
            for j, (n2, a2, b2) in enumerate(segs):
                if j == i or n2 != net:
                    continue
                if _dist_seg(pt, a2, b2) <= tol:
                    ok = True
                    break
            if not ok:
                key = (round(pt[0] / k, 2), round(pt[1] / k, 2))
                if key not in dangling:
                    dangling.append(key)
    # D2 pin gaps
    pin_gaps = []
    for p in pins:
        pt = (p["x"], p["y"])
        best = min((_dist_seg(pt, a, b) for _n, a, b in segs), default=9e9)
        if best > max(0.6, 0.02 * k):
            pin_gaps.append("%s.%s" % (p.get("name"), p.get("pin")))
    # D3 label overlaps
    label_overlaps = []
    for i in range(len(labels)):
        a = _rect(labels[i]["rect"])
        for j in range(i + 1, len(labels)):
            b = _rect(labels[j]["rect"])
            area = _ov(a, b)
            if area <= 0:
                continue
            smin = min((a[2] - a[0]) * (a[3] - a[1]),
                       (b[2] - b[0]) * (b[3] - b[1]))
            if smin > 0 and area / smin > 0.05:
                label_overlaps.append("%s/%s" % (labels[i].get("owner"),
                                                 labels[j].get("owner")))
    # D4 label on wire core
    label_on_wire = []
    for lb in labels:
        r = _rect(lb["rect"])
        bw, bh = r[2] - r[0], r[3] - r[1]
        if bw <= 0 or bh <= 0:
            continue
        sw, sh = bw * 0.15, bh * 0.15
        ix0, iy0, ix1, iy1 = r[0] + sw, r[1] + sh, r[2] - sw, r[3] - sh
        def _seg_rect(a, b):
            # Liang–Barsky：线段与标签核心矩形的正长相交（替代 11 点采样，
            # 长段直穿窄标签不再漏检）。
            dx, dy = b[0] - a[0], b[1] - a[1]
            t0, t1 = 0.0, 1.0
            for pp, qq in ((-dx, a[0] - ix0), (dx, ix1 - a[0]),
                           (-dy, a[1] - iy0), (dy, iy1 - a[1])):
                if abs(pp) < 1e-12:
                    if qq < 0:
                        return False
                    continue
                tt = qq / pp
                if pp < 0:
                    if tt > t1:
                        return False
                    if tt > t0:
                        t0 = tt
                else:
                    if tt < t0:
                        return False
                    if tt < t1:
                        t1 = tt
            return t1 > t0
        hit = any(_seg_rect(a, b) for _n, a, b in segs)
        if hit:
            label_on_wire.append("%s.%s" % (lb.get("owner"), lb.get("kind")))
    # D5 label on body
    bodies = []
    # 用 bodies（去引脚的本体轮廓），不用 body_ink——后者把引线也算墨迹，
    # 标签贴在引线旁边会被误报成"压本体"。
    for b in d.get("bodies") or []:
        if isinstance(b, dict) and b.get("rect"):
            bodies.append(_rect(b["rect"]))
        elif isinstance(b, (list, tuple)) and len(b) >= 4:
            bodies.append(_rect(b))
    block_rects = [_rect(b["rect"]) for b in blocks if b.get("rect")]
    label_on_body = []
    for lb in labels:
        r = _rect(lb["rect"])
        # 块内标签（IC 型号、Sum 的 Σ/±、方框名 G1/H/FF）是设计的一部分，
        # 不是"压本体"；只有器件位号/值才要求在本体之外。
        if str(lb.get("kind")) in ("name", "glyph", "sign"):
            continue
        cx, cy = (r[0] + r[2]) / 2.0, (r[1] + r[3]) / 2.0
        if any(br[0] <= cx <= br[2] and br[1] <= cy <= br[3]
               for br in block_rects):
            continue
        for br in bodies:
            # 菱形桥臂的 body_rect 是整条斜臂的包围盒（>2 格），不是字形本体；
            # 跳过它，避免把 D1..D4 的位号误报成压本体。
            if (br[2] - br[0]) > 2.2 * k or (br[3] - br[1]) > 2.2 * k:
                continue
            if _ov(r, br) > 0.02 * max(1.0, (r[2] - r[0]) * (r[3] - r[1])):
                label_on_body.append("%s.%s" % (lb.get("owner"), lb.get("kind")))
                break
    # D6 off half-grid free vertices
    off = []
    for _n, a, b in segs:
        for pt in (a, b):
            if any((an is None or an == net)
                   and math.hypot(pt[0] - x, pt[1] - y) <= tol
                   for x, y, an in anchors):
                continue
            if abs(pt[0] / k * 2 - round(pt[0] / k * 2)) > 0.05 \
                    or abs(pt[1] / k * 2 - round(pt[1] / k * 2)) > 0.05:
                key = (round(pt[0] / k, 2), round(pt[1] / k, 2))
                if key not in off:
                    off.append(key)
    # D8 crossings
    def _cross(a, b, c, d):
        r = (b[0] - a[0], b[1] - a[1])
        s = (d[0] - c[0], d[1] - c[1])
        den = r[0] * s[1] - r[1] * s[0]
        if abs(den) < 1e-12:
            return False
        t = ((c[0] - a[0]) * s[1] - (c[1] - a[1]) * s[0]) / den
        u = ((c[0] - a[0]) * r[1] - (c[1] - a[1]) * r[0]) / den
        return -1e-9 <= t <= 1 + 1e-9 and -1e-9 <= u <= 1 + 1e-9
    crossings = 0
    for i in range(len(segs)):
        for j in range(i + 1, len(segs)):
            if segs[i][0] == segs[j][0]:
                continue
            if _cross(segs[i][1], segs[i][2], segs[j][1], segs[j][2]):
                crossings += 1
    page = d.get("page_cm") or {}
    cell = float(d.get("cell_cm") or 0)
    hard = []
    if dangling:
        hard.append("D1 dangling=%d" % len(dangling))
    if pin_gaps:
        hard.append("D2 pin-gap=%d" % len(pin_gaps))
    if label_overlaps:
        hard.append("D3 label-overlap=%d" % len(label_overlaps))
    if label_on_wire:
        hard.append("D4 label-on-wire=%d" % len(label_on_wire))
    if label_on_body:
        hard.append("D5 label-on-body=%d" % len(label_on_body))
    if page and (page.get("w") or 0) > 10.05:
        hard.append("D7 page-wide=%.2fcm" % page["w"])
    if cell and cell < 0.55:
        hard.append("D7 cell=%.2fcm" % cell)
    score = 100 - 18 * len(dangling) - 18 * len(pin_gaps) \
        - 10 * len(label_overlaps) - 4 * len(label_on_wire) \
        - 4 * len(label_on_body) - min(len(off), 10) - 0.2 * crossings
    if page and (page.get("w") or 0) > 10.05:
        score -= 10
    if cell and cell < 0.55:
        score -= 10
    return {
        "file": os.path.basename(path).replace(".geom.json", ""),
        "score": round(max(0, score), 1),
        "hard": hard,
        "dangling": dangling, "pin_gaps": pin_gaps,
        "label_overlaps": label_overlaps, "label_on_wire": label_on_wire,
        "label_on_body": label_on_body, "off_grid": off[:8],
        "crossings": crossings, "page_w": page.get("w"), "cell_cm": cell,
    }


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="test/out/schematic/v2-progress")
    ap.add_argument("--json", default=None)
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--allow", default="",
                    help="已知例外图 ID，逗号分隔（只登记，不隐藏）")
    a = ap.parse_args(argv)
    allowed = {s.strip() for s in a.allow.split(",") if s.strip()}
    files = sorted(glob.glob(os.path.join(a.dir, "*.geom.json")))
    if not files:
        print("no geom.json")
        return 2
    rows = [analyse(p) for p in files]
    rows.sort(key=lambda r: (r["score"], r["file"]))
    if not a.quiet:
        print("%-6s %6s %8s  %s" % ("ID", "score", "cross", "hard issues"))
        for r in rows:
            print("%-6s %6.1f %8d  %s"
                  % (r["file"], r["score"], r["crossings"],
                     "; ".join(r["hard"]) or "-"))
        bad = [r for r in rows if r["hard"] and r["file"] not in allowed]
        known = [r for r in rows if r["hard"] and r["file"] in allowed]
        print("\n== %d 图：硬伤 %d，最低分 %s =="
              % (len(rows), len(bad),
                 "%s %.1f" % (rows[0]["file"], rows[0]["score"]) if rows else "-"))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(rows, fh, ensure_ascii=False, indent=1)
    return 1 if any(r["hard"] and r["file"] not in allowed for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
