# -*- coding: utf-8 -*-
"""v1.11.0 S2b：数电皮肤四条硬判据（任务书 §8.2）。

1. `stroke-width-uniform`：整图只有一个线宽（门体/引线/导线同一值，
   0.9pt）；变异 MUT-A1 把门体改成 2.4pt → 红。
2. `lead-anchor-on-outline`：每个输入引脚必须落在**本皮肤已画出的轮廓**
   上（距离 ≤0.005 格）；AND 落平直后沿、OR/XOR 落后弧，互不借用。
   变异 MUT-A2 换成矩形门的锚点（x=槽左边）→ 红。
3. `xor-lead-on-rear-arc`：XOR/XNOR 的输入引线必须止于最外侧弧
   （paths[1]），不许插在双弧之间（paths[0] 在 +3u）；变异 MUT-A3
   改成落后弧（内弧）→ 红。
4. `gate-pitch-fixed`：同列行距 = 2.0 + Δ(terminal-first 补偿)，补偿只认
   drawing 里 `row_shift` 的记录值（容差 0.005 格）——未登记的行移/拉伸
   照红；相邻层列距 ≤4.4 格；变异 MUT-A4 把某门横移 2 格 → 红。

另检 `gate-style-uniform`：一张图只许一套皮肤（ANSI 图不得出现 IEC
矩形门运算符；IEC 图必须出现）。

用法：python test/cases/ansi_skin_cases.py
"""

import os
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(os.path.dirname(HERE))
for _p in (os.path.join(PLUGIN, "scripts"), os.path.join(PLUGIN, "tools"), HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import gate_skins      # noqa: E402

CHECKS = 0
FAILURES = []
FIGURES = ("HA", "FA", "VOTER", "NAND_HA")
SKINS = ("ansi", "iec")
ANCHOR_TOL = 0.005     # 格
ROW_PITCH = 2.0
ROW_PITCH_TOL = 0.005   # 只允许 row_shift 记录值解释的差异
COL_STEP_MAX = 4.4


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-62s %s" % ("PASS" if ok else "FAIL", name, str(note)[:120]))


def _seg_dist(pt, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    L2 = dx * dx + dy * dy
    if L2 < 1e-12:
        return ((pt[0] - a[0]) ** 2 + (pt[1] - a[1]) ** 2) ** 0.5
    t = max(0.0, min(1.0, ((pt[0] - a[0]) * dx + (pt[1] - a[1]) * dy) / L2))
    return ((pt[0] - (a[0] + t * dx)) ** 2
            + (pt[1] - (a[1] + t * dy)) ** 2) ** 0.5


def path_dist(pt, paths):
    return min(_seg_dist(pt, a, b) for pts in paths
               for a, b in zip(pts, pts[1:]))


def plan(fig_name, style):
    import digital_gate_cases as dc
    import schematic_v2 as v2
    import schematic_grid as grid
    spec = dict(dc.FIGURES[fig_name], gate_style=style)
    drawing = grid.embed(v2.parse_netlist(spec), spec, pitch=2.0)
    return spec, drawing


def emit(spec, drawing):
    import tikz_emit
    return tikz_emit.emit_tikz(drawing, spec)


def tex_strokes(tex):
    """(picture 默认线宽, 门体显式线宽集合)。"""
    m = re.search(r"\\begin\{circuitikz\}\[[^\]]*line width=([\d.]+)pt",
                  tex)
    default = float(m.group(1)) if m else None
    explicit = {float(v) for v in re.findall(r"line width=([\d.]+)pt", tex)}
    return default, explicit


def gate_paths(style, gtype):
    return gate_skins.geometry(style, gtype)["paths"]


def input_anchor_errors(style):
    """每个两输入门的引脚是否落在本皮肤轮廓上。"""
    bad = []
    for gtype in ("AND", "NAND", "OR", "NOR", "XOR", "XNOR"):
        geo = gate_skins.geometry(style, gtype)
        for pname in ("in1", "in2"):
            pt = geo["pins"][pname]
            d = path_dist(pt, geo["paths"])
            if d > ANCHOR_TOL:
                bad.append((gtype, pname, round(d, 4)))
    return bad


def xor_rear_arc_errors(style):
    """XOR/XNOR 输入引脚必须在外弧上，且离内弧有明显距离。"""
    bad = []
    for gtype in ("XOR", "XNOR"):
        geo = gate_skins.geometry(style, gtype)
        outer, inner = geo["paths"][1], geo["paths"][0]
        for pname in ("in1", "in2"):
            pt = geo["pins"][pname]
            d_out = path_dist(pt, [outer])
            d_in = path_dist(pt, [inner])
            if d_out > ANCHOR_TOL or d_in < 0.02:
                bad.append((gtype, pname, round(d_out, 4), round(d_in, 4)))
    return bad


def pitch_errors(drawing):
    """同列行距 = 2.0 + Δrow_shift（容差 0.005）；相邻列左边界差 ≤ COL_STEP_MAX。"""
    lv = {}
    for b in drawing.get("blocks", []):
        k = b.get("col", b.get("level"))
        lv.setdefault(k, []).append(
            ((b["rect"][1] + b["rect"][3]) / 2.0,
             float(b.get("row_shift") or 0.0), b["rect"]))
    bad = []
    for level, items in sorted(lv.items()):
        items = sorted(items, key=lambda t: t[0])
        for (ya, sa, _ra), (yb, sb, _rb) in zip(items, items[1:]):
            gap = yb - ya
            want = ROW_PITCH + (sb - sa)
            if abs(gap - want) > ROW_PITCH_TOL:
                bad.append(("row", level, round(gap, 3), round(want, 3)))
        xs = sorted({round(t[2][0], 6) for t in items})
        if len(xs) > 1:
            bad.append(("col-in-level", level, xs))
    nums = sorted(lv)
    for l0, l1 in zip(nums, nums[1:]):
        x0 = min(t[2][0] for t in lv[l0])
        x1 = min(t[2][0] for t in lv[l1])
        if not (0.4 <= (x1 - x0) <= COL_STEP_MAX):
            bad.append(("col-step", l0, round(x1 - x0, 3)))
    return bad


def style_uniform_errors(tex, style):
    """ANSI 图不得出现 IEC 矩形门运算符节点；IEC 图必须出现。"""
    has_iec_op = ("node[rectangle, draw" in tex
                  and ("$\\geq 1$" in tex or "\\&" in tex))
    if style == "ansi":
        return [] if not has_iec_op else [("ansi 图里出现 IEC 矩形门", 1)]
    return [] if has_iec_op else [("iec 图里没有矩形门运算符", 1)]


def main():
    import tikz_emit

    print("== 8 张（4 图 × 2 皮肤）：线宽/锚点/弧/间距/皮肤统一 ==")
    for style in SKINS:
        for fig_name in FIGURES:
            spec, drawing = plan(fig_name, style)
            tex = emit(spec, drawing)
            tag = "%s/%s" % (fig_name, style)

            default, explicit = tex_strokes(tex)
            ok = (default is not None and explicit
                  and max(abs(v - default) for v in explicit) < 1e-6)
            check("%s stroke-width-uniform" % tag, ok,
                  "default=%s explicit=%s" % (default, sorted(explicit)))

            if style == "ansi":
                bad = input_anchor_errors(style)
                check("%s lead-anchor-on-outline" % tag, not bad,
                      "; ".join("%s.%s d=%.3f" % b for b in bad[:3]) or "0")
                bad = xor_rear_arc_errors(style)
                check("%s xor-lead-on-rear-arc" % tag, not bad,
                      "; ".join("%s.%s out=%.3f in=%.3f" % b
                                for b in bad[:3]) or "0")
            bad = pitch_errors(drawing)
            check("%s gate-pitch-fixed" % tag, not bad,
                  "; ".join(str(b) for b in bad[:3]) or "0")
            bad = style_uniform_errors(tex, style)
            check("%s gate-style-uniform" % tag, not bad,
                  "; ".join(str(b) for b in bad[:2]) or "0")

    print("== MUT-A1：门体线宽单独改 2.4pt → stroke-width-uniform 必红 ==")
    spec, drawing = plan("HA", "ansi")
    old = tikz_emit.GATE_BODY_STROKE_PT
    try:
        tikz_emit.GATE_BODY_STROKE_PT = 2.4
        tex = emit(spec, drawing)
    finally:
        tikz_emit.GATE_BODY_STROKE_PT = old
    default, explicit = tex_strokes(tex)
    check("MUT-A1 被 stroke-width-uniform 抓住",
          default is not None and any(abs(v - default) > 1e-6
                                      for v in explicit),
          "default=%s explicit=%s" % (default, sorted(explicit)))

    print("== MUT-A2：OR/XOR 借用矩形锚点 → lead-anchor-on-outline 必红 ==")
    orig_geo = gate_skins.geometry

    def _rect_anchor(style, gtype):
        geo = orig_geo(style, gtype)
        if style == "ansi" and gtype in ("OR", "NOR", "XOR", "XNOR"):
            for k in ("in1", "in2"):
                if k in geo["pins"]:
                    geo["pins"][k] = (0.0, geo["pins"][k][1])
        return geo

    gate_skins.geometry = _rect_anchor
    try:
        bad = input_anchor_errors("ansi")
    finally:
        gate_skins.geometry = orig_geo
    check("MUT-A2 被 lead-anchor-on-outline 抓住", bool(bad),
          "; ".join("%s.%s d=%.3f" % b for b in bad[:2]) or "未抓住")

    print("== MUT-A3：XOR 输入改插双弧之间 → xor-lead-on-rear-arc 必红 ==")

    def _inner_anchor(style, gtype):
        geo = orig_geo(style, gtype)
        if style == "ansi" and gtype in ("XOR", "XNOR"):
            inner = geo["paths"][0]
            for k in ("in1", "in2"):
                pt = geo["pins"].get(k)
                if pt is None:
                    continue
                xs = [gate_skins._x_on_path(inner, pt[1])]
                if xs[0] is not None:
                    geo["pins"][k] = (xs[0], pt[1])
        return geo

    gate_skins.geometry = _inner_anchor
    try:
        bad = xor_rear_arc_errors("ansi")
    finally:
        gate_skins.geometry = orig_geo
    check("MUT-A3 被 xor-lead-on-rear-arc 抓住", bool(bad),
          "; ".join("%s.%s out=%.3f in=%.3f" % b for b in bad[:2]) or "未抓住")

    print("== MUT-A4：某门横移 2 格（拉伸间距）→ gate-pitch-fixed 必红 ==")
    _spec, drawing = plan("FA", "ansi")
    for b in drawing.get("blocks", []):
        if b.get("col", b.get("level")) == 2:
            r = b["rect"]
            b["rect"] = (r[0] + 2.0, r[1], r[2] + 2.0, r[3])
            break
    bad = pitch_errors(drawing)
    check("MUT-A4 被 gate-pitch-fixed 抓住", bool(bad),
          "; ".join(str(b) for b in bad[:2]) or "未抓住")

    # ---- MUT-G21：未登记的 0.05 格行移 → 行距判据必红 ----
    _spec, drawing = plan("HA", "ansi")
    by_col = {}
    for b in drawing.get("blocks", []):
        by_col.setdefault(b.get("col", b.get("level")), []).append(b)
    moved = False
    for _col, bs in by_col.items():
        if len(bs) >= 2:
            r = bs[-1]["rect"]
            bs[-1]["rect"] = (r[0], r[1] + 0.05, r[2], r[3] + 0.05)
            moved = True
            break
    bad = pitch_errors(drawing)
    check("MUT-G21 未登记行移 0.05 格 → 红", moved and bool(bad),
          "; ".join(str(b) for b in bad[:2]) or "未抓住")

    print("\n%d checks, %d failures" % (CHECKS, len(FAILURES)))
    if FAILURES:
        for f in FAILURES:
            print("  FAIL: %s" % f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
