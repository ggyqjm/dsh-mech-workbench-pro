#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.13.0 S1+：tex 层"数值停点斜线"快速门（不编译）。

背景：三端管引线由 tikz_emit 直接发 `\\draw (x,y) -- (x,y);`，既不在
drawing["wires"]（sidecar 量不到），也不在 symbols.pins 的计划口径
（lead-orthogonal 量不到）。G2/G6/G16 的斜线就是这么漏了整整一轮。
本门在**将要落墨的 tex 源码**层查：凡是 `\\draw` 里相邻数字坐标对
构成非轴对齐段（且长度 ≥0.4cm）→ 红。速度 ~1 秒（42 张只建图不编译）。

口径说明：
  - `to[...]` 行是旋转两端件（G12 菱形桥臂 45°），不是手写停点，跳过；
  - 字形自身的斜笔画（运放三角等）由 circuitikz 节点内部绘制，不出现在
    数值坐标里；自绘字形的斜笔画若出现，本门会红——这是有意的（要显式
    登记豁免，而不是默默放行）。
  - MUT：注入一条 dx=-0.5 / dy=1.557 的引线（正是旧数值停点指纹），
    本门必须报 1 条。
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import tikz_cases as tc  # noqa: E402

PT = re.compile(r"\(\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\)")
MIN_LEN_CM = 0.4
SCHEMATIC_IDS = (["G%d" % i for i in range(1, 27)]
                 + ["L%d" % i for i in range(1, 6)]
                 + ["F%d" % i for i in range(1, 4)])


def scan_tex_slants(tex, min_len=MIN_LEN_CM):
    """tex → 非轴对齐数字坐标段列表 [(line_no, dx, dy, len, src)]。"""
    hits = []
    for ln, line in enumerate(tex.splitlines(), 1):
        s = line.strip()
        if not s.startswith("\\draw"):
            continue
        if " to[" in s:
            continue          # 旋转两端件（桥臂），不是数值停点
        if "line width=0.90pt" in s:
            continue          # 门体轮廓（ANSI 三角/弧），符号几何不是数值停点
        pts = [(float(a), float(b)) for a, b in PT.findall(s)]
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
            dx, dy = x2 - x1, y2 - y1
            if abs(dx) < 1e-4 or abs(dy) < 1e-4:
                continue
            length = (dx * dx + dy * dy) ** 0.5
            if length >= min_len:
                hits.append((ln, dx, dy, length, s[:140]))
    return hits


def _emit(cid):
    spec, _el, drawing = tc.build_drawing(
        cid, pitch=2.0, bridge_style=("diamond" if cid == "G12" else None))
    return tc.emit_tikz(drawing, spec)


def main():
    problems = []
    checked = 0
    for cid in SCHEMATIC_IDS:
        try:
            tex = _emit(cid)
        except Exception as exc:  # noqa: BLE001
            if "netlist 为空" in str(exc):
                continue
            problems.append("%s 建图/发射失败：%s" % (cid, str(exc)[:120]))
            continue
        hits = scan_tex_slants(tex)
        checked += 1
        if hits:
            problems.append("%s 数值停点斜线 %d 条" % (cid, len(hits)))
            for ln, dx, dy, length, src in hits[:3]:
                problems.append("    L%d dx=%+.3f dy=%+.3f |%.2fcm| %s"
                                % (ln, dx, dy, length, src))
    # MUT：注入旧数值停点的指纹（dx=-0.5, dy=+1.557）
    spec, _el, drawing = tc.build_drawing("G2", pitch=2.0, bridge_style=None)
    base = tc.emit_tikz(drawing, spec)
    injected = base.replace(
        "\\end{circuitikz}",
        "  \\draw (4.5000, -3.0000) -- (4.0000, -4.5573);\n\\end{circuitikz}")
    mut_hits = scan_tex_slants(injected)
    mut_ok = len(mut_hits) == 1 and abs(mut_hits[0][1] + 0.5) < 1e-6
    if not mut_ok:
        problems.append("MUT 未命中：注入 dx=-0.5 停点后报 %d 条" % len(mut_hits))

    if problems:
        print("== TEX-DIAG GATE: FAIL ==")
        for p in problems:
            print("  -", p)
        return 1
    print("== TEX-DIAG GATE: PASS（%d 张，斜段 ≥%.1fcm 共 0 条；MUT 1/1）=="
          % (checked, MIN_LEN_CM))
    return 0


if __name__ == "__main__":
    sys.exit(main())
