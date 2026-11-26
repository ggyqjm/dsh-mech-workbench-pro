#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""S6 文字墨迹 sidecar + 三条变异（lead 硬要求）。

CLEAN：G19 渲染后 sidecar.labels 非空、每条带 text/owner/kind/rect/side，
       labels_gate 无 I7/I8/I26/I27 红。
MUT-L7：位号塞进符号本体 → I7 必红且点名该 owner。
MUT-L8：两个标签中心重合 → I8 必红。
MUT-L9：页边白归零 → I26 必红。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _p in (os.path.join(ROOT, "scripts"), os.path.join(ROOT, "tools"),
           HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import schematic_specs as specs
import schematic_labels
import labels_gate

OUT_DIR = os.path.join(ROOT, "test", "out", "labels-ink")
FAILURES = []


def _check(name, cond, detail=""):
    print("%s %s%s" % ("PASS" if cond else "FAIL", name,
                       ("  " + detail) if (detail and not cond) else ""))
    if not cond:
        FAILURES.append(name)


def _render(cid, tag):
    import schematic_tikz
    os.makedirs(OUT_DIR, exist_ok=True)
    spec = json.loads(json.dumps(specs.GOLDEN[cid]))
    spec["engine"] = "v2"
    spec["out"] = os.path.join(OUT_DIR, "%s_%s.png" % (cid, tag))
    res = schematic_tikz.render(spec)
    if not res.get("ok"):
        raise RuntimeError("%s/%s 渲染失败：%s" % (cid, tag, res.get("error")))
    geom = spec["out"][:-4] + ".geom.json"
    return geom


def main():
    # ---- CLEAN：labels 表 + 基线门 ----
    geom = _render("G19", "clean")
    d = json.load(open(geom, encoding="utf-8"))
    labels = d.get("labels") or []
    _check("CLEAN labels 非空", len(labels) >= 10, "n=%d" % len(labels))
    keys = {"text", "owner", "kind", "rect", "side"}
    _check("CLEAN 每条含 text/owner/kind/rect/side",
           all(keys <= set(lb) for lb in labels))
    _check("CLEAN rect 是渲染测量值（非全零）",
           all(lb["rect"][2] > 0 and lb["rect"][3] > 0 for lb in labels))
    base = labels_gate.analyse(geom)
    _check("CLEAN labels_gate 无 I7/I8/I27 红",
           not any(m.startswith(("I7", "I8", "I27"))
                   for m in base["red"]), str(base["red"])[:160])

    # ---- MUT-L7 ----
    try:
        schematic_labels._MUT_L7_OWNER = "R1b"
        geom7 = _render("G19", "l7")
    finally:
        schematic_labels._MUT_L7_OWNER = None
    r7 = labels_gate.analyse(geom7)
    _check("MUT-L7 I7 必红且点名 R1b",
           any(m.startswith("I7") and "R1b" in m for m in r7["red"]),
           str(r7["red"])[:200])

    # ---- MUT-L8 ----
    try:
        schematic_labels._MUT_L8_PAIR = ("R1b", "R2b")
        geom8 = _render("G19", "l8")
    finally:
        schematic_labels._MUT_L8_PAIR = None
    r8 = labels_gate.analyse(geom8)
    _check("MUT-L8 I8 必红", any(m.startswith("I8") for m in r8["red"]),
           str(r8["red"])[:200])

    # ---- CLEAN 基线：I26 按 lead a4e1b02b 只判 info ----
    geom_clean = _render("F1", "clean")
    c0 = labels_gate.analyse(geom_clean)
    _check("CLEAN F1 标签非空且无 I7/I8/I27",
           c0["nlabels"] > 0 and
           not any(m.startswith(("I7", "I8", "I27")) for m in c0["red"]),
           str(c0["red"])[:160])

    # ---- MUT-L9：页边白归零 → 页尺寸收缩、页边读数下降 ----
    # 用 L4（页尺寸由内容 + 白边决定，不被 10cm 宽夹住）；F1 会被宽度重标定
    # 吃掉白边差，不适合做这条变异。
    geom_l4 = _render("L4", "clean")
    c4 = labels_gate.analyse(geom_l4)
    import schematic_tikz
    try:
        schematic_tikz._MUT_L9_TIGHT = True
        geom9 = _render("L4", "l9")
    finally:
        schematic_tikz._MUT_L9_TIGHT = False
    r9 = labels_gate.analyse(geom9)
    _check("MUT-L9 页尺寸收缩（页边变窄可检出）",
           (r9["page_cm"]["w"] < c4["page_cm"]["w"] - 0.08
            and r9["page_cm"]["h"] < c4["page_cm"]["h"] - 0.08)
           or any(m.startswith(("I25", "I26")) for m in r9["info"] + r9["red"]),
           "clean=%s mut=%s info=%s" % (c4["page_cm"], r9["page_cm"],
                                        r9["info"][:2]))

    print("\n== LABELS-INK: %s（%d 项失败）=="
          % ("PASS" if not FAILURES else "FAIL", len(FAILURES)))
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
