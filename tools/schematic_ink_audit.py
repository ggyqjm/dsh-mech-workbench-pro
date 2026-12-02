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
    # v1.14.0 S4：电源端口化后同一电源/地网由**同名符号**表示（KiCad 同款），
    # 不再要求墨迹单块——E2 按名字等电位放行（判据只放行，不放宽它网）。
    power_nets = {str(p.get("node")) for p in pins
                  if str(p.get("name")) in ("PWR", "gnd", "GND", "VCC")}
    # S8（lead ②）：折行同名网标（NET）与电源符号同级——两架靠名字等电位，
    # 墨迹天然分成两块，不算 E2 分裂。
    power_nets |= {str(p.get("node")) for p in pins
                   if str(p.get("name")) == "NET"}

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
        if len(comps) > 1 and net not in power_nets:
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
    # v1.14.0 S4 口径（Lead 裁定）：**网级并集**同时触碰 bbox 三条不同边
    # 才算"框"。旧口径"单条折线贴左右对边"会把合法宽网（G14 的 net2 一条
    # 横贯集电极网）误判成框——两条边是宽网，三条边才是框。
    # 电源/地网（同名符号等电位）天然会在多处落符号、并集贴三边，不是"框"。
    pins = d.get("pins") or []
    power_nets = {str(p.get("node")) for p in pins
                  if str(p.get("name")) in ("PWR", "gnd", "GND", "VCC")}
    # S8：折行同名网标网在两架各有一段墨迹，并集天然贴左右两侧 → 不是"框"。
    power_nets |= {str(p.get("node")) for p in pins
                   if str(p.get("name")) == "NET"}
    hits = []
    by_net = {}
    for poly, net in zip(polys, nets):
        if str(net) in power_nets:
            continue
        ent = by_net.setdefault(net, {"sides": set(), "len": 0.0,
                                      "pts": [[round(a, 1), round(b, 1)]
                                              for a, b in poly[:4]]})
        for x, y in poly:
            if x - x0 <= eps:
                ent["sides"].add("left")
            if x1 - x <= eps:
                ent["sides"].add("right")
            if y - y0 <= eps:
                ent["sides"].add("top")
            if y1 - y <= eps:
                ent["sides"].add("bottom")
        ent["len"] += sum(math.hypot(b[0] - a[0], b[1] - a[1])
                          for a, b in zip(poly, poly[1:]))
    for net, ent in by_net.items():
        if len(ent["sides"]) >= 3:
            hits.append({"net": net, "sides": sorted(ent["sides"]),
                         "len_cm": round(ent["len"] / k * cell, 2),
                         "pts": ent["pts"]})
    return {"hits": hits, "bbox": [round(v, 1) for v in (x0, y0, x1, y1)]}


# ---------------------------------------------------------------------------
# long-seg（I31）/ page-width / cell
# ---------------------------------------------------------------------------
def _power_net_names(d):
    """电源/地网名（K-14）：侧车 pins 的 PWR/gnd/GND/VCC + power_ports.net。"""
    names = set()
    for p in d.get("pins") or []:
        if not isinstance(p, dict):
            continue
        if str(p.get("name")) in ("PWR", "gnd", "GND", "VCC") \
                and p.get("node") is not None:
            names.add(str(p.get("node")))
    for pp in d.get("power_ports") or []:
        if isinstance(pp, dict) and pp.get("net") is not None:
            names.add(str(pp.get("net")))
    return names


def long_seg(d, frac_span=0.6, frac_page=0.6):
    """I31（v1.15.0 lead 修尺）：量**合并后的共线覆盖**，不量原始段。

    a) 贴边横贯：H 段 ≥0.60×页宽 且 距最近页边 ≤1.0 格；
                  V 段 ≥0.70×页高 且同条件；
    b) 整幅横贯：H 段 ≥0.80×页宽（不论位置）；V 段 ≥0.85×页高。
    """
    page = d.get("page_cm") or {}
    w_cm = float(page.get("w") or 0.0)
    h_cm = float(page.get("h") or 0.0)
    k = float(d.get("scale_x") or 1.0)
    cell = float(d.get("cell_cm") or 1.0)
    pt2cm = 1.0 / 28.4528
    polys, nets = _polys(d)
    if not polys:
        return {"ok": None, "hits": [], "limit_cm": None}
    # K-14（v1.16，lead 授权）：电源/地横轨是教材式汇流母线，I31 只豁免
    # supply/ground/power 网；信号/时钟网照旧严格。
    _power_nets = _power_net_names(d)
    if w_cm <= 0 or h_cm <= 0:
        # 无 page_cm 时退回"0.6×内容跨度"旧口径（只用于缺数据的辅助图）
        xs = [p[0] for poly in polys for p in poly]
        ys = [p[1] for poly in polys for p in poly]
        span = max(max(xs) - min(xs), max(ys) - min(ys)) / k * cell
        limit = frac_span * span
        hits = [{"net": str(net),
                 "len_cm": round(math.hypot(b[0] - a[0], b[1] - a[1])
                                 / k * cell, 2)}
                for poly, net in zip(polys, nets)
                for a, b in zip(poly, poly[1:])
                if math.hypot(b[0] - a[0], b[1] - a[1]) / k * cell > limit]
        return {"ok": not hits, "limit_cm": round(limit, 2), "hits": hits}
    edge = 1.0 * k
    w_pt, h_pt = w_cm / pt2cm, h_cm / pt2cm
    hmap, vmap = {}, {}
    for i, poly in enumerate(polys):
        net = str(nets[i]) if i < len(nets) else ""
        for a, b in zip(poly, poly[1:]):
            if abs(a[1] - b[1]) <= 1e-6:
                hmap.setdefault((net, round(a[1], 6)), []).append((a[0], b[0]))
            elif abs(a[0] - b[0]) <= 1e-6:
                vmap.setdefault((net, round(a[0], 6)), []).append((a[1], b[1]))
    hits = []
    for (net, y), ivs in hmap.items():
        if net in _power_nets:          # K-14：电源/地轨豁免
            continue
        for x0, x1 in _merge_intervals(ivs):
            dx = x1 - x0
            fr = dx * pt2cm / w_cm
            dist = min(y, h_pt - y)
            if fr >= 0.80 or (fr >= 0.60 and dist <= edge):
                hits.append({"net": net, "axis": "H", "frac": round(fr, 3),
                             "len_cm": round(dx * pt2cm, 2)})
    for (net, x), ivs in vmap.items():
        if net in _power_nets:          # K-14：电源/地轨豁免
            continue
        for y0, y1 in _merge_intervals(ivs):
            dy = y1 - y0
            fr = dy * pt2cm / h_cm
            dist = min(x, w_pt - x)
            if fr >= 0.85 or (fr >= 0.70 and dist <= edge):
                hits.append({"net": net, "axis": "V", "frac": round(fr, 3),
                             "len_cm": round(dy * pt2cm, 2)})
    return {"ok": not hits, "limit_cm": round(frac_page * w_cm, 2),
            "hits": hits}


def _merge_intervals(ivs):
    out = []
    for a, b in sorted((min(x, y), max(x, y)) for x, y in ivs):
        if out and a <= out[-1][1] + 1e-9:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def i31_band(d, frac=0.60, edge_grid=1.0):
    """I31 贴边双车道（v1.15.0 lead 新尺）：同网在同一贴边带内
    （距该页边 ≤1.0 格）的所有共线 run 的区间并集 ≥60% 页宽/高 → 红。
    """
    page = d.get("page_cm") or {}
    w_cm = float(page.get("w") or 0.0)
    h_cm = float(page.get("h") or 0.0)
    if w_cm <= 0 or h_cm <= 0:
        return {"hits": []}
    k = float(d.get("scale_x") or 1.0)
    edge = edge_grid * k
    pt2cm = 1.0 / 28.4528
    w_pt, h_pt = w_cm / pt2cm, h_cm / pt2cm
    polys, nets = _polys(d)
    hmap, vmap = {}, {}
    for i, poly in enumerate(polys):
        net = str(nets[i]) if i < len(nets) else ""
        for a, b in zip(poly, poly[1:]):
            if abs(a[1] - b[1]) <= 1e-6:
                hmap.setdefault((net, round(a[1], 6)), []).append((a[0], b[0]))
            elif abs(a[0] - b[0]) <= 1e-6:
                vmap.setdefault((net, round(a[0], 6)), []).append((a[1], b[1]))
    _power_nets = _power_net_names(d)      # K-14：电源/地轨豁免
    hits = []
    for net in {n for n, _y in hmap}:
        if net in _power_nets:
            continue
        for side in ("T", "B"):
            rows = []
            for (n, y), ivs in hmap.items():
                if n != net:
                    continue
                dist = y if side == "T" else (h_pt - y)
                if dist <= edge:
                    rows.extend(ivs)
            if len(rows) < 2:
                continue
            merged = _merge_intervals(rows)
            span = merged[-1][1] - merged[0][0]
            fr = span * pt2cm / w_cm
            if fr >= frac:
                hits.append({"net": net, "band": "H" + side,
                             "frac": round(fr, 2)})
    for net in {n for n, _x in vmap}:
        if net in _power_nets:
            continue
        for side in ("L", "R"):
            cols = []
            for (n, x), ivs in vmap.items():
                if n != net:
                    continue
                dist = x if side == "L" else (w_pt - x)
                if dist <= edge:
                    cols.extend(ivs)
            if len(cols) < 2:
                continue
            merged = _merge_intervals(cols)
            span = merged[-1][1] - merged[0][0]
            fr = span * pt2cm / h_cm
            if fr >= frac:
                hits.append({"net": net, "band": "V" + side,
                             "frac": round(fr, 2)})
    return {"hits": hits}


_GATE_TYPES = frozenset(("AND", "NAND", "OR", "NOR", "NOT", "XOR",
                         "XNOR", "BUFFER"))


def block_pin_names(d):
    """I35（v1.15.0 lead 新尺）：digital_seq 的块脚必须有块内 pinname 标签。"""
    if str(d.get("layout_kind") or "") != "digital_seq":
        return {"missing": [], "npin": 0, "nlabel": 0}
    cell = float(d.get("scale_x") or 1.0)
    blocks = d.get("blocks") or []
    labels = d.get("labels") or []
    types = d.get("block_types") or []
    missing = []
    npin = 0
    for i, b in enumerate(blocks):
        br = b.get("rect")
        if not br or len(br) < 4:
            continue
        bx0, by0 = float(br[0]), float(br[1])
        bx1, by1 = bx0 + float(br[2]), by0 + float(br[3])
        btype = str(types[i]).upper() if i < len(types) else ""
        if btype in _GATE_TYPES:
            continue
        for p in b.get("ports") or []:
            npin += 1
            nm = str(p.get("name") or "").strip().lower()
            px, py = float(p.get("x")), float(p.get("y"))
            hit = False
            for lb in labels:
                if str(lb.get("owner")) != str(b.get("id")):
                    continue
                if str(lb.get("kind")) != "pinname":
                    continue
                text = str(lb.get("text") or "")
                for ch in ("$", "{", "}", "\\"):
                    text = text.replace(ch, "")
                text = text.replace("mathrm", "").strip().lower()
                if text != nm:
                    continue
                r = lb.get("rect") or []
                if len(r) < 4:
                    continue
                cx = float(r[0]) + float(r[2]) / 2.0
                cy = float(r[1]) + float(r[3]) / 2.0
                if not (bx0 <= cx <= bx1 and by0 <= cy <= by1):
                    continue
                if ((cx - px) ** 2 + (cy - py) ** 2) ** 0.5 > 1.6 * cell:
                    continue
                hit = True
                break
            if not hit:
                missing.append("%s.%s" % (b.get("id"), p.get("name")))
    nlabel = sum(1 for lb in labels if str(lb.get("kind")) == "pinname")
    return {"missing": missing, "npin": npin, "nlabel": nlabel}


def page_width(d):
    polys, _nets = _polys(d)
    cell = d.get("cell_cm")
    # v1.14.0 S4 口径（Lead 裁定）：可见性由"纸多大 + 一格多大"决定，
    # 不是墨迹占纸多少。S-7 起 sidecar 带真实 page_cm（含白边），优先读它。
    page = d.get("page_cm")
    if page and page.get("w") and page.get("h"):
        if cell is None:
            return {"ok": False, "reason": "sidecar 缺 cell_cm（无法换算 cm）"}
        return {"ok": True,
                "width_cm": round(float(page["w"]), 3),
                "height_cm": round(float(page["h"]), 3),
                "cell_cm": round(float(cell), 3),
                "source": "page_cm"}
    if not polys:
        return {"ok": None, "reason": "no wire_polys / page_cm"}
    xs = [p[0] for poly in polys for p in poly]
    ys = [p[1] for poly in polys for p in poly]
    k = float(d.get("scale_x") or 1.0)
    span = {"x": (max(xs) - min(xs)) / k, "y": (max(ys) - min(ys)) / k}
    if cell is None:
        return {"ok": False, "reason": "sidecar 缺 cell_cm（无法换算 cm）",
                "span_grid": {kk: round(v, 3) for kk, v in span.items()}}
    return {"ok": True,
            "width_cm": round(span["x"] * float(cell), 3),
            "height_cm": round(span["y"] * float(cell), 3),
            "cell_cm": round(float(cell), 3),
            "source": "ink",
            "span_grid": {kk: round(v, 3) for kk, v in span.items()}}


def opamp_polarity(d):
    """运放极性：反馈输入必须画在字形 ``−``（上）侧。

    只读**渲染侧车**的 ``pins``（x/y/node），不读 ``blocks[].ports``——
    否则等于用布局计划量自己。上下方向由 sidecar ``affine.sign`` 决定
    （sign<0 → y 越小越上；缺省按 SVG 向下）。
    """
    groups = {}
    for p in d.get("pins") or []:
        groups.setdefault(str(p.get("name")), []).append(p)
    aff = d.get("affine") or {}
    sign = aff.get("sign")
    if sign is None:
        sy = d.get("scale_y")
        sign = -1.0 if (sy is None or float(sy) >= 0) else 1.0
    upper_smaller = float(sign) < 0
    # 地/电源网：落在其上的两脚件是负载，不是反馈（与布局端同口径）
    rails = {str(p.get("node")) for p in (d.get("pins") or [])
             if str(p.get("name", "")).lower() in ("gnd", "pwr", "vcc", "vee")}
    # 两脚器件（节点对）——用于判反馈是否经 R/C 回到输入
    two = []
    for nm, ps in groups.items():
        if nm.upper() in ("GND", "PWR", "NET", "VCC"):
            continue
        pnames = {str(p.get("pin")) for p in ps}
        if len(ps) == 2 and pnames <= {"1", "2"}:
            two.append({str(p.get("node")) for p in ps})
    hits = []
    checked = 0
    for nm, ps in groups.items():
        by_pin = {str(p.get("pin")): p for p in ps}
        if not {"in1", "in2", "out"} <= set(by_pin):
            continue
        checked += 1
        n1 = str(by_pin["in1"].get("node"))
        n2 = str(by_pin["in2"].get("node"))
        no = str(by_pin["out"].get("node"))

        def _fb(nd):
            if nd in rails:
                return False
            return nd == no or {nd, no} in two

        fb1, fb2 = _fb(n1), _fb(n2)
        if fb1 and fb2:
            hits.append({"block": nm, "rule": "double-feedback",
                         "feedback_net": "%s/%s" % (n1, n2)})
            continue
        if fb2 and not fb1:
            fb_net = n2
        elif fb1 and not fb2:
            fb_net = n1
        else:
            continue
        y1 = float(by_pin["in1"]["y"])
        y2 = float(by_pin["in2"]["y"])
        in1_upper = (y1 < y2) if upper_smaller else (y1 > y2)
        want_in1_upper = (fb_net == n1)
        if in1_upper != want_in1_upper:
            hits.append({"block": nm, "rule": "polarity",
                         "feedback_net": fb_net,
                         "upper_net": n1 if in1_upper else n2,
                         "y_in1": round(y1, 3), "y_in2": round(y2, 3)})
    return {"ok": not hits, "checked": checked, "hits": hits}


def detour(d, min_ratio=2.0):
    """报告指标（不升门）：逐网 `ink_len / Manhattan_MST(引脚)`。"""
    pins = {}
    for p in d.get("pins") or []:
        pins.setdefault(str(p.get("node")), []).append(p)
    rails = {str(p.get("node")) for p in (d.get("pins") or [])
             if str(p.get("name", "")).lower() in ("gnd", "pwr", "vcc", "vee")}
    cell = float(d.get("cell_cm") or 1.0)
    k = float(d.get("scale_x") or 1.0)
    ink = {}
    for poly, net in zip(d.get("wire_polys") or [], d.get("wire_nets") or []):
        s = 0.0
        for a, b in zip(poly, poly[1:]):
            s += math.hypot(b[0] - a[0], b[1] - a[1])
        ink[str(net)] = ink.get(str(net), 0.0) + s / k * cell
    out = []
    for net, ps in pins.items():
        if net in rails or str(net) in ("", "0", "None"):
            continue
        if any(str(p.get("name")).upper() == "NET" for p in ps):
            continue
        pts = [(float(p["x"]) / k, float(p["y"]) / k) for p in ps]
        if len(pts) < 2:
            continue
        used = [0]
        rem = set(range(1, len(pts)))
        mst = 0.0
        while rem:
            best = None
            for i in used:
                for j in rem:
                    dd = abs(pts[i][0] - pts[j][0]) + abs(pts[i][1] - pts[j][1])
                    if best is None or dd < best[0]:
                        best = (dd, j)
            mst += best[0]
            used.append(best[1])
            rem.remove(best[1])
        mst_cm = mst * cell
        if mst_cm <= 1e-9:
            continue
        ratio = ink.get(net, 0.0) / mst_cm
        if ratio >= min_ratio:
            out.append({"net": net, "ratio": round(ratio, 2),
                        "ink_cm": round(ink.get(net, 0.0), 2),
                        "mst_cm": round(mst_cm, 2),
                        "pins": ["%s.%s" % (p.get("name"), p.get("pin"))
                                 for p in ps]})
    out.sort(key=lambda r: -r["ratio"])
    return {"ok": not out, "hits": out}


def ink_over_label(d, png_path):
    """I34（lead 3fd67409）：标注框内不得有贯穿式墨迹（像素级）。

    列：宽 ≥3px 且纵向覆盖 ≥85% 框高；行：高 ≥3px 且横向覆盖 ≥85% 框宽。
    排除：标注框完整落在**自己所属块**框内（块名居中/块内符号属约定）。
    返回 {"hits":[...], "skipped":[...]}；缺 PNG/依赖时返回 None。
    """
    try:
        from PIL import Image
        import numpy as np
    except Exception:
        return None
    if not png_path or not os.path.isfile(png_path):
        return None
    p0 = d.get("ink_bbox_pt") or []
    p1 = d.get("ink_bbox_px") or []
    if len(p0) != 4 or len(p1) != 4 or not p0[2] or not p0[3]:
        return None
    sx, sy = p1[2] / p0[2], p1[3] / p0[3]
    a = np.array(Image.open(png_path).convert("L"))
    h, w = a.shape
    blocks = []
    for b in d.get("blocks") or []:
        if isinstance(b, dict) and b.get("rect"):
            blocks.append((str(b.get("id") or b.get("name") or ""), b["rect"]))
    for b in d.get("block_rects") or []:
        if isinstance(b, (list, tuple)) and len(b) >= 4:
            blocks.append(("", list(b[:4])))
    hits, skip = [], []
    for lb in d.get("labels") or []:
        r = lb.get("rect")
        if not r or len(r) != 4 or r[2] <= 0 or r[3] <= 0:
            continue
        own = str(lb.get("owner") or "")
        inside_own = False
        for bid, br in blocks:
            if bid and bid != own:
                continue
            if (br[0] - 0.6 <= r[0] and br[1] - 0.6 <= r[1]
                    and br[0] + br[2] + 0.6 >= r[0] + r[2]
                    and br[1] + br[3] + 0.6 >= r[1] + r[3]):
                inside_own = True
                break
        x0 = int(round(p1[0] + (r[0] - p0[0]) * sx))
        y0 = int(round(p1[1] + (r[1] - p0[1]) * sy))
        x1 = int(round(x0 + r[2] * sx))
        y1 = int(round(y0 + r[3] * sy))
        x0, y0 = max(0, x0), max(0, y0)
        x1, y1 = min(w, x1), min(h, y1)
        if x1 - x0 < 8 or y1 - y0 < 8:
            continue
        m = a[y0:y1, x0:x1] < 120

        def _maxrun(flags):
            best = cur = 0
            for f in flags:
                cur = cur + 1 if f else 0
                best = max(best, cur)
            return best

        colw = _maxrun([bool(m[:, j].mean() >= 0.85)
                        for j in range(m.shape[1])])
        roww = _maxrun([bool(m[i, :].mean() >= 0.85)
                        for i in range(m.shape[0])])
        if colw < 3 and roww < 3:
            continue
        item = {"text": str(lb.get("text") or ""), "owner": own,
                "col_px": int(colw), "row_px": int(roww)}
        (skip if inside_own else hits).append(item)
    return {"hits": hits, "skipped": skip}


def _ink_rects(d):
    out = []
    for b in d.get("body_ink") or []:
        r = b.get("rect") if isinstance(b, dict) else b
        if isinstance(r, (list, tuple)) and len(r) >= 4:
            out.append([float(r[0]), float(r[1]), float(r[2]), float(r[3])])
    return out


def _own_ink_rects(d, owner):
    out = set()
    for b in d.get("bodies") or []:
        if not isinstance(b, dict):
            continue
        if str(b.get("kind")) == "port":      # B1：port 条目只进 port_glyph_boxes
            continue
        if str(b.get("owner")) != str(owner):
            continue
        r = b.get("rect")
        if isinstance(r, (list, tuple)) and len(r) >= 4:
            out.add(tuple(round(float(v), 3) for v in r[:4]))
    return out


def label_on_glyph(d, min_frac=0.15):
    """I7 产品自查（R5 口径）：label rect 内非本符号 body_ink 覆盖 ≥15%。"""
    blocks = []
    for b in d.get("blocks") or []:
        if isinstance(b, dict) and b.get("rect"):
            blocks.append((str(b.get("id") or b.get("name") or ""),
                           list(b["rect"])))
    inks = _ink_rects(d)
    hits = []
    for lb in d.get("labels") or []:
        r = lb.get("rect")
        if not r or len(r) < 4 or r[2] <= 0 or r[3] <= 0:
            continue
        own = str(lb.get("owner") or "")
        inside_own = False
        for bid, br in blocks:
            if bid and bid != own:
                continue
            if (br[0] - 0.6 <= r[0] and br[1] - 0.6 <= r[1]
                    and br[0] + br[2] + 0.6 >= r[0] + r[2]
                    and br[1] + br[3] + 0.6 >= r[1] + r[3]):
                inside_own = True
                break
        if inside_own:
            continue
        own_rt = _own_ink_rects(d, own)
        area = float(r[2]) * float(r[3])
        cover = 0.0
        for ir in inks:
            if tuple(round(float(v), 3) for v in ir) in own_rt:
                continue
            ox = min(r[0] + r[2], ir[0] + ir[2]) - max(r[0], ir[0])
            oy = min(r[1] + r[3], ir[1] + ir[3]) - max(r[1], ir[1])
            if ox > 0 and oy > 0:
                cover += ox * oy
        if area > 0 and cover / area >= min_frac:
            hits.append({"text": str(lb.get("text") or ""), "owner": own,
                         "frac": round(cover / area, 3)})
    return {"hits": hits}


def _seg_in_rect_len(a, b, r):
    n = 120
    ln = math.hypot(b[0] - a[0], b[1] - a[1])
    cnt = 0
    for i in range(n + 1):
        t = i / float(n)
        x = a[0] + (b[0] - a[0]) * t
        y = a[1] + (b[1] - a[1]) * t
        if r[0] <= x <= r[0] + r[2] and r[1] <= y <= r[1] + r[3]:
            cnt += 1
    return ln * cnt / float(n + 1)


def label_over_wire(d, min_pt=2.0):
    """I8 产品自查：label rect 内导线墨迹长度 ≥2pt。"""
    polys, nets = _polys(d)
    hits = []
    for lb in d.get("labels") or []:
        r = lb.get("rect")
        if not r or len(r) < 4:
            continue
        total = 0.0
        for poly in polys:
            for a, b in zip(poly, poly[1:]):
                total += _seg_in_rect_len(a, b, r)
        if total >= min_pt:
            hits.append({"text": str(lb.get("text") or ""),
                         "owner": str(lb.get("owner") or ""),
                         "len_pt": round(total, 2)})
    return {"hits": hits}


def audit(path, tol=DEFAULT_TOL):
    d = json.load(open(path, encoding="utf-8"))
    return {"file": os.path.basename(path),
            "netlist_ink": netlist_ink(d, tol),
            "no_ring": no_ring(d),
            "long_seg": long_seg(d),
            "i31_band": i31_band(d),
            "block_pin_names": block_pin_names(d),
            "opamp_polarity": opamp_polarity(d),
            "detour": detour(d),
            "ink_over_label": ink_over_label(
                d, path.replace(".geom.json", ".png")),
            "label_on_glyph": label_on_glyph(d),
            "label_over_wire": label_over_wire(d),
            "net_fold": d.get("net_fold") or {"count": 0},
            "layout_kind": d.get("layout_kind"),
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
            if not (3.0 <= page["width_cm"] <= 10.0):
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
