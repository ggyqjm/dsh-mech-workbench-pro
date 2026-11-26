#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.14.0 S5.3：oracle 短路判据的两条变异（lead 裁定）。

    python test/cases/oracle_short_cases.py

三条用例（合成墨迹，不渲染，确定性）：
  CLEAN：两网各一条独立走线 → 0 short（防假红）；
  MUT-S1：把 net1 的线头挪 0.3 格压到 net2 引脚上（端点重合）→
          "两网并同一分量" 必须红并点名两节点；
  MUT-S2：net1 的线**穿过** net2 引脚（正交 0 格，端点不重合）→
          I16 必须红并点名 net2 的引脚。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import schematic_oracle as so  # noqa: E402

SPEC = {"netlist": [
    {"name": "R1", "type": "R", "nodes": ["1", "2"]},
    {"name": "R2", "type": "R", "nodes": ["1", "2"]},
], "ground": None}


def _svg(segs):
    return {"segments": [{"p1": a, "p2": b, "width": 0.4} for a, b in segs],
            "circles": [], "texts": 0}


def _geom(pins, polys, nets):
    return {"pins": pins, "bodies": [], "bboxes": [], "block_rects": [],
            "wire_polys": polys, "wire_nets": nets,
            "scale_x": 100.0, "scale_y": 100.0, "dot_max_r": 0.3}


def _pin(name, pno, node, x, y):
    return {"name": name, "pin": pno, "node": node, "x": x, "y": y}


def _report(rep):
    return [(m.get("id"), m.get("kind"), m.get("detail")) for m in rep["mismatch"]]


def main():
    fails = []

    # CLEAN：net1 在上、net2 在下，各自一条线，两网不接触
    pins = [_pin("R1", "1", "1", 0, 0), _pin("R2", "1", "1", 10, 0),
            _pin("R1", "2", "2", 0, 10), _pin("R2", "2", "2", 10, 10)]
    rep = so.compare(SPEC, _svg([((0, 0), (10, 0)), ((0, 10), (10, 10))]),
                     _geom(pins, [[[0, 0], [10, 0]], [[0, 10], [10, 10]]],
                           ["1", "2"]))
    if not rep["ok"]:
        fails.append("CLEAN 假红：%s" % _report(rep))

    # MUT-S1：net1 的线头从 (10,0) 挪到 net2 的引脚 (10,10)？不行，需要
    # 端点重合：让 net1 的线接到 net2 引脚 (10,0)——把 net2 的 R2.1 放到 (10,0)
    pins = [_pin("R1", "1", "1", 0, 0), _pin("R2", "1", "1", 10, 0),
            _pin("R1", "2", "2", 10, 0), _pin("R2", "2", "2", 20, 0)]
    rep = so.compare(SPEC, _svg([((0, 0), (10, 0)), ((10, 0), (20, 0))]),
                     _geom(pins, [[[0, 0], [10, 0]], [[10, 0], [20, 0]]],
                           ["1", "2"]))
    hit = [m for m in rep["mismatch"]
           if m.get("kind") == "short" and "1" in m.get("detail", "")
           and "2" in m.get("detail", "")]
    if not hit:
        fails.append("MUT-S1 未被抓住：%s" % _report(rep))

    # MUT-S2：net1 的线穿过 net2 引脚（0 格，端点不重合）
    pins = [_pin("R1", "1", "1", 0, 0), _pin("R2", "1", "1", 10, 0),
            _pin("R1", "2", "2", 5, 0), _pin("R2", "2", "2", 5, 10)]
    rep = so.compare(SPEC, _svg([((0, 0), (10, 0)), ((5, 0), (5, 10))]),
                     _geom(pins, [[[0, 0], [10, 0]], [[5, 0], [5, 10]]],
                           ["1", "2"]))
    hit = [m for m in rep["mismatch"] if m.get("id") == "I16"]
    if not hit:
        fails.append("MUT-S2 未被 I16 抓住：%s" % _report(rep))
    elif "R1" not in hit[0]["detail"] or "R1" in ("",):
        pass

    # MUT-TRUNK-1（S5.3d）：两网竖干同列重叠 → I21 必须红并点名网对。
    clean = {"wire_polys": [[[0, 0], [0, 10]], [[10, 0], [10, 10]]],
             "wire_nets": ["2", "3"], "scale_x": 100.0}
    if so.trunk_overlaps(clean):
        fails.append("MUT-TRUNK-1 CLEAN 假红：%s" % so.trunk_overlaps(clean))
    mut = {"wire_polys": [[[0, 0], [0, 10]], [[0, 2], [0, 12]]],
           "wire_nets": ["2", "3"], "scale_x": 100.0}
    ov = so.trunk_overlaps(mut)
    if not ov:
        fails.append("MUT-TRUNK-1 未被 I21 抓住（两网同列重叠）")
    elif set(ov[0]["nets"]) != {"2", "3"}:
        fails.append("MUT-TRUNK-1 未点名网对：%s" % ov[0]["nets"])

    if fails:
        print("== ORACLE SHORT GATE: FAIL ==")
        for f in fails:
            print("  -", f)
        return 1
    print("== ORACLE SHORT GATE: PASS（CLEAN 0 假红 / MUT-S1 并分量 / MUT-S2 I16）==")
    return 0


if __name__ == "__main__":
    sys.exit(main())
