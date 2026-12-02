#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""layout_cost v1 · 布局"审美代价"量化（只读 sidecar；供 v1.16 打分/验收）

v1 相对 v0：
- f_bend 改为**真拐点**统计（同网相邻段共端点且垂直才计拐点；共线不计）。
- 新增结构指标：f_level_y（同 x 列方块 y 方差/均高）、f_gate_h（方块高度方差/均高）、
  f_stage_align（Q* 晶体管 y 方差/均高）。
- 复合 C：通用项 + 数字专属(level1.0/gate_h0.9) + 模拟 stage_align0.5。
用法:
  python tools/layout_cost.py [--dir <sidecar目录>] [--top N]
"""
import os
import sys
import json
import glob
import argparse
import statistics


def _seg_rect(x1, y1, x2, y2, r, pad=0.0):
    rx0, ry0 = r[0] - pad, r[1] - pad
    rx1, ry1 = r[0] + r[2] + pad, r[1] + r[3] + pad
    if abs(y1 - y2) < 1e-9:
        y = y1
        if not (ry0 <= y <= ry1):
            return False
        lo, hi = min(x1, x2), max(x1, x2)
        return min(hi, rx1) - max(lo, rx0) > 1e-9
    if abs(x1 - x2) < 1e-9:
        x = x1
        if not (rx0 <= x <= rx1):
            return False
        lo, hi = min(y1, y2), max(y1, y2)
        return min(hi, ry1) - max(lo, ry0) > 1e-9
    return False


def _seg_cross(a, b, c, d):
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


def _rk(p):
    return (round(float(p[0]), 3), round(float(p[1]), 3))


def count_bends(segs):
    """真拐点：同网两段共端点且互相垂直 → 计 1 个拐点。返回 (bends, segments)。"""
    by_pt = {}
    for net, a, b in segs:
        ka, kb = _rk(a), _rk(b)
        by_pt.setdefault((net, ka), []).append((ka, kb))
        by_pt.setdefault((net, kb), []).append((kb, ka))
    bends = 0
    for (_net, _p), inc in by_pt.items():
        if len(inc) != 2:          # 端点/分叉/孤立，不算拐
            continue
        (p, q1), (_p, q2) = inc
        dx1, dy1 = q1[0] - p[0], q1[1] - p[1]
        dx2, dy2 = q2[0] - p[0], q2[1] - p[1]
        if abs(dx1 * dx2 + dy1 * dy2) < 1e-6 and (dx1 * dx2 + dy1 * dy2) != 0:
            continue                # 共线反向（直通）
        if abs(dx1 * dy2 - dy1 * dx2) > 1e-6:
            bends += 1
    return bends, len(segs)


def metrics(d):
    wps = d.get("wire_polys") or []
    wns = d.get("wire_nets") or []
    labels = d.get("labels") or []
    pps = d.get("power_ports") or []

    # --- f_rail：电源/地"真横轨"连续性（同一网相邻电源符号须被同网水平轨连通）---
    segs_by_net = {}
    for poly, net in zip(wps, wns):
        if not poly:
            continue
        for a, b in zip(poly, poly[1:]):
            segs_by_net.setdefault(str(net), []).append((a, b))
    scale = float(d.get("scale_x") or 1.0)
    groups = {}
    for p in pps:
        if isinstance(p, dict) and p.get("rect") and len(p["rect"]) >= 4:
            groups.setdefault(str(p.get("net")), []).append(p)
    need = joined = 0
    for net, arr in groups.items():
        arr = sorted(arr, key=lambda q: float(q.get("x", q["rect"][0])))
        n = len(arr)
        if n < 2:
            continue
        for i in range(n - 1):
            need += 1
            p1, p2 = arr[i], arr[i + 1]
            x1 = float(p1.get("x", p1["rect"][0]))
            x2 = float(p2.get("x", p2["rect"][0]))
            gy = float(p1["rect"][1])
            ok = False
            for a, b in segs_by_net.get(net, []):
                if abs(a[1] - b[1]) < 1e-6:
                    y = float(a[1])
                    lo, hi = sorted([float(a[0]), float(b[0])])
                    if lo - 2.0 <= x1 and hi + 2.0 >= x2 and abs(y - gy) <= 0.3 * max(scale, 1e-9):
                        ok = True
                        break
            joined += 1 if ok else 0
    f_rail = round(1.0 - (joined / need if need else 1.0), 3) if need else 0.0
    # 参考量：同极性 y 是否已收拢（Step1 式"同 y"）
    vcc_y = {round(float(p["rect"][1]), 2) for p in pps
             if isinstance(p, dict) and str(p.get("kind")).lower() == "vcc" and p.get("rect")}
    gnd_y = {round(float(p["rect"][1]), 2) for p in pps
             if isinstance(p, dict) and str(p.get("kind")).lower() == "gnd" and p.get("rect")}

    # --- 线段集合 ---
    segs = []
    for poly, net in zip(wps, wns):
        if not poly:
            continue
        for a, b in zip(poly, poly[1:]):
            segs.append((str(net), a, b))
    bends, total_seg = count_bends(segs)
    f_bend = round(bends / max(1, total_seg), 3)
    cross = 0
    for i in range(len(segs)):
        ni, a, b = segs[i]
        for j in range(i + 1, len(segs)):
            nj, c, e = segs[j]
            if ni != nj and _seg_cross(a, b, c, e):
                cross += 1
    f_cross = round(cross / max(1, total_seg), 3)

    # --- 标签 ---
    lab_hits = 0
    for lb in labels:
        r = lb.get("rect") if isinstance(lb, dict) else None
        if not r:
            continue
        if any(_seg_rect(a[0], a[1], b[0], b[1], r) for _n, a, b in segs):
            lab_hits += 1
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

    # --- 方块结构指标（逻辑门/晶体管块） ---
    bl = [b for b in (d.get("blocks") or [])
          if isinstance(b, dict) and b.get("rect") and len(b["rect"]) >= 4]
    f_gate_h = f_row_pitch = f_stage_align = None
    if len(bl) >= 2:
        hs = [float(b["rect"][3]) for b in bl]
        mh = max(1e-9, statistics.mean(hs))
        f_gate_h = (round(statistics.pstdev(hs) / mh, 3)
                    if len(set(round(h, 3) for h in hs)) > 1 else 0.0)
        # 行距规律性：同 x 列内相邻门 y 间距的变异系数（越小越整齐）
        cols = {}
        for b in bl:
            cols.setdefault(round(float(b["rect"][0]), 1), []).append(float(b["rect"][1]))
        pitches = []
        for _x, ys in cols.items():
            ys = sorted(ys)
            if len(ys) >= 3:
                gaps = [ys[i + 1] - ys[i] for i in range(len(ys) - 1)]
                mg = statistics.mean(gaps)
                if mg > 1e-9:
                    pitches.append(statistics.pstdev(gaps) / mg)
        f_row_pitch = round(sum(pitches) / len(pitches), 3) if pitches else 0.0
        # 晶体管按"货架"聚类后算同架对齐（避免折行两架被误判）
        qs = sorted([b for b in bl if str(b.get("id") or "").upper().startswith("Q")],
                    key=lambda b: float(b["rect"][1]))
        if len(qs) >= 2:
            clusters, cur = [], [qs[0]]
            for b in qs[1:]:
                if float(b["rect"][1]) - float(cur[-1]["rect"][1]) > 2.0 * mh:
                    clusters.append(cur)
                    cur = [b]
                else:
                    cur.append(b)
            clusters.append(cur)
            devs = [statistics.pstdev([float(b["rect"][1]) for b in c]) / mh
                    for c in clusters if len(c) >= 2]
            f_stage_align = round(sum(devs) / len(devs), 3) if devs else 0.0

    is_digi = str(d.get("layout_kind") or "").startswith("digital")
    C = 1.0 * f_rail + 0.4 * f_label + 0.3 * f_bend + 0.1 * f_cross
    if is_digi:
        C += (1.0 * (f_row_pitch or 0.0)) + (0.9 * (f_gate_h or 0.0))
    if f_stage_align is not None:
        C += 0.5 * f_stage_align
    return {
        "n_power": len(pps), "vcc_y": len(vcc_y), "gnd_y": len(gnd_y),
        "f_rail": f_rail, "f_bend": f_bend, "f_cross": f_cross, "f_label": f_label,
        "cross": cross, "bends": bends, "seg": total_seg, "labels": len(labels),
        "f_row_pitch": f_row_pitch, "f_gate_h": f_gate_h, "f_stage_align": f_stage_align,
        "C": round(C, 3), "layout_kind": d.get("layout_kind"),
        "backend": d.get("backend"),
    }


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=os.path.join("test", "out", "schematic", "v2-progress"))
    ap.add_argument("--top", type=int, default=15)
    a = ap.parse_args(argv)
    files = sorted(glob.glob(os.path.join(a.dir, "*.geom.json")))
    if not files:
        print("layout_cost: 无 sidecar（%s）" % a.dir)
        return 2
    rows = []
    for f in files:
        cid = os.path.basename(f).split(".")[0]
        try:
            m = metrics(json.load(open(f, encoding="utf-8")))
            m["id"] = cid
            rows.append(m)
        except Exception as e:                        # noqa: BLE001
            rows.append({"id": cid, "err": type(e).__name__ + ":" + str(e)[:50], "C": -1})
    rows.sort(key=lambda r: r.get("C", -1), reverse=True)
    hdr = ("%-6s %-5s %5s %5s %6s %6s %6s %6s %7s %6s"
           % ("ID", "kind", "nPWR", "vY", "gY", "f_rail", "f_bend", "f_cross", "f_label", "C"))
    print(hdr); print("-" * len(hdr))
    for r in rows[:a.top]:
        if "err" in r:
            print("%-6s ERR %s" % (r["id"], r["err"])); continue
        k = (r["layout_kind"] or "-")[:4]
        print("%-6s %-5s %5d %5d %5d %6.3f %6.3f %6.3f %7.3f %6.3f"
              % (r["id"], k, r["n_power"], r["vcc_y"], r["gnd_y"], r["f_rail"],
                 r["f_bend"], r["f_cross"], r["f_label"], r["C"]))
    # 结构指标（有 blocks 的图）
    struct = [r for r in rows if r.get("f_gate_h") is not None or r.get("f_stage_align") is not None]
    if struct:
        print("\n结构指标：ID     f_row_pitch f_gate_h f_stage_align")
        for r in struct[:a.top]:
            print("  %-6s %10s %8s %8s" % (
                r["id"],
                "-" if r.get("f_row_pitch") is None else "%.3f" % r["f_row_pitch"],
                "-" if r.get("f_gate_h") is None else "%.3f" % r["f_gate_h"],
                "-" if r.get("f_stage_align") is None else "%.3f" % r["f_stage_align"]))
    print("\n共 %d 图。C=rail*1.0+label*0.4+bend*0.3+cross*0.1 + 数字(level*1.0+gate_h*0.9) + 模拟(stage_align*0.5)"
          % len(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
