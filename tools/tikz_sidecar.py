#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.7.2 T2：circuitikz 通道的几何 sidecar（oracle 引脚级比对输入）。

病史：sidecar 生产者只有 mpl 通道（schematic_v2.render 落盘 sidecar 文件），
v1.7.x 产品渲染通道（circuitikz）不写 → sch_render_golden --all 42 张里
34 张 oracle 报"没有 geometry sidecar"（预言机 8/42）。

本模块把 test/cases/tikz_cases.py 里已验证的侧车机制（tex 坐标解析 +
SVG 仿射标定）提为产品代码；标定失败大声失败（SidecarError）——
静默不写 sidecar 正是 v1.7.1 的病根，不许复发。
"""
import json
import math
import os
import re
import sys

PT_PER_CM = 72.0 / 2.54          # 28.3465（与 tools/tikz_toolchain.py 同值）

_NUM = r"(-?[0-9]+[.]?[0-9]*)"
_PT = r"\(" + _NUM + r",\s*" + _NUM + r"\)"


# ---------------------------------------------------------------------------
# tex 解析（test/cases/tikz_cases.parse_tex 原样提升，正则改 [.] 字符类）
# ---------------------------------------------------------------------------
def parse_tex(tex):
    """抽出 to[] 元件端点 / node 引线端 / 走线折线 / 圆点 / ground 与 ocirc。"""
    devices, node_leads, wires, dots, gnd_ocirc = [], [], [], [], []
    dev_re = re.compile(r"\\draw\s+%s\s+to\[([^\]]*)\]\s*%s\s*;" % (_PT, _PT))
    for m in dev_re.finditer(tex):
        devices.append(((float(m.group(1)), float(m.group(2))),
                        (float(m.group(4)), float(m.group(5))),
                        m.group(3)))
    lead_re = re.compile(r"\\draw\s+%s\s+--\s*\(([A-Za-z][A-Za-z0-9_]*)[.]"
                         r"([A-Za-z0-9_]+)\)\s*;" % _PT)
    for m in lead_re.finditer(tex):
        node_leads.append((m.group(3), (float(m.group(1)), float(m.group(2))),
                           m.group(4)))
    gnd_re = re.compile(r"\\draw\s+\(%s,\s*%s\)\s*node\[(ground|ocirc)\]"
                        % (_NUM, _NUM))
    for m in gnd_re.finditer(tex):
        gnd_ocirc.append((float(m.group(1)), float(m.group(2)), m.group(3)))
    wire_re = re.compile(r"\\draw\s+((?:\(%s,\s*%s\)|\s|--)+);\s*$"
                         % (_NUM, _NUM), re.MULTILINE)
    for m in wire_re.finditer(tex):
        body = m.group(1)
        if ("to[" in body or "node[" in body or "circle" in body
                or re.search(r"\([A-Za-z][A-Za-z0-9_]*[.][A-Za-z0-9_]+", body)):
            continue
        pts = [(float(a), float(b)) for a, b in re.findall(_PT, body)]
        if len(pts) >= 2:
            wires.append(pts)
    for m in re.finditer(r"\\filldraw\s+%s\s+circle" % _PT, tex):
        dots.append((float(m.group(1)), float(m.group(2))))
    all_pts = []
    for pts in wires:
        all_pts.extend(pts)
    for p1, p2, _b in devices:
        all_pts.extend((p1, p2))
    for _n, c, _e in node_leads:
        all_pts.append(c)
    for x, y, _k in gnd_ocirc:
        all_tex_pts = (x, y)
        all_pts.append(all_tex_pts)
    all_pts.extend(dots)
    return {"devices": devices, "wires": wires, "dots": dots,
            "ground_ocirc": gnd_ocirc, "node_leads": node_leads,
            "all_pts": all_pts}


# ---------------------------------------------------------------------------
# SVG 仿射标定（test/cases/tikz_cases 同链路）
# ---------------------------------------------------------------------------
def _calibrate_by_dots(tex_dots_raw, svg_dots, K):
    """圆点锚点 + 最近邻最大残差。返回 (res, sign, ex, ey)。

    S5.3f：对称点阵（合并覆盖后结点变多）会让 sign=+1/-1 出现同分，
    旧版取 min 会偶发选中 +1（G2 实测），整张侧车错位 → 全脚悬空。
    pymupdf 导出固定 y 向下（tikz y 向上）→ sign=-1；同分时优先 -1。
    """
    tex_dots = sorted(tex_dots_raw, key=lambda p: (p[1], p[0]))
    sols = []
    for t0 in tex_dots:
        for s0 in svg_dots:
            for sign in (1.0, -1.0):
                ex = s0[0] - K * t0[0]
                ey = s0[1] - sign * K * t0[1]
                res = 0.0
                for t in tex_dots:
                    px = ex + K * t[0]
                    py = ey + sign * K * t[1]
                    res = max(res, min(math.hypot(px - sx, py - sy)
                                       for sx, sy in svg_dots))
                sols.append((res, sign, ex, ey))
    best_res = min(s[0] for s in sols)
    near = [s for s in sols if s[0] <= best_res + 0.25 * K]
    neg = [s for s in near if s[1] < 0]
    return min(neg) if neg else min(sols)


def _calibrate_by_ends(td, svg_data, K, tol=0.08):
    """无结点圆点时的标定（B21-4）：tex 全端点 ↔ SVG 线段端点多数表决。"""
    svg_raw = []
    for seg in svg_data["segments"]:
        svg_raw.append(seg["p1"])
        svg_raw.append(seg["p2"])
    tex_pts = sorted({(round(p[0], 6), round(p[1], 6))
                      for p in td["all_pts"]})
    if not svg_raw or not tex_pts:
        return None
    q = 2.0 * tol
    index = {}
    seen = set()
    svg_pts = []
    for s in svg_raw:
        key = (round(s[0] / tol), round(s[1] / tol))
        if key in seen:
            continue
        seen.add(key)
        svg_pts.append(s)
        index.setdefault((int(math.floor(s[0] / q)),
                          int(math.floor(s[1] / q))), []).append(s)

    def hit(px, py):
        bx, by = int(math.floor(px / q)), int(math.floor(py / q))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for s in index.get((bx + dx, by + dy), ()):
                    if abs(px - s[0]) <= tol and abs(py - s[1]) <= tol:
                        return True
        return False

    best = None
    for sign in (1.0, -1.0):
        for t0 in tex_pts:
            for s0 in svg_pts:
                ex = s0[0] - K * t0[0]
                ey = s0[1] - sign * K * t0[1]
                inl = 0
                for t in tex_pts:
                    if hit(ex + K * t[0], ey + sign * K * t[1]):
                        inl += 1
                if best is None or inl > best[0]:
                    best = (inl, sign, ex, ey)
    if best is None or best[0] < max(4, int(round(0.6 * len(tex_pts)))):
        return None
    _inl, sign, ex, ey = best
    return 0.0, sign, ex, ey


def _pick_offset(cands, prefer_x=0.0):
    """同分候选里取 |ox-prefer_x| 最小者（v1.10.0 T8）。

    端点表决在"缩进/外伸引脚"的图上常有同分平移解（例：异形门输入缩进
    2u、输出伸出 6u 时，ox=±1u 与 ox=0 得分相同）。取最小偏移，保证
    sidecar 的 block_borders/pins 不被静默平移——否则墨迹与侧写错位
    1u，E3/E4/连通性全部假红（曾实测）。
    """
    return min(cands, key=lambda c: (abs(c[0] - prefer_x), abs(c[1])))


def build_sidecar(drawing, td, svg_data, scale):
    """解析 tex 坐标 + SVG 圆点解仿射，产出 oracle geometry sidecar。

    仿射：x_svg = ex + K·x_cm；y_svg = ey ± K·y_cm，K = PT_PER_CM·scale。
    两组点按 (y,x) 规范排序逐一配对，y 翻转两个假设取残差小者并全体复核。
    """
    K = PT_PER_CM * scale
    svg_dots = [c["c"] for c in svg_data["circles"]
                if 1.45 * scale <= c["r"] <= 1.75 * scale]
    # v1.9.0 D1：门级图跳过圆点标定——反相泡（d=0.12 格，r=1.7·scale pt）
    # 与结点黑点（0.07 格）尺寸同量级，都会落进上面的滤波区间，圆点配对
    # 必然错配；端点标定（引脚/端子 ↔ 线段端点表决）对门级图完全够用。
    if drawing.get("layout_kind") != "digital_gates" \
            and len(td["dots"]) >= 2 and len(svg_dots) >= len(td["dots"]):
        res, sign, ex, ey = _calibrate_by_dots(td["dots"], svg_dots, K)
        if res > 1.2 * scale:
            return None, "仿射残差 %.2fpt 过大（sign=%+g）" % (res, sign)
    else:
        calib = _calibrate_by_ends(td, svg_data, K)
        if calib is None:
            return None, ("标定失败：tex 圆点 %d / SVG 候选圆 %d，"
                          "端点表决亦无多数"
                          % (len(td["dots"]), len(svg_dots)))
        res, sign, ex, ey = calib

    def M(p):
        return (ex + K * p[0], ey + sign * K * p[1])

    def rect(r):
        p1 = M((min(r[0], r[2]), min(r[1], r[3])))
        p2 = M((max(r[0], r[2]), max(r[1], r[3])))
        return [min(p1[0], p2[0]), min(p1[1], p2[1]),
                abs(p2[0] - p1[0]), abs(p2[1] - p1[1])]

    pins, bodies, block_rects, block_types = [], [], [], []
    dev_pin_pts = []
    for dev in drawing.get("devices", []):
        for idx, pin in enumerate(dev["pins"]):
            dev_pin_pts.append((pin,
                                dev["a_node"] if idx == 0 else dev["b_node"],
                                dev["name"], str(idx + 1)))
    eng_pin_pts = [q for q, _n, _m, _p in dev_pin_pts]
    for blk in drawing.get("blocks", []):
        for _tname, tpos in blk.get("terminals", {}).items():
            eng_pin_pts.append(tpos)
    tex_ends = []
    for p1, p2, _b in td["devices"]:
        tex_ends.extend((p1, p2))
    for _n, c, _e in td["node_leads"]:
        tex_ends.append(c)
    tex_ends.extend(td.get("all_pts") or [])
    tex_ends = list({(round(p[0], 6), round(p[1], 6)) for p in tex_ends})
    best_inl, cands = -1, []
    for q0 in eng_pin_pts:
        for t0 in tex_ends:
            ox = q0[0] - t0[0]
            oy = q0[1] + t0[1]
            inl = 0
            for q in eng_pin_pts:
                px, py = q[0] - ox, oy - q[1]
                for t in tex_ends:
                    if abs(px - t[0]) <= 0.05 and abs(py - t[1]) <= 0.05:
                        inl += 1
                        break
            if inl > best_inl:
                best_inl, cands = inl, [(ox, oy)]
            elif inl == best_inl:
                cands.append((ox, oy))
    # v1.14.0 S4：engine→tex 的平移是**确定量**（emit_tikz 用同一函数取
    # min x / min y），不是待猜量。多数表决在多张 1 格引线图上会出现
    # "整体错 1 格"的同分候选（本文档 G14：oy=1.5 vs 真值 2.5），
    # 器件引脚恰好落到同一引线另一端而"看起来都连上"，电源端口却落到
    # 页外（PWR 悬空）。以渲染端 frame 为准，表决只在 frame 不可得时兜底。
    try:
        from schematic_labels import engine_to_tikz_frame as _frame
        _fx, _fy = _frame(drawing)
        _near = min(cands, key=lambda c: (abs(c[0] - _fx) + abs(c[1] - _fy)))
        if abs(_near[0] - _fx) <= 0.05 and abs(_near[1] - _fy) <= 0.05:
            ox, oy = _fx, _fy
        else:
            ox, oy = _pick_offset(cands)
    except Exception:                       # pragma: no cover - 路径未挂时降级
        ox, oy = _pick_offset(cands)

    def E(q):
        """engine 坐标 → 渲染 tex 坐标（经多数表决偏移）。"""
        return (q[0] - ox, oy - q[1])
    # v1.7.2 T2：声明导线映射（engine → svg），供"字形盒"测量排除导轨段。
    # v1.7.4：补轨/地挂线并随 sidecar 下发（wire_polys）——几何门用它把
    # "落在声明导线上的墨迹段"与符号笔画区分开（短引线不再被当笔画剔除，
    # G20 的 10kΩ 压字引线才能进判据）；轨口径与渲染端 rail_runs 同源。
    try:
        from schematic_labels import rail_runs as _rail_runs
        _rail_pts, _hook = _rail_runs(drawing)
    except Exception:                       # pragma: no cover - 路径未挂时降级
        _rail_pts, _hook = [], None
    _declared_runs = ([(pts, _net, _owner)
                       for pts, _net, _owner in (drawing.get("wires") or [])]
                      + list(_rail_pts))
    if _hook:
        _declared_runs.append(([_hook[0:2], _hook[2:4]],
                               drawing.get("ground"), "gnd"))
    # S5.3f：导线 + 轨合并（干线只发一次），wire_polys 与实际墨迹同口径
    from schematic_labels import merge_runs as _merge_runs
    _declared_runs = _merge_runs(_declared_runs)
    wire_polys = [[M(E(p)) for p in pts]
                  for pts, _net, _owner in _declared_runs]
    # v1.11.0 M2：与 wire_polys 逐条对齐的网络名——"异网平行干道净距 ≥0.5 格"
    # 判据要能区分"同一网络的两段"与"两个不同网络贴着走"。
    wire_nets = [net for _pts, net, _owner in _declared_runs]

    def _on_poly(pt, poly, tol=0.35):
        for a, b in zip(poly, poly[1:]):
            ax, ay = a
            bx, by = b
            dx, dy = bx - ax, by - ay
            seg_len = math.hypot(dx, dy)
            if seg_len < 1e-9:
                dist = math.hypot(pt[0] - ax, pt[1] - ay)
            else:
                t = ((pt[0] - ax) * dx + (pt[1] - ay) * dy) / (seg_len * seg_len)
                t = max(0.0, min(1.0, t))
                dist = math.hypot(pt[0] - (ax + t * dx), pt[1] - (ay + t * dy))
            if dist <= tol:
                return True
        return False

    def _on_wires(pt):
        return any(_on_poly(pt, poly) for poly in wire_polys)

    def _seg_on_wires(seg):
        """整段都压在声明导线上（含中点）才算导轨段。

        v1.14.0 S4：偏移修正后 wire_polys 与块边框**角点精确重合**，
        只看两端会把 IC 的整条边框当成导线排除 → 块本体盒缺失 →
        边框墨迹当导线，VCC/GND 假短接（G25）。中点也命中才排除。
        """
        mid = ((seg["p1"][0] + seg["p2"][0]) / 2.0,
               (seg["p1"][1] + seg["p2"][1]) / 2.0)
        return (_on_wires(seg["p1"]) and _on_wires(seg["p2"])
                and _on_wires(mid))

    body_rects_raw = []
    for dev in drawing.get("devices", []):
        er = dev["body_rect"]
        body_rects_raw.append(rect((er[0] - ox, oy - er[3],
                                    er[2] - ox, oy - er[1])))
    # v1.7.2 T2：2 端器件也用"实测字形盒"替换 body 矩形。body 矩形是引脚
    # 跨距盒（源件高 1 格、宽 1 格），引脚行上的**合法导轨**会从其中穿过
    # （G15 的 VEE：node-4 导轨在 y=引脚行横穿 V 源 body 盒 → 被整段剔除 →
    # 假悬空）。字形盒 = body 盒内"非导线墨迹"（引线 + 符号笔画）的包围盒：
    # 候选排除规则 = 两端都在声明导线上（导轨整体在导线上，两端皆命中；
    # 引线只有引脚端在导线上 → 是候选）。实测盒紧贴符号，导轨在盒外。
    def _wire_touched(p):
        return _on_wires(p)

    def _arc_pts(bx, by, bw, bh, pad=0.5 * K):
        """v1.14.0 S3/I13：符号圆弧（圆/椭圆）的 bbox 点。

        只取 r > 3·scale 的圆——结点黑点 r≈1.6pt 必须排除，否则会把
        器件盒撑到引脚引线上（实测 oracle 把 C1.2/Q1.C 判悬空）。
        """
        xs, ys = [], []
        for c in svg_data.get("circles") or []:
            if c["r"] <= 3.0 * scale:
                continue
            cx, cy = c["c"]
            r = c["r"]
            if (bx - pad <= cx <= bx + bw + pad
                    and by - pad <= cy <= by + bh + pad):
                xs.extend((cx - r, cx + r))
                ys.extend((cy - r, cy + r))
        return xs, ys

    measured_bodies = []
    for idx, dev in enumerate(drawing.get("devices", [])):
        box = body_rects_raw[idx]
        x0, y0, w, h = box

        def _in_box(p):
            return (x0 - 1.0 <= p[0] <= x0 + w + 1.0
                    and y0 - 1.0 <= p[1] <= y0 + h + 1.0)

        cand = []
        for seg in svg_data["segments"]:
            if (_wire_touched(seg["p1"]) and _wire_touched(seg["p2"])):
                continue    # 两端都在声明导线上 = 导轨段，不是字形
            # 两端都必须落在 body 盒内：只擦到盒边的引线（如相邻晶体管的
            # 基极引线擦到电容 body 边界）不许污染本器件的字形盒。
            if _in_box(seg["p1"]) and _in_box(seg["p2"]):
                cand.append(seg)
        _axs, _ays = _arc_pts(x0, y0, w, h)
        if cand or _axs:
            xs = [v for seg in cand for v in (seg["p1"][0], seg["p2"][0])] + _axs
            ys = [v for seg in cand for v in (seg["p1"][1], seg["p2"][1])] + _ays
            mw, mh = max(xs) - min(xs), max(ys) - min(ys)
            # v1.14.0 S2（M6/§4.9）：圆弧类符号（源/表头/电机）在 SVG 里
            # 只有弧、没有直线段，cand 只剩引脚短头 → 实测盒退化成 h=0。
            # 退化盒不许下发（§8.5）：回退到器件**本体矩形**（真实符号体，
            # 厚×长），而不是分配框。
            if mw < 0.05 * K or mh < 0.05 * K:
                measured_bodies.append(box)
            else:
                measured_bodies.append([min(xs), min(ys), mw, mh])
        else:
            measured_bodies.append(box)
    bodies.extend(measured_bodies)
    used = set()
    for p1, p2, _b in td["devices"]:
        for p in (p1, p2):
            best_i, bd = None, 1e9
            for i, entry in enumerate(dev_pin_pts):
                if i in used:
                    continue
                q = E(entry[0])
                d = math.hypot(q[0] - p[0], q[1] - p[1])
                if d < bd:
                    best_i, bd = i, d
            if best_i is not None and bd <= 0.05:
                used.add(best_i)
                q, node, nm, pn = dev_pin_pts[best_i]
                sp = M(E(q))
                pins.append({"name": nm, "pin": pn, "node": str(node),
                             "x": sp[0], "y": sp[1]})
    for blk in drawing.get("blocks", []):
        r = blk["rect"]
        block_rects.append(rect((r[0] - ox, oy - r[3],
                                 r[2] - ox, oy - r[1])))
        block_types.append(blk.get("type"))
        nmap = blk.get("node_map", {})
        for tname, tpos in blk.get("terminals", {}).items():
            sp = M(E(tpos))
            pins.append({"name": str(blk["name"]), "pin": str(tname),
                         "node": str(nmap.get(tname, "")),
                         "x": sp[0], "y": sp[1]})
    # v1.7.2 T2：块器件的真实字形盒 = 块分配区内"非导线墨迹"的包围盒。
    # 分配区（blk["rect"]）只是布局占位，合法走线可从其中穿过（G1 的
    # node-2 走线横穿 Q1 分配区）；oracle 若把分配区当剔除盒会吞掉真导线
    # （假悬空）。器件字形（npn 基极条/集电结斜线、dipchip 外框、运放三角）
    # 不匹配任何声明导线——用它们的包围盒作精确剔除盒，block_rects 不再
    # 下发给 oracle（字段保留为空列表以对齐 mpl 侧车契约）。
    # （wire_polys/_on_wires 已在 2 端器件字形盒测量前定义。）
    glyph_boxes = []
    block_inks = []          # v1.14.0 S2：块的"去引脚本体盒"（SVG [x,y,w,h]）
    body_rects_svg = [(b["rect"] if isinstance(b, dict) else b) for b in bodies]

    def _inside_body(p, pad=1.0):
        for r in body_rects_svg:
            if (r[0] - pad <= p[0] <= r[0] + r[2] + pad
                    and r[1] - pad <= p[1] <= r[1] + r[3] + pad):
                return True
        return False

    for idx, blk in enumerate(drawing.get("blocks", [])):
        box = block_rects[idx] if idx < len(block_rects) else None
        if not box:
            continue
        x0, y0, w, h = box
        # v1.14.0 S3/I13：三端管/运放用 **SymbolSpec 本体矩形**兜底
        # （Q/M 圆 ±0.5 格、运放三角 ±0.5 格），不用"含自身引线"的实测盒。
        # 实测盒会把 C/E 引线算进来（Q1 高 1.63~2.86 格），既撑大 I13 短边
        # 口径，又让 oracle 把引线当符号笔画剔除（G4 节点 5 开路）。
        _bt = blk.get("type")
        _gc = blk.get("glyph_center")
        # v1.14.0 S4：IC（矩形边框块）的本体就是 block_borders 矩形。
        # 实测盒会把块上方/下方的**电源端口符号**一起圈进来（G25 的 VCC
        # 箭头把 IC 盒抬到 y=97.4），随后合法 VCC 引线被判 I2 穿体。
        if _bt == "IC":
            glyph_boxes.append({"owner": str(blk.get("name")),
                                "kind": "glyph", "rect": box})
            block_inks.append(box)
            continue
        # J（JFET）本体不是圆，±0.5 兜底会漏掉栅条（G16 oracle short），
        # 保留其实测盒；I13 的 10 张红本来也不含 G16。
        # J（JFET）本体不是圆，±0.5 兜底会漏掉栅条（G16 oracle short）；
        # 但"实测盒"会把块上方/下方的邻件字形一起圈进来（G16 的 J 盒曾
        # 高达 72.89px，把 C1 的引脚吞进体内 → C1.2 假悬空）。J 用
        # 字形中心 ±0.7（栅条落在盒内，引脚/引线在边界外）。
        if _bt in ("Q", "M", "U", "OPAMP", "J") and _gc:
            _h = 0.7 if _bt == "J" else 0.5
            fr = (_gc[0] - _h, _gc[1] - _h, _gc[0] + _h, _gc[1] + _h)
            _body_box = rect((fr[0] - ox, oy - fr[3], fr[2] - ox, oy - fr[1]))
            glyph_boxes.append({"owner": str(blk.get("name")),
                                "kind": "glyph", "rect": _body_box})
            block_inks.append(_body_box)
            continue
        cand = []
        for seg in svg_data["segments"]:
            if _inside_body(seg["p1"]) or _inside_body(seg["p2"]):
                continue    # 已归属 2 端器件本体（引线/贯穿线），不算块字形
            for p in (seg["p1"], seg["p2"]):
                if (x0 - 1.0 <= p[0] <= x0 + w + 1.0
                        and y0 - 1.0 <= p[1] <= y0 + h + 1.0):
                    if not _seg_on_wires(seg):
                        cand.append(seg)
                    break
        _bxs, _bys = _arc_pts(x0, y0, w, h)
        if cand or _bxs:
            xs = [v for seg in cand for v in (seg["p1"][0], seg["p2"][0])] + _bxs
            ys = [v for seg in cand for v in (seg["p1"][1], seg["p2"][1])] + _bys
            glyph_boxes.append({"owner": str(blk.get("name")),
                                "kind": "glyph",
                                "rect": [min(xs), min(ys),
                                         max(xs) - min(xs), max(ys) - min(ys)]})
            # body_ink：只留字形本体的墨迹（引脚引线在 ±0.5 格外）。
            # 3 端管/运放的本体是 ±0.5 格的圆/三角，引线从 0.5 走到 1.0；
            # 用"中心 ±0.5 格"窗口内的 cand 段求包围盒 → 去引线。
            _gc = blk.get("glyph_center")
            if _gc:
                _c = M(E(_gc))
                _half = 0.5 * K + 1.0
                _body = [s for s in cand
                         if all(abs(v[0] - _c[0]) <= _half
                                and abs(v[1] - _c[1]) <= _half
                                for v in (s["p1"], s["p2"]))]
                _arcs = [c for c in (svg_data.get("circles") or [])
                         if c["r"] > 3.0 * scale
                         and abs(c["c"][0] - _c[0]) <= _half
                         and abs(c["c"][1] - _c[1]) <= _half]
                if _body or _arcs:
                    _xs = [v for s in _body for v in (s["p1"][0], s["p2"][0])] \
                        + [v for c in _arcs for v in (c["c"][0] - c["r"],
                                                      c["c"][0] + c["r"])]
                    _ys = [v for s in _body for v in (s["p1"][1], s["p2"][1])] \
                        + [v for c in _arcs for v in (c["c"][1] - c["r"],
                                                      c["c"][1] + c["r"])]
                    block_inks.append([min(_xs), min(_ys),
                                       max(_xs) - min(_xs),
                                       max(_ys) - min(_ys)])
                else:
                    block_inks.append([_c[0] - 0.5 * K, _c[1] - 0.5 * K,
                                       K, K])
            else:
                block_inks.append(glyph_boxes[-1]["rect"])
    for x, y, kind in td["ground_ocirc"]:
        if kind == "ground":
            gp = M((x, y))
            pins.append({"name": "gnd", "pin": "1",
                         "node": str(drawing.get("ground")),
                         "x": gp[0], "y": gp[1]})
    for port in drawing.get("ports") or []:
        if not port.get("pin") or "node" not in port:
            continue
        pp = M(E(port["pos"]))
        pins.append({"name": str(port["name"]), "pin": "1",
                     "node": str(port["node"]), "x": pp[0], "y": pp[1]})
    # v1.13.0 EDA S1：电源端口也是连接点（riser 末端），进 pins 后
    # 悬空探针不会把 riser 端点当断头，netlist-ink 也能按 net 归位。
    for pp in drawing.get("power_ports") or []:
        if not pp.get("pos") or "net" not in pp:
            continue
        q = M(E(pp["pos"]))
        pins.append({"name": "PWR", "pin": "1", "node": str(pp["net"]),
                     "x": q[0], "y": q[1]})
    # S8（lead ②）：折行同名网标 = 等电位连接点（oracle 按 power 同级豁免）。
    for _nl in drawing.get("net_labels") or []:
        if not _nl.get("pos") or "net" not in _nl:
            continue
        q = M(E(_nl["pos"]))
        pins.append({"name": "NET", "pin": str(_nl.get("text")),
                     "node": str(_nl["net"]), "x": q[0], "y": q[1]})
    # v1.14.0 S5.3b（lead）：每引脚 `pin_ink_gap`（格）= 引脚坐标到最近墨迹
    # 线段的距离。由渲染前的 SVG 几何实测（不是计划坐标互比）——J1.G 的
    # 1.35mm 悬空、锚点 0.05 格量化差都靠它区分（门槛 ≤0.08 格）。
    _ink_segs = svg_data.get("segments") or []

    def _ink_gap(px, py):
        best = float("inf")
        for seg in _ink_segs:
            ax, ay = seg["p1"]
            bx, by = seg["p2"]
            dx, dy = bx - ax, by - ay
            l2 = dx * dx + dy * dy
            if l2 <= 1e-12:
                dist = math.hypot(px - ax, py - ay)
            else:
                t = ((px - ax) * dx + (py - ay) * dy) / l2
                t = max(0.0, min(1.0, t))
                dist = math.hypot(px - (ax + t * dx), py - (ay + t * dy))
            if dist < best:
                best = dist
        return best

    for pin in pins:
        gap = _ink_gap(pin["x"], pin["y"])
        pin["pin_ink_gap"] = round(gap / K, 6) if gap != float("inf") else None
    if not bodies and block_rects:
        # B21-4：块图（L/F 族）没有 2 端器件本体盒，oracle 只有在 bodies
        # 非空时才剔除字形笔画；块框笔画否则会被当独立走线分量。
        bodies = [{"rect": r} for r in block_rects]
    # v1.7.2 T2：实测字形盒并入 bodies（oracle 对 bodies 做"盒内即笔画"
    # 精确剔除）；block_rects（分配区）退出剔除——合法走线可穿过分配区。
    for gb in glyph_boxes:
        bodies.append(gb)
    # v1.14.0 S2：body_ink 与 bodies 逐项对齐（2 端器件本体 + 块本体），
    # 已去引脚引线。band_place 只认这个字段，不许拿含引线的字形盒当障碍。
    body_ink = list(body_rects_raw) + block_inks
    # v1.14.1 S9：电源/地端口字形墨迹盒（lead I33 的唯一依赖）。
    try:
        from schematic_labels import power_port_boxes as _pp_boxes
        _pp_eng = _pp_boxes(drawing)
    except Exception:                       # pragma: no cover - 路径未挂时降级
        _pp_eng = []
    power_ports_svg = []
    for _pp in _pp_eng:
        _q = M(E((_pp["x"], _pp["y"])))
        _r = _pp["rect"]
        _c1 = M(E((_r[0], _r[1])))
        _c2 = M(E((_r[2], _r[3])))
        power_ports_svg.append({"net": _pp["net"], "kind": _pp["kind"],
                                "x": _q[0], "y": _q[1],
                                "rect": [min(_c1[0], _c2[0]),
                                         min(_c1[1], _c2[1]),
                                         abs(_c2[0] - _c1[0]),
                                         abs(_c2[1] - _c1[1])],
                                "backend": "circuitikz"})
    # v1.15.0 B1：bodies 增 port/block/gate 三类（kind 明确，供 I7/I8）。
    _GATE_BODY_KINDS = frozenset((
        "AND", "NAND", "OR", "NOR", "XOR", "XNOR", "NOT", "BUFFER",
        "TRI", "DFF", "COUNTER", "MUX"))
    _BLOCK_BODY_KINDS = frozenset(("BLOCK", "SUM", "IC", "E", "F", "H", "G"))
    _extra_bodies = []
    # v1.15.0 B1：port 条目只登记在 port_glyph_boxes（冻结尺 I2 仍把 bodies
    # 全量当器件本体，直接并入会让 VCC/GND 符号旁的真导线 4 张误红）。
    for _pp in []:
        _extra_bodies.append({"owner": "PWR:%s" % _pp["net"],
                              "kind": "port", "rect": list(_pp["rect"]),
                              "backend": "circuitikz"})
    # v1.7.3 B3：块可见边框仍要留给 label-on-border 判据（MUT-GEOM-b）。
    # 分配区 rect 对 IC/逻辑块就是 TikZ 画出的矩形边线本身，故另存一份
    # block_borders 专供该判据；block_rects 依旧为空，oracle 契约不变。
    # v1.9.0 D1：补 name（门级判据按名对号；oracle 只读已知键，加法安全）。
    block_borders = [{"rect": r, "type": bt, "name": bn}
                     for r, bt, bn in zip(block_rects, block_types,
                                          [str(b.get("name"))
                                           for b in drawing.get("blocks", [])])]
    for _bb in block_borders:
        _bt = str(_bb.get("type") or "").upper()
        if _bt in _GATE_BODY_KINDS:
            _kind = "gate"
        elif _bt in _BLOCK_BODY_KINDS:
            _kind = "block"
        else:
            continue
        _extra_bodies.append({
            "owner": str(_bb.get("name")), "kind": _kind,
            "rect": list(_bb["rect"]), "backend": "circuitikz"})
    block_rects = []
    # F-1..F-4（lead）：块族契约 blocks[{id,rect,aspect,ports,name_rect}]
    blocks_contract = []
    for _bi, blk in enumerate(drawing.get("blocks", [])):
        r = blk["rect"]
        _gb = (glyph_boxes[_bi]["rect"] if _bi < len(glyph_boxes) else None)
        # ① port_lead_gap：从**渲染墨迹**（SVG 段端点）量穿框深度（格）。
        # 用 glyph_rect 当框线（Sum 的框是圆，不是分配框）；≤0.02 为达标。
        _gap = 0.0
        if _gb and str(blk.get("type") or "").upper() != "SUM":
            # 只量"从端口出发、沿法向、正交"的引线穿框深度；时钟三角/反相泡
            # 等引脚记号（斜边/短弧）不参与（lead：量的是引线，不是符号记号）。
            _prt = []
            for _tn, _tp in (blk.get("terminals") or {}).items():
                _pp = M(E(_tp))
                _ddx = _tp[0] - (r[0] + r[2]) / 2.0
                _ddy = _tp[1] - (r[1] + r[3]) / 2.0
                _sd = ((1 if _ddx > 0 else 3) if abs(_ddx) >= abs(_ddy)
                       else (2 if _ddy > 0 else 0))
                _prt.append((_pp, _sd))
            for _seg in svg_data["segments"]:
                for _port, _sd in _prt:
                    _a, _b = _seg["p1"], _seg["p2"]
                    _da = abs(_a[0] - _port[0]) + abs(_a[1] - _port[1])
                    _db = abs(_b[0] - _port[0]) + abs(_b[1] - _port[1])
                    if _da > 1.5 and _db > 1.5:
                        continue
                    _q = _b if _da <= 1.5 else _a
                    _dx, _dy = _q[0] - _port[0], _q[1] - _port[1]
                    _inward = ((_sd == 3 and _dx > 0.05 and abs(_dy) < 0.05)
                               or (_sd == 1 and _dx < -0.05 and abs(_dy) < 0.05)
                               or (_sd == 0 and _dy > 0.05 and abs(_dx) < 0.05)
                               or (_sd == 2 and _dy < -0.05 and abs(_dx) < 0.05))
                    if _inward:
                        _gap = max(_gap, abs(_dx) + abs(_dy))
        ports = []
        for tname, tpos in (blk.get("terminals") or {}).items():
            px, py = M(E(tpos))
            dx = tpos[0] - (r[0] + r[2]) / 2.0
            dy = tpos[1] - (r[1] + r[3]) / 2.0
            side = ((1 if dx > 0 else 3) if abs(dx) >= abs(dy)
                    else (2 if dy > 0 else 0))
            ports.append({"name": str(tname), "side": side,
                          "x": round(px, 3), "y": round(py, 3)})
        _asp = None
        if _gb and _gb[3] > 1e-9:
            _asp = round(_gb[2] / _gb[3], 3)
        _bb = next((b["rect"] for b in block_borders
                    if str(b.get("name")) == str(blk.get("name"))), None)
        blocks_contract.append({
            "id": str(blk.get("name")),
            "rect": _bb or rect((r[0] - ox, oy - r[3], r[2] - ox, oy - r[1])),
            "aspect": _asp,
            "ports": ports,
            "glyph_rect": _gb,
            "port_lead_gap": round(_gap / K, 4),
            "name_rect": None,
        })
    bodies = list(bodies) + _extra_bodies
    port_glyph_boxes = [{"owner": "PWR:%s" % _pp["net"],
                         "rect": list(_pp["rect"])}
                        for _pp in power_ports_svg]
    return {
        "pins": pins, "bodies": bodies, "block_rects": block_rects,
        "block_types": block_types, "block_borders": block_borders,
        "blocks": blocks_contract,
        "body_ink": body_ink,       # v1.14.0 S2：去引脚本体盒，与 bodies 对齐
        "power_ports": power_ports_svg,   # v1.14.1 S9：端口字形盒（I33）
        "port_glyph_boxes": port_glyph_boxes,   # v1.15.0 B2：与 power_ports 同源
        # v1.15.0 A2：端口数期望取 drawing 侧（转换前），不由输出列表反算
        "power_ports_expected": len(drawing.get("power_ports") or []),
        # v1.18：开点/命名端口必须进侧车——否则"悬浮端点"无法区分
        # "设计上的开路端口"与"多余残段"，所有下游尺只能靠猜。
        "opens": [{"node": str(o.get("node")),
                   "x": round(M(E(o["pos"]))[0], 3),
                   "y": round(M(E(o["pos"]))[1], 3),
                   "named": bool(o.get("name"))}
                  for o in (drawing.get("opens") or [])],
        "ports": [{"name": str(p.get("name") or ""),
                   "node": str(p.get("node") or ""),
                   "x": round(M(E(p["pos"]))[0], 3),
                   "y": round(M(E(p["pos"]))[1], 3),
                   "kind": str(p.get("kind") or "")}
                  for p in (drawing.get("ports") or [])],
        # v1.18：折行同名网标也是"线端"，侧车必须给出——卷面门才能把
        # "故意断线续接"与"多余残段"分开（V-CHK 仍单独判是否允许这种断线）。
        "net_labels": [{"net": str(nl.get("net") or ""),
                        "text": str(nl.get("text") or ""),
                        "x": round(M(E(nl["pos"]))[0], 3),
                        "y": round(M(E(nl["pos"]))[1], 3),
                        "src": str(nl.get("src") or "")}
                       for nl in (drawing.get("net_labels") or [])],
        # v1.14.1 S9：长网折行执行凭据（count==0 也要有键，门才能断言"跑没跑"）
        "net_fold": drawing.get("_net_fold") or {"count": 0, "nets": []},
        # v1.15.0 A1：图族判据（digital_gates / digital_seq / None）
        "layout_kind": drawing.get("layout_kind"),
        "bboxes": [],       # 字形包络：tikz 侧不剔除（与 mpl 侧车字段对齐）
        "wire_polys": wire_polys,   # v1.7.4：声明导线+轨（SVG px 折线）
        "wire_nets": wire_nets,     # v1.11.0 M2：与 wire_polys 对齐的网络名
        "scale_x": K, "scale_y": K, "dot_max_r": 2.2 * scale,
        # v1.7.8 A1：暴露 engine→svg 仿射（全数值，JSON 安全；oracle 与
        # 既有消费方只读已知键，不受影响）。engine→tex = (x-ox, oy-y)，
        # tex→svg = (ex + K·x, ey + sign·K·y)。label-on-glyph 判据用它把
        # 引擎侧 body_rect（符号本体，排除引脚）变换到渲染坐标。
        "affine": {"ex": ex, "ey": ey, "sign": sign, "k": K,
                   "ox": ox, "oy": oy},
    }, "res=%.2fpt sign=%+g" % (res, sign)


class SidecarError(Exception):
    """sidecar 标定/写盘失败（调用方大声报错，绝不静默跳过）。"""


def sidecar_path_for(out_png):
    """最终 png 路径 → 同名 sidecar 文件路径（规范化 + 防上行路径段）。"""
    path = os.path.abspath(str(out_png))
    parts = re.split(r"[\\/]+", path)
    if any(seg == os.pardir for seg in parts):
        raise SidecarError("路径不允许包含上行目录段（%r）" % path)
    stem, ext = os.path.splitext(path)
    if ext.lower() != ".png":
        raise SidecarError("out 必须是 png 后缀（收到 %r）" % str(out_png))
    return stem + ".geom.json"


def _label_side(anchor, rect, owner_rect=None):
    """标签所在面 → 0=上 1=右 2=下 3=左（lead S6 labels.side 口径）。"""
    a = str(anchor or "").lower()
    if a.startswith("north") or a.startswith("above") or a.startswith("top"):
        return 0
    if a.startswith("east") or a.startswith("right"):
        return 1
    if a.startswith("south") or a.startswith("below") or a.startswith("bottom"):
        return 2
    if a.startswith("west") or a.startswith("left"):
        return 3
    if owner_rect:
        cx = rect[0] + rect[2] / 2.0
        cy = rect[1] + rect[3] / 2.0
        bx = owner_rect[0] + owner_rect[2] / 2.0
        by = owner_rect[1] + owner_rect[3] / 2.0
        if abs(cx - bx) >= abs(cy - by):
            return 1 if cx >= bx else 3
        return 2 if cy >= by else 0
    return 0


def _pdf_text_spans(pdf_path):
    """PDF → [(rect[x0,y0,w,h], text, center)]（pt，y 向下，与 SVG 同页空间）。"""
    try:
        from tikz_toolchain import _import_pymupdf
        pymupdf = _import_pymupdf()
    except Exception:
        return []
    spans = []
    try:
        doc = pymupdf.open(pdf_path)
        page = doc[0]
        for block in page.get_text("dict").get("blocks", []):
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    x0, y0, x1, y1 = span.get("bbox") or (0, 0, 0, 0)
                    text = str(span.get("text") or "")
                    if not text.strip():
                        continue
                    spans.append(([x0, y0, x1 - x0, y1 - y0], text,
                                  ((x0 + x1) / 2.0, (y0 + y1) / 2.0),
                                  (y1 - y0)))
        doc.close()
    except Exception:
        return []
    return spans


def _norm_text(s):
    """标签/span 文本归一（去 TeX 命令与标点，保留字母数字）用于配对。"""
    import re as _re
    s = str(s or "")
    s = _re.sub(r"\\\\[a-zA-Z]+", "", s)      # \Omega / \mathrm...
    s = _re.sub(r"[^0-9A-Za-z]+", "", s)
    return s.lower()


def _labels_from_pdf(pdf_path, label_plan, affine):
    """按 place_labels 的计划点，在 PDF 里量**渲染后字形框**。

    lead ac66b078 三条硬约束：
      1. 每个 glyph span 只归一个 label（1-NN 分配，不重复聚簇）；
      2. 单行标签 rect 高必须落在同 owner des 框高 0.8–1.4 倍；
      3. 两行（des+val）需要合并时另立 cluster_rect，rect 只给单行。
    """
    spans = _pdf_text_spans(pdf_path)
    if not spans or not label_plan:
        return []
    ex, ey = float(affine["ex"]), float(affine["ey"])
    sign, k = float(affine["sign"]), float(affine["k"])
    ox, oy = float(affine["ox"]), float(affine["oy"])
    pred = []
    for lb in label_plan:
        gx, gy = lb["pos"]
        pred.append((ex + k * (gx - ox), ey + sign * k * (oy - gy)))
    # ---- 1-NN：每个 span 只归一个 label（文本兼容 + 24pt 半径）----
    assigned = [[] for _ in label_plan]
    for sp in spans:
        ns = _norm_text(sp[1])
        best = None
        for i, lb in enumerate(label_plan):
            nl = _norm_text(lb.get("text"))
            if ns and nl and ns not in nl and nl not in ns:
                continue
            d = ((sp[2][0] - pred[i][0]) ** 2
                 + (sp[2][1] - pred[i][1]) ** 2) ** 0.5
            if d > 24.0:
                continue
            if best is None or d < best[0]:
                best = (d, i)
        if best is not None:
            assigned[best[1]].append(sp)
    out = []
    for i, lb in enumerate(label_plan):
        group = assigned[i]
        if not group:
            continue
        # ---- 按 y 分行（上下标/多行拆开）----
        group = sorted(group, key=lambda s: s[2][1])
        lines = []
        for sp in group:
            if lines and abs(sp[2][1] - lines[-1][0]) <= 0.7 * max(
                    sp[3], lines[-1][1]):
                lines[-1][2].append(sp)
                lines[-1][0] = (lines[-1][0] * (len(lines[-1][2]) - 1)
                                + sp[2][1]) / len(lines[-1][2])
                lines[-1][1] = max(lines[-1][1], sp[3])
            else:
                lines.append([sp[2][1], sp[3], [sp]])

        def _union(items):
            x0 = min(s[0][0] for s in items)
            y0 = min(s[0][1] for s in items)
            x1 = max(s[0][0] + s[0][2] for s in items)
            y1 = max(s[0][1] + s[0][3] for s in items)
            return [round(x0, 3), round(y0, 3), round(x1 - x0, 3),
                    round(y1 - y0, 3)]

        # 取离计划点最近的那一行作为单行 rect
        best_line = min(lines, key=lambda ln: abs(
            (ln[2][0][2][1]) - pred[i][1]))
        rect = _union(best_line[2])
        item = {
            "text": str(lb.get("text") or ""),
            "owner": str(lb.get("owner") or ""),
            "kind": str(lb.get("kind") or ""),
            "rect": rect,
            "side": _label_side(lb.get("anchor"), rect),
        }
        if len(lines) > 1:
            item["cluster_rect"] = _union([s for ln in lines for s in ln[2]])
        out.append(item)
    return out


def write_sidecar(out_png, drawing, tex, svg_path, scale,
                  cell_cm=None, page_cm=None, pdf_path=None,
                  label_plan=None):
    """circuitikz 通道落盘 oracle 侧车文件（引脚级比对的输入）。

    out_png：最终 png 路径（sidecar 写到同名 .geom.json）。
    tex：emit_tikz 输出（与编译进 PDF 的 tikzpicture 逐字一致，scalebox
         只是外层包装，不影响 draw 命令解析）。
    svg_path：最终 svg 路径（pymupdf 导出，parse_svg 的坐标空间）。
    scale：compile_tex 返回的 scale（cm 到 pt 总缩放）。
    cell_cm：1 个 engine 格的物理边长（cm）。v1.13.0：sidecar 坐标单位是
         "SVG 单位/格"（scale_x），不是像素/cm；只读探针若不知道 cell_cm，
         会把"格跨度"当 cm 读（G17 的 15.0 格被误报成 15.00cm，实测 PNG
         只有 9.72cm）。下发真实换算因子，判据才量的是页面而不是格数。

    标定失败抛 SidecarError（调用方转 V2Error 大声失败）。
    """
    if "schematic_oracle" not in sys.modules:
        # schematic_oracle 在 tools/（本模块同级）——正常入口都已挂好 path
        try:
            import schematic_oracle  # noqa: F401
        except ImportError:
            here = os.path.dirname(os.path.abspath(__file__))
            if here not in sys.path:
                sys.path.insert(0, here)
    import schematic_oracle as oracle

    geom_path = sidecar_path_for(out_png)
    td = parse_tex(tex)
    svg_data = oracle.parse_svg(svg_path)
    sidecar, note = build_sidecar(drawing, td, svg_data, scale)
    if sidecar is None:
        raise SidecarError(
            "geometry sidecar 标定失败（%s）——oracle 无法做引脚级比对，"
            "渲染判失败" % note)
    sidecar["calib"] = note
    sidecar["backend"] = "circuitikz"
    if cell_cm is not None:
        sidecar["cell_cm"] = round(float(cell_cm), 6)
    if page_cm is not None:
        sidecar["page_cm"] = {k: round(float(v), 4) for k, v in page_cm.items()}
    # S6 第一优先（lead）：文字墨迹框表 —— 从渲染后的 PDF 字形量，不用计划坐标。
    if pdf_path and label_plan:
        sidecar["labels"] = _labels_from_pdf(
            pdf_path, label_plan, sidecar.get("affine") or {})
    # 块族契约：name_rect 取块内名（kind=name；Sum 取 Σ 的 sum 框）
    _nr = {str(lb.get("owner")): lb["rect"]
           for lb in sidecar.get("labels") or [] if lb.get("kind") == "name"}
    for lb in sidecar.get("labels") or []:
        if lb.get("kind") == "sum":
            _nr.setdefault(str(lb.get("owner")), lb["rect"])
    for _b in sidecar.get("blocks") or []:
        _b["name_rect"] = _nr.get(str(_b.get("id")))
    # v1.15.0 A3/R2：在 name_rect 计算之后，才把 labels.kind 归一为五类
    _kind_map = {"port": "name", "sum": "glyph"}
    for _lb in sidecar.get("labels") or []:
        _lb["kind"] = _kind_map.get(str(_lb.get("kind")), _lb.get("kind"))
    # lead ac66b078：真墨迹外接框（含文字/本体/引脚/导线），供页边判据统一口径。
    _pts = []
    for p in sidecar.get("pins") or []:
        _pts.append((float(p["x"]), float(p["y"])))
    for b in sidecar.get("body_ink") or []:
        if isinstance(b, (list, tuple)) and len(b) >= 4:
            _pts.extend([(b[0], b[1]), (b[0] + b[2], b[1] + b[3])])
        elif isinstance(b, dict) and b.get("rect"):
            r = b["rect"]
            _pts.extend([(r[0], r[1]), (r[0] + r[2], r[1] + r[3])])
    for b in sidecar.get("block_borders") or []:
        r = b.get("rect") if isinstance(b, dict) else None
        if r:
            _pts.extend([(r[0], r[1]), (r[0] + r[2], r[1] + r[3])])
    for lb in sidecar.get("labels") or []:
        r = lb["rect"]
        _pts.extend([(r[0], r[1]), (r[0] + r[2], r[1] + r[3])])
    for poly in sidecar.get("wire_polys") or []:
        for p in poly:
            _pts.append((float(p[0]), float(p[1])))
    if _pts:
        _x0 = min(p[0] for p in _pts)
        _y0 = min(p[1] for p in _pts)
        _x1 = max(p[0] for p in _pts)
        _y1 = max(p[1] for p in _pts)
        # 单位诚实：sidecar 统一坐标是 **pt**（旧名 ink_bbox_px 误导）。
        sidecar["ink_bbox_pt"] = [round(_x0, 3), round(_y0, 3),
                                  round(_x1 - _x0, 3), round(_y1 - _y0, 3)]
        _ibpx = None
        try:
            from PIL import Image as _Image
            _w_px, _h_px = _Image.open(out_png).size
            if page_cm and page_cm.get("w"):
                _pw_pt = float(page_cm["w"]) / 2.54 * 72.0
                _ph_pt = float(page_cm["h"]) / 2.54 * 72.0
                _sx = _w_px / max(_pw_pt, 1e-9)
                _sy = _h_px / max(_ph_pt, 1e-9)
                _ibpx = [round(_x0 * _sx, 2), round(_y0 * _sy, 2),
                         round((_x1 - _x0) * _sx, 2),
                         round((_y1 - _y0) * _sy, 2)]
        except Exception:
            _ibpx = None
        sidecar["ink_bbox_px"] = _ibpx
    with open(geom_path, "w", encoding="utf-8") as handle:
        json.dump(sidecar, handle, ensure_ascii=False, indent=2)
    return geom_path
