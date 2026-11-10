#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B1：预言机 4 变异用例（drop-segment / off-node / extra-touch / dot-at-corner）。

做法：用合成 fixture（分压器，3 节点）画 SVG + .geom.json，再对同一份几何做四种
变异，交给 tools/schematic_oracle.py 判红/判绿。四种变异都是 §6.5 明确列出的
「必须能抓到的错图形态」，不是装饰性用例。
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
ORACLE = os.path.join(ROOT, "tools", "schematic_oracle.py")
OUT = os.path.join(ROOT, "test", "out", "schematic", "b1-oracle")

SPEC = {
    "netlist": [
        {"type": "V", "name": "V1", "nodes": ["n1", "0"], "value": 10},
        {"type": "R", "name": "R1", "nodes": ["n1", "n2"], "value": 10},
        {"type": "R", "name": "R2", "nodes": ["n2", "0"], "value": 20},
    ],
    "ground": "0",
}

PINS = [
    {"name": "V1", "pin": "+", "node": "n1", "x": 0, "y": 200},
    {"name": "V1", "pin": "-", "node": "0", "x": 0, "y": 100},
    {"name": "R1", "pin": "a", "node": "n1", "x": 100, "y": 300},
    {"name": "R1", "pin": "b", "node": "n2", "x": 200, "y": 300},
    {"name": "R2", "pin": "a", "node": "n2", "x": 300, "y": 200},
    {"name": "R2", "pin": "b", "node": "0", "x": 300, "y": 100},
]

BASE_SEGMENTS = [
    ((0, 0), (0, 100)),      # V1 底 → 0
    ((0, 200), (0, 300)),    # V1 顶 → n1
    ((0, 300), (100, 300)),  # n1 → R1.a
    ((200, 300), (300, 300)),  # R1.b → n2
    ((300, 300), (300, 200)),  # n2 → R2.a
    ((300, 100), (300, 0)),  # R2.b → 0
    ((0, 0), (300, 0)),      # 地母线
]


def write_svg(path, segments, dots):
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="400" height="400">']
    for (x1, y1), (x2, y2) in segments:
        parts.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="#000000" '
                     'stroke-width="0.9"/>' % (x1, y1, x2, y2))
    for cx, cy in dots:
        parts.append('<circle cx="%s" cy="%s" r="3" fill="#000000" stroke="none"/>'
                     % (cx, cy))
    parts.append("</svg>")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(parts))


def write_geometry(path, dots):
    geometry = {"pins": PINS, "bboxes": [], "dots": list(dots),
                "dot_max_r": 8, "cell_cm": 1.2, "width": 400, "height": 400}
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(geometry, handle, ensure_ascii=False, indent=2)


def run_oracle(svg_path, spec_path):
    with tempfile.TemporaryDirectory() as tmp:
        out_path = os.path.join(tmp, "o.txt")
        err_path = os.path.join(tmp, "e.txt")
        with open(out_path, "w", encoding="utf-8") as fo, \
                open(err_path, "w", encoding="utf-8") as fe:
            subprocess.run([sys.executable, ORACLE, "--svg", svg_path, "--spec", spec_path],
                           stdout=fo, stderr=fe)
        with open(out_path, "r", encoding="utf-8", errors="replace") as handle:
            return json.loads(handle.read())


def case(name, segments, dots, expect_ok, extra_check=None):
    os.makedirs(OUT, exist_ok=True)
    svg_path = os.path.join(OUT, name + ".svg")
    geom_path = os.path.join(OUT, name + ".geom.json")
    spec_path = os.path.join(OUT, "spec.json")
    write_svg(svg_path, segments, dots)
    write_geometry(geom_path, dots)
    with open(spec_path, "w", encoding="utf-8") as handle:
        json.dump(SPEC, handle, ensure_ascii=False, indent=2)
    report = run_oracle(svg_path, spec_path)
    passed = bool(report.get("ok")) == expect_ok
    if passed and extra_check:
        passed = extra_check(report)
    detail = "ok=%s，mismatch=%s" % (
        report.get("ok"), [item["kind"] for item in report.get("mismatch") or []])
    print(("PASS" if passed else "FAIL") + " " + name + "：" + detail)
    return passed


def main():
    results = []
    # 0 基线必须绿
    results.append(case("base", BASE_SEGMENTS, [], True))
    # 1 drop-segment：删掉 V1 顶到 n1 的走线 → 必红
    segs = [s for s in BASE_SEGMENTS if s != ((0, 200), (0, 300))]
    results.append(case("drop-segment", segs, [], False))
    # 2 off-node：n1 走线端点偏移 50px → 必红
    segs = [(((0, 300), (100, 300)) if s == ((0, 300), (100, 300)) else s)
            for s in BASE_SEGMENTS]
    segs = [((0, 250), (100, 300)) if s == ((0, 300), (100, 300)) else s for s in segs]
    results.append(case("off-node", segs, [], False))
    # 3 extra-touch：加一条跨网络短段，两端点各画圆 → 短接必红
    segs = BASE_SEGMENTS + [((50, 300), (200, 300))]
    results.append(case("extra-touch", segs, [(50, 300), (200, 300)], False))
    # 4 dot-at-corner：2 度拐点画圆 → 电气仍绿，但点必须出现（lint 之后报 dot-degree2）
    results.append(case("dot-at-corner", BASE_SEGMENTS, [(300, 300)], True,
                        lambda rep: len(rep["drawn"]["dots"]) >= 1))
    total = len(results)
    passed = sum(1 for item in results if item)
    print("%d 项变异，%d 项通过" % (total, passed))
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
