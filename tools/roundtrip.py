#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""roundtrip v0 · 往返连通校验（Weave 式；只读 sidecar）

判据（电气正确，独立于墨迹美学）：
  F floating：某引脚到本网任何导线段的最近距离 > tol → 悬空。
  O open：某信号网（无电源符号）的引脚落在 >1 个互不连通分量 → 断路。
  S short：不同网的导线段互相接触/相交 → 短路。
用法：python tools/roundtrip.py [--dir <sidecar目录>] [--tol 1.5]
退出码：0 全绿；1 有违规；2 无输入。
"""
import os
import sys
import json
import glob
import argparse
import math


def _dist_pt_seg(p, a, b):
    px, py = p[0], p[1]
    ax, ay = a[0], a[1]
    bx, by = b[0], b[1]
    dx, dy = bx - ax, by - ay
    if abs(dx) < 1e-12 and abs(dy) < 1e-12:
        return math.hypot(px - ax, py - ay)
    t = ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _rk(p):
    return (round(float(p[0]), 3), round(float(p[1]), 3))


def _components(polys):
    n = len(polys)
    parent = list(range(n))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def uni(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    ends = {}
    for i, poly in enumerate(polys):
        if not poly:
            continue
        for pt in (poly[0], poly[-1]):
            ends.setdefault(_rk(pt), []).append(i)
    for _k, idxs in ends.items():
        for j in idxs[1:]:
            uni(idxs[0], j)
    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    return list(groups.values())


def _seg_touch(a, b, c, d, tol=1e-6):
    """两轴对齐线段是否**电气接触**：共线重叠，或 T 接（一端点落在另一段上）。
    内部十字交叉（无 junction）是合法跨越，不算短路。"""
    # 共线（同为水平或同为垂直）
    if abs(a[1] - b[1]) < 1e-9 and abs(c[1] - d[1]) < 1e-9:
        if abs(a[1] - c[1]) > tol:
            return False
        lo1, hi1 = sorted([a[0], b[0]])
        lo2, hi2 = sorted([c[0], d[0]])
        return min(hi1, hi2) - max(lo1, lo2) > tol
    if abs(a[0] - b[0]) < 1e-9 and abs(c[0] - d[0]) < 1e-9:
        if abs(a[0] - c[0]) > tol:
            return False
        lo1, hi1 = sorted([a[1], b[1]])
        lo2, hi2 = sorted([c[1], d[1]])
        return min(hi1, hi2) - max(lo1, lo2) > tol
    # 一横一竖：仅 T 接（交叉点在某一端点上）算接触
    h = v = None
    if abs(a[1] - b[1]) < 1e-9 and abs(c[0] - d[0]) < 1e-9:
        h, v = (a, b), (c, d)
    elif abs(a[0] - b[0]) < 1e-9 and abs(c[1] - d[1]) < 1e-9:
        h, v = (c, d), (a, b)
    else:
        return False
    y = h[0][1]
    x = v[0][0]
    lo, hi = sorted([h[0][0], h[1][0]])
    lo2, hi2 = sorted([v[0][1], v[1][1]])
    if not (lo - tol <= x <= hi + tol and lo2 - tol <= y <= hi2 + tol):
        return False
    h_end = (abs(x - lo) <= tol or abs(x - hi) <= tol)
    v_end = (abs(y - lo2) <= tol or abs(y - hi2) <= tol)
    return h_end or v_end


def _fold_continuation_nets(d):
    """K-21：同网同时有 L/R 折行网标 → 两架是"标注续接"，不算开路。"""
    sides = {}
    for nl in d.get("net_labels") or []:
        if not isinstance(nl, dict):
            continue
        net = str(nl.get("net") or "")
        if not net:
            continue
        sides.setdefault(net, set()).add(str(nl.get("src") or ""))
    return {n for n, ss in sides.items() if "L" in ss and "R" in ss}


def check(d, tol=1.5):
    pins = [p for p in (d.get("pins") or []) if isinstance(p, dict)]
    fold_ok = _fold_continuation_nets(d)
    wps = d.get("wire_polys") or []
    wns = [str(n) for n in (d.get("wire_nets") or [])]
    pps = [p for p in (d.get("power_ports") or []) if isinstance(p, dict)]
    power_nets = {str(p.get("net")) for p in pps}

    bynet = {}
    seg_by_net = {}
    for poly, net in zip(wps, wns):
        if not poly:
            continue
        bynet.setdefault(net, []).append(poly)
        for a, b in zip(poly, poly[1:]):
            seg_by_net.setdefault(net, []).append((a, b))

    findings = []
    # floating
    float_pins = []
    for p in pins:
        net = str(p.get("node"))
        segs = seg_by_net.get(net) or []
        if not segs:
            continue
        pt = (float(p["x"]), float(p["y"]))
        dmin = min(_dist_pt_seg(pt, a, b) for a, b in segs)
        if dmin > tol:
            float_pins.append((p.get("name"), net, round(dmin, 2)))
    if float_pins:
        findings.append(("F", "悬空引脚(最近导线>%gpt)" % tol, float_pins[:8]))

    # open：信号网（无电源符号）引脚落在多个不连通分量
    opens = []
    for net, polys in bynet.items():
        if net in power_nets or net in fold_ok:
            continue
        comps = _components(polys)
        if len(comps) <= 1:
            continue
        net_pins = [p for p in pins if str(p.get("node")) == net]
        if not net_pins:
            continue
        comp_of = []
        for p in net_pins:
            pt = (float(p["x"]), float(p["y"]))
            best, bi = 1e18, -1
            for ci, comp in enumerate(comps):
                for pi in comp:
                    poly = polys[pi]
                    for a, b in zip(poly, poly[1:]):
                        dd = _dist_pt_seg(pt, a, b)
                        if dd < best:
                            best, bi = dd, ci
            if bi >= 0:
                comp_of.append((p.get("name"), bi))
        used = {c for _n, c in comp_of}
        if len(used) > 1:
            opens.append((net, len(comps), comp_of[:6]))
    if opens:
        findings.append(("O", "信号网引脚跨多个不连通分量", opens[:6]))

    # short：不同网线段接触/相交
    shorts = []
    nets = list(seg_by_net.keys())
    for i in range(len(nets)):
        for j in range(i + 1, len(nets)):
            n1, n2 = nets[i], nets[j]
            if n1 == n2:
                continue
            hit = 0
            for a, b in seg_by_net[n1]:
                for c, e in seg_by_net[n2]:
                    if _seg_touch(a, b, c, e):
                        hit += 1
            if hit:
                shorts.append((n1, n2, hit))
    if shorts:
        findings.append(("S", "异网导线接触/相交", shorts[:6]))
    return findings


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=os.path.join("test", "out", "schematic", "v2-progress"))
    ap.add_argument("--tol", type=float, default=1.5)
    a = ap.parse_args(argv)
    files = sorted(glob.glob(os.path.join(a.dir, "*.geom.json")))
    if not files:
        print("roundtrip: 无 sidecar（%s）" % a.dir)
        return 2
    bad = []
    for f in files:
        cid = os.path.basename(f).split(".")[0]
        try:
            fs = check(json.load(open(f, encoding="utf-8")), a.tol)
        except Exception as e:                      # noqa: BLE001
            fs = [("ERR", type(e).__name__ + ":" + str(e)[:60], [])]
        if fs:
            bad.append((cid, fs))
    for cid, fs in bad:
        print("FAIL %-6s" % cid)
        for code, msg, extra in fs:
            print("      %s %s %s" % (code, msg, extra if extra else ""))
    print("roundtrip: %d 图 / %d 违规图" % (len(files), len(bad)))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
