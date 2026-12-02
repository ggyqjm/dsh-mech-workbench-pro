#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""layout_cost v0 · 布局"审美代价"量化基线（只读 sidecar，供 v1.16 打分/验收用）

输出每张图的：电源轨道纪律 f_rail、拐弯、交叉、标签压线/互压，及复合代价 C（v0 启发式）。
用法:
  python tools/layout_cost.py [--dir <sidecar目录>] [--top N]
默认 dir = test/out/schematic/v2-progress。
"""
import os
import sys
import json
import glob
import argparse


def _seg_rect(x1, y1, x2, y2, r, pad=0.0):
    """线段与矩形 r=[x,y,w,h] 是否相交（含端点），pad 外扩。"""
    rx0, ry0 = r[0] - pad, r[1] - pad
    rx1, ry1 = r[0] + r[2] + pad, r[1] + r[3] + pad
    # 轴对齐线段（本工具只处理正交线）
    if abs(y1 - y2) < 1e-9:                 # 水平
        y = y1
        if not (ry0 <= y <= ry1):
            return False
        lo, hi = min(x1, x2), max(x1, x2)
        return min(hi, rx1) - max(lo, rx0) > 1e-9
    if abs(x1 - x2) < 1e-9:                 # 垂直
        x = x1
        if not (rx0 <= x <= rx1):
            return False
        lo, hi = min(y1, y2), max(y1, y2)
        return min(hi, ry1) - max(lo, ry0) > 1e-9
    return False


def _seg_cross(a, b, c, d):
    """两正交线段是否在**内部**相交（十字，不含共享端点）。"""
    h = v = None
    if abs(a[1] - b[1]) < 1e-9 and abs(c[0] - d[0]) < 1e-9:
        h, v = (a, b), (c, d)
    elif abs(a[0] - b[0]) < 1e-9 and abs(c[1] - d[1]) < 1e-9:
        h, v = (c, d), (a, b)
    else:
        return False
    hy = h[0][1]
    hx0, hx1 = min(h[0][0], h[1][0]), max(h[0][0], h[1][0])
    vx = v[0][0]
    vy0, vy1 = min(v[0][1], v[1][1]), max(v[0][1], v[1][1])
    eps = 1e-6
    return (hx0 + eps < vx < hx1 - eps) and (vy0 + eps < hy < vy1 - eps)


def metrics(d):
    """从 sidecar geom 计算各项代价。"""
    wps = d.get("wire_polys") or []
    wns = d.get("wire_nets") or []
    labels = d.get("labels") or []
    pps = d.get("power_ports") or []

    # --- f_rail：电源/地散点供电（同一极性应同一 y 轨） ---
    vcc_y, gnd_y = set(), set()
    for p in pps:
        if not isinstance(p, dict):
            continue
        r = p.get("rect") or []
        if len(r) < 4:
            continue
        y = round(float(r[1]), 2)
        kind = str(p.get("kind") or "").lower()
        if kind == "vcc":
            vcc_y.add(y)
        elif kind == "gnd":
            gnd_y.add(y)
    nv, ng = len(vcc_y), len(gnd_y)
    nv_sym = sum(1 for p in pps if isinstance(p, dict)
                 and str(p.get("kind") or "").lower() == "vcc")
    ng_sym = sum(1 for p in pps if isinstance(p, dict)
                 and str(p.get("kind") or "").lower() == "gnd")
    rail_raw = max(0, nv - 1) + max(0, ng - 1)
    rail_den = max(1, max(0, nv_sym - 1) + max(0, ng_sym - 1))
    f_rail = round(min(1.0, rail_raw / rail_den), 3) if pps else 0.0

    # --- 拐弯/线段 ---
    segs = []          # (net, a, b)
    total_seg = 0
    total_bend = 0
    for poly, net in zip(wps, wns):
        if not poly:
            continue
        if len(poly) >= 2:
            total_seg += len(poly) - 1
        if len(poly) > 2:
            total_bend += len(poly) - 2
        for a, b in zip(poly, poly[1:]):
            segs.append((str(net), a, b))
    f_bend = round(total_bend / max(1, total_seg), 3)

    # --- 交叉（异网正交内在相交） ---
    cross = 0
    n = len(segs)
    for i in range(n):
        ni, a, b = segs[i]
        for j in range(i + 1, n):
            nj, c, e = segs[j]
            if ni == nj:
                continue
            if _seg_cross(a, b, c, e):
                cross += 1
    f_cross = round(cross / max(1, total_seg), 3)

    # --- 标签：压线 / 互压 ---
    lab_hits = 0
    for lb in labels:
        r = lb.get("rect") if isinstance(lb, dict) else None
        if not r:
            continue
        for _net, a, b in segs:
            if _seg_rect(a[0], a[1], b[0], b[1], r):
                lab_hits += 1
                break
    ll = 0
    for i in range(len(labels)):
        ri = labels[i].get("rect") if isinstance(labels[i], dict) else None
        if not ri:
            continue
        for j in range(i + 1, len(labels)):
            rj = labels[j].get("rect") if isinstance(labels[j], dict) else None
            if not rj:
                continue
            ox = min(ri[0] + ri[2], rj[0] + rj[2]) - max(ri[0], rj[0])
            oy = min(ri[1] + ri[3], rj[1] + rj[3]) - max(ri[1], rj[1])
            if ox > 0.1 and oy > 0.1:
                ll += 1
    f_label = round((lab_hits + ll) / max(1, len(labels)), 3)

    # --- 复合代价 C（v0 启发式；高权重=轨道/标签，中=拐弯，低=交叉） ---
    C = round(1.0 * f_rail + 0.4 * f_label + 0.3 * f_bend + 0.1 * f_cross, 3)
    return {
        "n_power": len(pps), "vcc_y": nv, "gnd_y": ng,
        "f_rail": f_rail, "f_bend": f_bend, "f_cross": f_cross,
        "f_label": f_label, "cross": cross, "bends": total_bend,
        "seg": total_seg, "labels": len(labels), "C": C,
        "layout_kind": d.get("layout_kind"), "backend": d.get("backend"),
    }


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=os.path.join("test", "out", "schematic", "v2-progress"))
    ap.add_argument("--top", type=int, default=12)
    a = ap.parse_args(argv)
    files = sorted(glob.glob(os.path.join(a.dir, "*.geom.json")))
    if not files:
        print("layout_cost: 无 sidecar（%s）" % a.dir)
        return 2
    rows = []
    for f in files:
        cid = os.path.basename(f).split(".")[0]
        try:
            d = json.load(open(f, encoding="utf-8"))
            m = metrics(d)
            m["id"] = cid
            rows.append(m)
        except Exception as e:                  # noqa: BLE001
            rows.append({"id": cid, "err": type(e).__name__ + ":" + str(e)[:50], "C": -1})
    rows.sort(key=lambda r: r.get("C", -1), reverse=True)
    hdr = "%-6s %-5s %-8s %5s %5s %6s %6s %6s %6s %6s" % (
        "ID", "kind", "backend", "nPWR", "vY", "gY", "f_rail", "f_bend", "f_cross", "C")
    print(hdr)
    print("-" * len(hdr))
    for r in rows[:a.top]:
        if "err" in r:
            print("%-6s ERR %s" % (r["id"], r["err"]))
            continue
        k = (r["layout_kind"] or "-")[:4]
        print("%-6s %-5s %-8s %5d %5d %5d %6.3f %6.3f %6.3f %6.3f  (bend=%d cross=%d label=%d)"
              % (r["id"], k, (r["backend"] or "-")[:8], r["n_power"], r["vcc_y"],
                 r["gnd_y"], r["f_rail"], r["f_bend"], r["f_cross"], r["C"],
                 r["bends"], r["cross"], r["labels"]))
    print("\n共 %d 图。按代价 C 降序；C 为 v0 启发式（rail权重1.0/label0.4/bend0.3/cross0.1）。"
          % len(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
