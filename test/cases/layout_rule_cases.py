# -*- coding: utf-8 -*-
"""v1.11.0 M2：车道制判据 `wire-parallel-foreign`（异网平行干道 ≥0.5 格）。

口径（任务书 §2 M2）：走廊/层间隙里两条**不同网络**的平行线段，净距
< 0.5 格即 **blocker**——旧实现的走廊槽位是 0.06/0.12/…/0.48 格
（0.84mm），比结点半径（0.078 格）还小，两条网在视觉上糊成一根。

数据源：渲染产物的 sidecar（`<out>.geom.json`）：
  * `wire_polys` = 最终 SVG 空间的声明导线折线（含轨/地挂线，与渲染同源）；
  * `wire_nets`  = v1.11.0 新增，与 wire_polys 逐条对齐的网络名；
  * `affine.k`   = pt/格（间距按 k 折算成格）。
判据只吃**渲染后**几何（不是计划坐标），变异注入也走产品渲染路径。

变异 MUT-G10：把某条干道移回 0.06 格（把该网络所有走线整体平移），
判据必须红且点名两个网络。

用法：python test/cases/layout_rule_cases.py
"""

import math
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(os.path.dirname(HERE))
for _p in (os.path.join(PLUGIN, "scripts"), os.path.join(PLUGIN, "tools"), HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

LANE_PITCH = 0.5

CHECKS = 0
FAILURES = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-60s %s" % ("PASS" if ok else "FAIL", name, str(note)[:120]))


def wire_parallel_foreign(sidecar, pitch=LANE_PITCH):
    """返回异网平行线段净距 < pitch 的 [(netA, netB, gap_grid)]（去重）。"""
    k = float((sidecar.get("affine") or {}).get("k") or 0.0)
    if k <= 0:
        return []
    polys = sidecar.get("wire_polys") or []
    nets = sidecar.get("wire_nets") or []
    segs = []
    for idx, poly in enumerate(polys):
        net = str(nets[idx]) if idx < len(nets) else ""
        for a, b in zip(poly, poly[1:]):
            # "干道"限定：本布局器的走廊/层间隙干线是**竖直**车道（≥1.0 格）。
            # 水平段是行内引线：同一门的 in1/in2 引脚按符号几何天然相距
            # 0.32 格，两条输入必须并排进门——那不是"两条网糊成一根"，
            # 不能算车道违规（否则任何门级图都必然红）。
            length = math.hypot(b[0] - a[0], b[1] - a[1]) / k
            if abs(a[0] - b[0]) >= 1e-6 or length < 1.0:
                continue
            segs.append((a, b, net))
    hits = []
    seen = set()
    for i in range(len(segs)):
        a1, b1, n1 = segs[i]
        for j in range(i + 1, len(segs)):
            a2, b2, n2 = segs[j]
            if not n1 or not n2 or n1 == n2:
                continue
            gap = None
            if abs(a1[1] - b1[1]) < 1e-6 and abs(a2[1] - b2[1]) < 1e-6:
                overlap = min(max(a1[0], b1[0]), max(a2[0], b2[0])) - \
                    max(min(a1[0], b1[0]), min(a2[0], b2[0]))
                gap = abs(a1[1] - a2[1]) / k
            elif abs(a1[0] - b1[0]) < 1e-6 and abs(a2[0] - b2[0]) < 1e-6:
                overlap = min(max(a1[1], b1[1]), max(a2[1], b2[1])) - \
                    max(min(a1[1], b1[1]), min(a2[1], b2[1]))
                gap = abs(a1[0] - a2[0]) / k
            if gap is None or overlap <= 1e-6:
                continue
            if gap < pitch - 1e-9:
                key = (n1, n2) if n1 < n2 else (n2, n1)
                if key not in seen:
                    seen.add(key)
                    hits.append((n1, n2, round(gap, 3)))
    return hits


def _shift_net(drawing, net, delta):
    """把某网络的所有走线点整体平移 delta（保持正交）。"""
    for pts, wnet, _owner in drawing.get("wires") or []:
        if str(wnet) != net:
            continue
        for i, p in enumerate(pts):
            if isinstance(p, (list, tuple)) and len(p) >= 2:
                pts[i] = (p[0] + delta, p[1])


def _inject_nearest_lane(drawing, target_gap=0.06):
    """找一对异网平行竖干（净距 ≥0.5），把后者整体平移到 target_gap。

    返回 (netA, netB, 旧净距) 或 None。
    """
    segs = []
    for pts, net, _owner in drawing.get("wires") or []:
        for a, b in zip(pts, pts[1:]):
            if abs(a[0] - b[0]) < 1e-9 and abs(a[1] - b[1]) > 1e-9:
                segs.append((str(net), float(a[0]),
                             min(a[1], b[1]), max(a[1], b[1])))
    best = None
    for i in range(len(segs)):
        n1, x1, ya1, yb1 = segs[i]
        for j in range(i + 1, len(segs)):
            n2, x2, ya2, yb2 = segs[j]
            if n1 == n2:
                continue
            if min(yb1, yb2) - max(ya1, ya2) <= 1e-9:
                continue
            gap = abs(x1 - x2)
            if gap < LANE_PITCH - 1e-9:
                continue
            if best is None or gap < best[0]:
                best = (gap, n1, n2, x1, x2)
    if best is None:
        return None
    gap, n1, n2, x1, x2 = best
    sign = 1.0 if x2 > x1 else -1.0
    delta = sign * (target_gap - gap)
    _shift_net(drawing, n2, delta)
    return (n1, n2, gap)


def render_with_injection(fig_name, style, inject=True):
    """产品路径渲染；inject=True 时在 embed 产物上注入 MUT-G10。"""
    import schematic_grid as grid
    import digital_gate_cases as dc
    orig = grid.embed
    info = {}

    def patched(elements, spec=None, **kw):
        drawing = orig(elements, spec, **kw)
        if inject:
            info["pair"] = _inject_nearest_lane(drawing)
        return drawing

    grid.embed = patched
    try:
        spec = dict(dc.FIGURES[fig_name], gate_style=style)
        res, out = dc.render_figure(fig_name, spec_overrides=spec,
                                    out_dir=os.path.join(dc.OUT_DIR, "lane-mut"))
    finally:
        grid.embed = orig
    return res, out, info.get("pair")


def main():
    figs = ("HA", "FA", "VOTER", "NAND_HA")
    print("== M2 车道制：异网平行干道净距 ≥0.5 格（渲染后 sidecar）==")
    for style in ("ansi", "iec"):
        for fig_name in figs:
            res, out, _pair = render_with_injection(fig_name, style,
                                                    inject=False)
            tag = "%s/%s" % (fig_name, style)
            if not res.get("ok"):
                check("%s 渲染" % tag, False, str(res.get("error"))[:110])
                continue
            import digital_ink
            fig = digital_ink.load_figure(out)
            hits = wire_parallel_foreign(fig["sidecar"])
            check("%s wire-parallel-foreign=0" % tag, not hits,
                  "; ".join("%s↔%s %.2f格" % h for h in hits[:3]) or "0")

    print("== MUT-G10：把一对异网干道移回 0.06 格 → 判据必红 ==")
    res, out, pair = render_with_injection("FA", "iec", inject=True)
    if not res.get("ok"):
        check("MUT-G10 渲染", False, str(res.get("error"))[:110])
    else:
        import digital_ink
        fig = digital_ink.load_figure(out)
        hits = wire_parallel_foreign(fig["sidecar"])
        named = pair and any({pair[0], pair[1]} == {h[0], h[1]} for h in hits)
        check("MUT-G10 被 wire-parallel-foreign 抓住", bool(hits),
              "; ".join("%s↔%s %.2f格" % h for h in hits[:3]) or "未抓住")
        check("MUT-G10 点名注入的两条网", bool(named),
              "注入 %s↔%s（原 %.2f 格）" % pair if pair else "无可用干道对")

    print("\n%d checks, %d failures" % (CHECKS, len(FAILURES)))
    if FAILURES:
        for f in FAILURES:
            print("  FAIL: %s" % f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
