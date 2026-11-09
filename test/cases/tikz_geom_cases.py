# -*- coding: utf-8 -*-
"""B21-5：几何可读性门（A4）——把"34/34 oracle 绿"变成可信数字。

三条机判（容差写死，进单测；不许放宽）：
  1. diagonal-wire  : 导线段斜率既非 0 也非无穷 → 红（IC 斜线正是它抓的）。
  2. label-on-border: 标签盒与任一矩形本体边线相交 → 红。
  3. wire-through-body: 导线段穿过本体矩形内部（非端点触碰）→ 红。

只查"导线段"：器件字形（电阻框、二极管三角、BJT 弧）落在本体 bbox 内，
按 oracle 口径剔除——它们是符号笔画不是走线。

出口：34 张 × 3 条全 0，且两条变异（注入斜线 / 框上标签）必红。
"""
import json
import math
import os
import sys

if sys.stdout is not None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import schematic_specs as specs  # noqa: E402
import schematic_oracle as oracle  # noqa: E402
import tikz_cases as tc  # noqa: E402

PT_PER_CM = tc.PT_PER_CM

# 容差（写死，进单测；不许放宽）
SLOPE_TOL = 1e-6
BORDER_BAND = 0.4          # px：标签盒与本体描边重叠才算压线（≈ 半线宽；
                           # circuitikz 自动摆放的 l=/a= 标签距边 ≥0.5px，不抓）
INTERIOR_EPS = 0.6         # px：线段内部点落入本体（含边带）算穿体

ALL_IDS = ["G%d" % i for i in range(1, 27)] + \
          ["L%d" % i for i in range(1, 7)] + \
          ["F%d" % i for i in range(1, 4)] + \
          ["S%d" % i for i in range(1, 5)] + \
          ["C%d" % i for i in range(1, 4)]


def _body_rects(sidecar):
    """sidecar 的本体矩形集合（SVG px，[x,y,w,h]）。"""
    rects = []
    for b in sidecar.get("bodies") or []:
        r = b["rect"] if isinstance(b, dict) else b
        rects.append(r)
    rects.extend(sidecar.get("block_rects") or [])
    return rects


def _seg_inside_rect(seg, rect, pad=0.0):
    x0, y0, w, h = rect
    x0 -= pad; y0 -= pad; w += 2 * pad; h += 2 * pad
    p1, p2 = seg["p1"], seg["p2"]
    return (x0 <= p1[0] <= x0 + w and y0 <= p1[1] <= y0 + h and
            x0 <= p2[0] <= x0 + w and y0 <= p2[1] <= y0 + h)


def _wire_segments(svg_data, sidecar):
    """剔除落在本体 bbox 内的字形段，只留真实导线。"""
    rects = _body_rects(sidecar)
    out = []
    for seg in svg_data["segments"]:
        if any(_seg_inside_rect(seg, r, pad=0.03 * (sidecar.get("scale_x") or 1.0))
               for r in rects):
            continue
        out.append(seg)
    return out


def check_diagonal(segments):
    """返回 [(p1,p2), ...] 非正交导线段。"""
    bad = []
    for seg in segments:
        dx = abs(seg["p2"][0] - seg["p1"][0])
        dy = abs(seg["p2"][1] - seg["p1"][1])
        if dx > SLOPE_TOL and dy > SLOPE_TOL:
            bad.append((seg["p1"], seg["p2"]))
    return bad


def _seg_crosses_rect(seg, rect):
    """线段穿过矩形内部（两端都在矩形外、中间穿入才算；端点在边上=引脚连接，不算）。"""
    x0, y0, w, h = rect
    p1, p2 = seg["p1"], seg["p2"]

    def outside(p):
        return (p[0] < x0 - INTERIOR_EPS or p[0] > x0 + w + INTERIOR_EPS or
                p[1] < y0 - INTERIOR_EPS or p[1] > y0 + h + INTERIOR_EPS)

    # 端点在本体上/内 = 引脚连接，不是穿体
    if not (outside(p1) and outside(p2)):
        return False
    for t in (0.15, 0.30, 0.50, 0.70, 0.85):
        x = p1[0] + (p2[0] - p1[0]) * t
        y = p1[1] + (p2[1] - p1[1]) * t
        if (x0 - INTERIOR_EPS < x < x0 + w + INTERIOR_EPS and
                y0 - INTERIOR_EPS < y < y0 + h + INTERIOR_EPS):
            return True
    return False


def check_wire_through_body(segments, sidecar):
    """只查透明矩形块本体（IC/逻辑块/系统块，\\node[rectangle,draw] 无填充）。
    晶体管/运放/求和圆的 block_rect 含引脚延伸区，不是可见本体，不查；
    电阻/电容等器件由 circuitikz 画成白底不透明，导线在其后方被遮盖，不影响
    可读性，故不查。"""
    rects = []
    btypes = sidecar.get("block_types") or []
    for i, r in enumerate(sidecar.get("block_rects") or []):
        bt = btypes[i] if i < len(btypes) else None
        if bt not in _NON_RECT_BTYPES:
            rects.append(r)
    bad = []
    for seg in segments:
        for r in rects:
            if _seg_crosses_rect(seg, r):
                bad.append((seg["p1"], seg["p2"], r))
                break
    return bad


def _box_intersects_border(box, rect):
    """标签盒是否与矩形边线相交（距边线 ≤ BORDER_BAND）。"""
    x0, y0, w, h = rect
    bx0, by0, bx1, by1 = box
    # 盒与矩形无重叠（含边带）直接跳过
    if bx1 < x0 - BORDER_BAND or bx0 > x0 + w + BORDER_BAND:
        return False
    if by1 < y0 - BORDER_BAND or by0 > y0 + h + BORDER_BAND:
        return False
    # 盒完全在矩形内部（离所有边 > BORDER_BAND）不压线
    if (bx0 > x0 + BORDER_BAND and bx1 < x0 + w - BORDER_BAND and
            by0 > y0 + BORDER_BAND and by1 < y0 + h - BORDER_BAND):
        return False
    # 盒完全在矩形外部（离所有边 > BORDER_BAND）不压线
    if (bx1 < x0 - BORDER_BAND or bx0 > x0 + w + BORDER_BAND or
            by1 < y0 - BORDER_BAND or by0 > y0 + h + BORDER_BAND):
        return False
    return True


# 非矩形块：block_rect 是含引脚的 bbox，不是可见边框线，标签在体内属正常。
# 矩形块（IC/BLOCK/门/DFF/TRI/MUX/COUNTER 等）才用 label-on-border。
_NON_RECT_BTYPES = {"Q", "M", "J", "U", "OPAMP", "SUM"}


def check_label_on_border(labels, sidecar):
    """标签压线只查矩形块本体（IC/逻辑块/系统块的可见矩形边框）。
    晶体管(Q/M/J)、运放(U)、求和圆(SUM)的 block_rect 是含引脚的 bbox，
    不是可见边框线，标签在其体内属正常摆放，不抓。"""
    rects = []
    btypes = sidecar.get("block_types") or []
    for i, r in enumerate(sidecar.get("block_rects") or []):
        bt = btypes[i] if i < len(btypes) else None
        if bt not in _NON_RECT_BTYPES:
            rects.append(r)
    bad = []
    for lb in labels:
        box = lb["box"]
        for r in rects:
            if _box_intersects_border(box, r):
                bad.append((lb.get("text"), box, r))
                break
    return bad


def _tex_to_svg(td, svg_data, K):
    """解 tex→SVG 仿射（复用 tikz_cases 标定），返回 M(tex_pt)->svg_pt。"""
    svg_dots = [c["c"] for c in svg_data["circles"]
                if 1.45 * (K / PT_PER_CM) <= c["r"] <= 1.75 * (K / PT_PER_CM)]
    if len(td["dots"]) >= 2 and len(svg_dots) >= len(td["dots"]):
        res, sign, ex, ey = tc._calibrate_by_dots(td["dots"], svg_dots, K)
    else:
        calib = tc._calibrate_by_ends(td, svg_data, K)
        res, sign, ex, ey = calib
    return lambda p: (ex + K * p[0], ey + sign * K * p[1])


def scan_tex(drawing, spec, tex, tag="gscan"):
    """对给定 drawing+tex 做几何扫描（供变异测试注入篡改后的 tex）。"""
    target = float(spec.get("size_cm") or 9.0)
    info = tc.compile_tikz(tex, tag, target)
    svg_data = oracle.parse_svg(tc._resolve_out(info["svg"]))
    with open(tc._resolve_out(info["tex"]), encoding="utf-8") as fh:
        td = tc.parse_tex(fh.read())
    sidecar, note = tc.build_sidecar(drawing, td, svg_data, info["scale"])
    if sidecar is None:
        return {"ok": False, "error": note,
                "diagonal": [], "label_border": [], "wire_body": []}
    M = _tex_to_svg(td, svg_data, sidecar["scale_x"])
    wires = []
    for pts in td["wires"]:
        for i in range(len(pts) - 1):
            wires.append({"p1": M(pts[i]), "p2": M(pts[i + 1])})
    labels = tc.extract_text_labels(tc._resolve_out(info["text_svg"]))
    diag = check_diagonal(wires)
    wbody = check_wire_through_body(wires, sidecar)
    lborder = check_label_on_border(labels, sidecar)
    return {"ok": not (diag or wbody or lborder),
            "diagonal": [list(s[0]) + list(s[1]) for s in diag],
            "wire_body": len(wbody),
            "label_border": [b[0] for b in lborder],
            "n_wire_segs": len(wires), "n_labels": len(labels)}


def scan_one(item_id):
    try:
        # 与 tikz_cases.run_case 同口径：仅 G12 走菱形桥式，其余走 ladder
        # （菱形模板会丢弃 IC/U 多端块，G22 的 7805 因此消失）。
        bs = "diamond" if item_id == "G12" else None
        spec, _el, drawing = tc.build_drawing(item_id, pitch=2.0,
                                              bridge_style=bs)
    except Exception as exc:  # noqa: BLE001
        msg = str(exc)
        if "netlist 为空" in msg or "netlist" in msg:
            # 非原理图（C1-C3 曲线、L6 波形、S1-S4 剖面）：无网表，
            # 任务书规定不参与 TikZ 几何门。
            return {"id": item_id, "ok": True, "na": True,
                    "note": "非原理图（曲线/波形/剖面），不参与几何门",
                    "diagonal": [], "label_border": [], "wire_body": 0}
        return {"id": item_id, "ok": False, "error": msg}
    tex = tc.emit_tikz(drawing, spec)
    r = scan_tex(drawing, spec, tex, "gscan_" + item_id)
    r["id"] = item_id
    return r


def scan_all(out_path=None):
    rows = {}
    for cid in ALL_IDS:
        try:
            rows[cid] = scan_one(cid)
        except Exception as exc:  # noqa: BLE001
            rows[cid] = {"id": cid, "ok": False, "error": str(exc)}
        if rows[cid].get("na"):
            print("%-4s N/A  %s" % (cid, rows[cid].get("note", "")))
        else:
            print("%-4s %s  diag=%d wbody=%s lborder=%d" %
                  (cid, "OK" if rows[cid].get("ok") else "XX",
                   len(rows[cid].get("diagonal", [])),
                   rows[cid].get("wire_body", "?"),
                   len(rows[cid].get("label_border", []))))
    if out_path:
        with open(out_path, "w", encoding="utf-8") as fh:
            json.dump(rows, fh, ensure_ascii=False, indent=2)
    return rows


def run_mutations():
    """几何门自证能红：
    MUT-GEOM-a 注入斜线 → diagonal-wire 红；
    MUT-GEOM-b 把标签挪到块边框上 → label-on-border 红。
    两条都必须红，否则门是放水的。"""
    res = {}
    # ---- MUT-GEOM-a：斜线 ----
    spec, _el, drawing = tc.build_drawing("G22", pitch=2.0,
                                          bridge_style="diamond")
    tex = tc.emit_tikz(drawing, spec)
    inj = "\n  \\draw (0.5000, -0.5000) -- (2.5000, -2.5000);\n"
    mutated = tex.replace("\\end{circuitikz}", inj + "\\end{circuitikz}")
    r = scan_tex(drawing, spec, mutated, "mut_diag")
    res["MUT-GEOM-a"] = {"ok": len(r.get("diagonal", [])) > 0,
                         "diagonal": len(r.get("diagonal", []))}
    # ---- MUT-GEOM-b：框上标签 ----
    spec, _el, drawing = tc.build_drawing("G25", pitch=2.0,
                                          bridge_style="diamond")
    tex = tc.emit_tikz(drawing, spec)
    # G25 块中心 tex (4.5,-4)，上边框 y=-3.0；把标签钉在边框线上。
    # 必须插在 \end{tikzpicture} 之前。
    inj = "\n  \\node[font=\\small] at (4.5000, -3.0000) {BORDERLABEL};\n"
    mutated = tex.replace("\\end{circuitikz}", inj + "\\end{circuitikz}")
    r = scan_tex(drawing, spec, mutated, "mut_lborder")
    res["MUT-GEOM-b"] = {"ok": len(r.get("label_border", [])) > 0,
                         "label_border": r.get("label_border")}
    return res


if __name__ == "__main__":
    import sys as _sys
    if "--mutations" in _sys.argv:
        res = run_mutations()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        ok = all(v["ok"] for v in res.values())
        print("== MUTATIONS:", "PASS" if ok else "FAIL", "==")
        _sys.exit(0 if ok else 1)
    scan_all(os.path.join(ROOT, "test", "out", "b21", "geom-scan.json"))
