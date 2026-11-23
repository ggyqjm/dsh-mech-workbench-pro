# -*- coding: utf-8 -*-
"""电路图墨迹审计（只读 geom sidecar，不渲染、不引用报告）。

三道判据（v1.13.0 EDA 重做 §5 的 netlist-ink / no-ring / page-width）：

  netlist_ink : 把墨迹当电路反推连通性，与各引脚声明的 net 比对
                E1 无墨迹 / E2 同网分裂 / E3 接错网 / E4 多余墨迹 / E5 引脚叠接
  no_ring     : 任一 net 的墨迹同时贴 ink bbox 的两条边（<1 格）
  page_width  : 墨迹跨度换算成 cm（需要 sidecar 的 cell_cm；缺省则给格数）

为什么必须读 cell_cm：sidecar 的坐标单位是"SVG 单位/格"
（`scale_x`），不是"像素/cm"。旧探针直接 `跨度 / scale_x` 得到的是**格数**，
把它当 cm 读会把 G17 的 15.0 格误报成 15.00cm（实测 PNG 仅 9.72cm）。
换算：cm = (跨度 / scale_x) × cell_cm。

用法：
    python tools/schematic_ink_audit.py <dir> [--ids G1,G2] [--tol 1.5] [--json]
"""
import glob
import json
import math
import os
import sys

DEFAULT_TOL = 1.5          # SVG 单位；与 Lead 的 probe_net 口径一致


# ---------------------------------------------------------------------------
# 基础几何
# ---------------------------------------------------------------------------
def _seg_dist(p, a, b):
    ax, ay = a
    bx, by = b
    px, py = p
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    if l2 <= 1e-12:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _on_seg(p, a, b, tol):
    return _seg_dist(p, a, b) <= tol


def _intersects(a, b, c, d):
    if _on_seg(a, c, d, 1e-9) or _on_seg(b, c, d, 1e-9) \
            or _on_seg(c, a, b, 1e-9) or _on_seg(d, a, b, 1e-9):
        return True
    x1, y1 = a
    x2, y2 = b
    x3, y3 = c
    x4, y4 = d
    den = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
    if abs(den) < 1e-12:
        return False
    t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / den
    u = -((x1 - x2) * (y1 - y3) - (y1 - y2) * (x1 - x3)) / den
    return 0.0 <= t <= 1.0 and 0.0 <= u <= 1.0


class _UF:
    def __init__(self, n):
        self.p = list(range(n))

    def find(self, x):
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra


def _polys(d):
    polys = d.get("wire_polys") or []
    nets = d.get("wire_nets") or []
    return [[(float(p[0]), float(p[1])) for p in poly] for poly in polys], \
        [str(nets[i]) if i < len(nets) else "" for i in range(len(polys))]


# ---------------------------------------------------------------------------
# netlist-ink：E1..E5
# ---------------------------------------------------------------------------
def netlist_ink(d, tol=DEFAULT_TOL):
    polys, nets = _polys(d)
    pins = d.get("pins") or []
    poly_segs = []
    for i, poly in enumerate(polys):
        poly_segs.append((poly, [(nets[i], a, b) for a, b in zip(poly, poly[1:])]))

    uf = _UF(len(polys))
    for i in range(len(polys)):
        for j in range(i + 1, len(polys)):
            hit = False
            for _n, a, b in poly_segs[i][1]:
                for _m, c, e in poly_segs[j][1]:
                    if _intersects(a, b, c, e):
                        hit = True
                        break
                if hit:
                    break
            if hit:
                uf.union(i, j)

    pin_hit = []
    for p in pins:
        pt = (float(p["x"]), float(p["y"]))
        hits = [i for i, (_poly, ss) in enumerate(poly_segs)
                if any(_on_seg(pt, a, b, tol) for _n, a, b in ss)]
        pin_hit.append((p, hits))

    net_pins = {}
    for p in pins:
        net_pins.setdefault(str(p.get("node")), []).append(p)

    e1, e2, e3, e4, e5 = [], [], [], [], []
    for net, ps in sorted(net_pins.items()):
        comps = {}
        for p in ps:
            pt = (float(p["x"]), float(p["y"]))
            hits = next((h for q, h in pin_hit if q is p), [])
            same = [i for i in hits if nets[i] == net]
            foreign = [i for i in hits if nets[i] != net]
            if not same:
                (e3 if foreign else e1).append({
                    "net": net, "pin": '%s.%s' % (p.get("name"), p.get("pin")),
                    "why": "on_foreign_ink" if foreign else "no_ink",
                    "xy": [round(pt[0], 1), round(pt[1], 1)],
                    "foreign_nets": sorted({nets[i] for i in foreign})})
            else:
                comps.setdefault(uf.find(same[0]), []).append(
                    '%s.%s' % (p.get("name"), p.get("pin")))
            if foreign:
                for i in foreign:
                    e3.append({"net": net, "pin": '%s.%s' % (p.get("name"), p.get("pin")),
                               "why": "on_foreign_ink", "foreign_net": nets[i]})
        if len(comps) > 1:
            e2.append({"net": net, "pieces": [sorted(v) for v in comps.values()]})

    by_net = {}
    for i, n in enumerate(nets):
        by_net.setdefault(n, []).append(i)
    for net, idxs in sorted(by_net.items()):
        if net in net_pins:
            continue
        if len({uf.find(i) for i in idxs}) > 1:
            e4.append({"net": net, "pieces": len({uf.find(i) for i in idxs})})

    for i in range(len(pins)):
        for j in range(i + 1, len(pins)):
            a, b = pins[i], pins[j]
            if str(a.get("node")) == str(b.get("node")):
                continue
            if math.hypot(float(a["x"]) - float(b["x"]),
                          float(a["y"]) - float(b["y"])) <= tol:
                e5.append({"a": '%s.%s@%s' % (a.get("name"), a.get("pin"), a.get("node")),
                           "b": '%s.%s@%s' % (b.get("name"), b.get("pin"), b.get("node"))})
    return {"E1": e1, "E2": e2, "E3": e3, "E4": e4, "E5": e5}


# ---------------------------------------------------------------------------
# no-ring：同一 net 的墨迹同时贴 ink bbox 两条边（<1 格）
# ---------------------------------------------------------------------------
def no_ring(d, edge_grid=1.0):
    polys, nets = _polys(d)
    if not polys:
        return {"hits": [], "bbox": None}
    xs = [p[0] for poly in polys for p in poly]
    ys = [p[1] for poly in polys for p in poly]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    k = float(d.get("scale_x") or 1.0)          # SVG 单位 / 格
    eps = edge_grid * k
    cell = float(d.get("cell_cm") or 1.0)
    # 口径：**逐条折线**判"整页干线"——一条折线同时贴 ink bbox 的
    # 左右（横贯）或上下（纵贯）两条**对边**，才算把页面切开的框边。
    # 只贴相邻边（L 形引线、端口 riser、拐角接点）不是框：那是接点。
    # 依据：D1 的病灶是"一根线绕到页面顶端横过整页 / 沿页面外缘走一圈"，
    # 其特征就是单条折线跨过整页；G13 旧图的顶轨与底轨都命中。
    hits = []
    for poly, net in zip(polys, nets):
        sides = set()
        for x, y in poly:
            if x - x0 <= eps:
                sides.add("left")
            if x1 - x <= eps:
                sides.add("right")
            if y - y0 <= eps:
                sides.add("top")
            if y1 - y <= eps:
                sides.add("bottom")
        if ("left" in sides and "right" in sides) or \
                ("top" in sides and "bottom" in sides):
            length = sum(math.hypot(b[0] - a[0], b[1] - a[1])
                         for a, b in zip(poly, poly[1:]))
            hits.append({"net": net, "sides": sorted(sides),
                         "len_cm": round(length / k * cell, 2),
                         "pts": [[round(a, 1), round(b, 1)] for a, b in poly[:4]]})
    return {"hits": hits, "bbox": [round(v, 1) for v in (x0, y0, x1, y1)]}


# ---------------------------------------------------------------------------
# page-width / cell
# ---------------------------------------------------------------------------
def page_width(d):
    polys, _nets = _polys(d)
    if not polys:
        return {"ok": None, "reason": "no wire_polys"}
    xs = [p[0] for poly in polys for p in poly]
    ys = [p[1] for poly in polys for p in poly]
    k = float(d.get("scale_x") or 1.0)
    cell = d.get("cell_cm")
    span = {"x": (max(xs) - min(xs)) / k, "y": (max(ys) - min(ys)) / k}
    if cell is None:
        return {"ok": False, "reason": "sidecar 缺 cell_cm（无法换算 cm）",
                "span_grid": {kk: round(v, 3) for kk, v in span.items()}}
    return {"ok": True,
            "width_cm": round(span["x"] * float(cell), 3),
            "height_cm": round(span["y"] * float(cell), 3),
            "cell_cm": round(float(cell), 3),
            "span_grid": {kk: round(v, 3) for kk, v in span.items()}}


def audit(path, tol=DEFAULT_TOL):
    d = json.load(open(path, encoding="utf-8"))
    return {"file": os.path.basename(path),
            "netlist_ink": netlist_ink(d, tol),
            "no_ring": no_ring(d),
            "page": page_width(d)}


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    root = argv[0]
    ids = None
    tol = DEFAULT_TOL
    if "--ids" in argv:
        ids = set(argv[argv.index("--ids") + 1].split(","))
    if "--tol" in argv:
        tol = float(argv[argv.index("--tol") + 1])
    files = sorted(glob.glob(os.path.join(root, "*.geom.json")))
    rows = []
    for f in files:
        fid = os.path.basename(f).split(".")[0]
        if ids and fid not in ids:
            continue
        try:
            rows.append((fid, audit(f, tol)))
        except Exception as exc:                        # noqa: BLE001
            print("%-6s 读取失败 %s" % (fid, exc))
    if "--json" in argv:
        print(json.dumps({fid: r for fid, r in rows}, ensure_ascii=False, indent=2))
        return 0
    print("%-6s %-28s %-24s %s" % ("图", "netlist-ink", "no-ring", "page"))
    tot = {"E": 0, "ring": 0, "pw": 0}
    for fid, r in rows:
        nk = r["netlist_ink"]
        e_n = {k: len(v) for k, v in nk.items() if v}
        ring = r["no_ring"]["hits"]
        page = r["page"]
        tot["E"] += sum(e_n.values())
        tot["ring"] += len(ring)
        pw = ""
        if page.get("ok"):
            if not (4.0 <= page["width_cm"] <= 10.0):
                tot["pw"] += 1
                pw = "W=%.2fcm 超限" % page["width_cm"]
            else:
                pw = "W=%.2fcm H=%.2fcm cell=%.3f" % (
                    page["width_cm"], page["height_cm"], page["cell_cm"])
        else:
            pw = page.get("reason") or "?"
        print("%-6s %-28s %-24s %s"
              % (fid, " ".join("%s=%d" % (k, v) for k, v in e_n.items()) or "OK",
                 "; ".join("%s:%s %.1fcm" % (h["net"], "/".join(h["sides"]),
                                             h["len_cm"]) for h in ring) or "0",
                 pw))
        for k in ("E1", "E2", "E3"):
            for it in nk[k][:4]:
                print("      %s net=%s %s" % (k, it.get("net"),
                                              it.get("pin") or it.get("pieces")))
    print("\nTOTAL figs=%d  E1..E5=%d  no-ring=%d  page-width超限=%d"
          % (len(rows), tot["E"], tot["ring"], tot["pw"]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
